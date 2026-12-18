"""FSC13 closing authority: one formal closing contribution per logical source.

The external table is deliberately correspondence-only.  It never creates a
voucher, never contributes to a report total, and never overwrites an internal
closing that has already been posted.
"""

from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.invariants import money_to_cents
from ..accounting.service import now
from .balances import pl_balances
from .models import ClosingEvidenceWrite

AUTHORITY_MODES = ("internal", "tplus_voucher", "hybrid")


def _fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def closing_plan(conn, book):
    """One period-scoped decision shared by the workspace, writes and preflight."""
    from ..opening.foundation import _latest, active_config
    from ..tplus.authority import authority_summary

    locked = conn.execute(
        "SELECT c.checks_json FROM internal_period_locks l JOIN internal_close_runs c ON c.id=l.close_run_id WHERE l.book_id=? AND l.period=?",
        (book["id"], book["period"]),
    ).fetchone()
    if locked:
        check = next(
            (x for x in json.loads(locked["checks_json"]) if x["code"] == "unposted_periodic"), {}
        )
        snapshot = check.get("closing_snapshot")
        if snapshot:
            return snapshot
        return dict(
            mode="unconfirmed",
            problem="历史锁期未保存办理方，请核对原始记录。",
            basis=_fingerprint([book["id"], "historical"]),
            external=False,
            configured=False,
            profile=dict(
                confirmed=False,
                mode="unconfirmed",
                profile_id=None,
                profile_version=None,
                source_of_truth="历史记录未载明",
            ),
        )
    profile = ClosingAuthorityService._authority(conn, book["company_id"])
    main = authority_summary(conn, book["firm_id"], book["company_id"])
    setup = _latest(conn, book["id"])
    period = book["period"]
    from ..accounting.database import PostgresConnection

    if isinstance(conn, PostgresConnection):
        # Direct policy rows are manager-only. All authorized participants
        # must fingerprint the same approved policy for this book and month.
        policy = conn.execute(
            "SELECT id,version,formal_book_system,approved_by FROM accounting.book_active_policy(?) "
            "WHERE effective_from<=? AND (effective_to IS NULL OR effective_to>=?)",
            (book["id"], period, period),
        ).fetchone()
    else:
        policy = conn.execute(
            "SELECT p.id,p.version,p.formal_book_system,p.approved_by FROM accounting_policies p "
            "JOIN ledger_periods lp ON lp.ledger_id=p.ledger_id WHERE lp.book_id=? "
            "AND p.status='active' AND p.effective_from<=? AND (p.effective_to IS NULL OR p.effective_to>=?) "
            "ORDER BY p.version DESC LIMIT 1",
            (book["id"], period, period),
        ).fetchone()
    mode = profile["mode"] if profile["confirmed"] else "unconfirmed"
    problem = ""
    setup_blocked = False
    if setup:
        try:
            config = active_config(conn, book)
            if mode == "unconfirmed" and config["source"] == "local":
                mode = "internal"
        except AccountingError as error:
            if error.status != 409:
                raise
            problem = error.detail
            setup_blocked = True
    external = mode in ("tplus_voucher", "hybrid")
    if not problem:
        if mode == "unconfirmed":
            problem = "请在税务底稿的「试点边界与客户资料」核定结转方式，或核准本期内部账套启用。"
        elif main["authority"] == "external" and not external:
            problem = "主账在外部，不能生成内部结转凭证，请核定主账与结转方式。"
        elif not policy or not policy["approved_by"]:
            problem = "请先核准本期核算政策。"
        elif (policy["formal_book_system"] == "external") != external or (
            external and not main["is_default"] and main["authority"] != "external"
        ):
            problem = "结转方式与本期核算政策或主账来源不一致，请主管核定。"
    basis = _fingerprint(
        {
            "book": book["id"],
            "period": period,
            "firm": book["firm_id"],
            "company": book["company_id"],
            "policy": dict(policy) if policy else None,
            "profile": profile,
            "main": main,
            "setup": [setup["version"], setup["state"], setup["basis_hash"]] if setup else None,
        }
    )
    return {
        "mode": mode,
        "basis": basis,
        "setup_blocked": setup_blocked,
        "problem": problem,
        "profile": profile,
        "configured": bool(setup or profile["confirmed"] or main["authority"] == "external"),
        "external": external,
    }


def current_receipts(conn, book, plan):
    result = []
    rows = conn.execute(
        "SELECT * FROM closing_external_evidence WHERE book_id=? AND period=? "
        "AND authority_profile_id=? AND authority_mode=? ORDER BY id",
        (book["id"], book["period"], plan["profile"]["profile_id"], plan["mode"]),
    ).fetchall()
    for row in rows:
        entry = ClosingAuthorityService._view(row)
        if evidence_hash(entry, plan["basis"]) == entry["content_fingerprint"]:
            result.append({key: entry[key] for key in ("id", "content_fingerprint", "status")})
    return result


def evidence_hash(entry, basis):
    data = {
        key: entry[key]
        for key in (
            "source_system",
            "source_object",
            "source_id",
            "source_version",
            "amount_cents",
            "details",
        )
    }
    return _fingerprint([_fingerprint(data), basis])


def closing_stage(conn, book, plan, *, splits=None):
    if "stage" in plan:
        return plan["stage"]
    run = conn.execute(
        "SELECT status FROM periodic_runs WHERE book_id=? AND period=? AND kind='closing' AND status<>'void' ORDER BY created_at DESC LIMIT 1",
        (book["id"], book["period"]),
    ).fetchone()
    if plan.get("setup_blocked"):
        return "待核准账套启用"
    if plan["external"]:
        if run:
            return "内部结转待核对"
        return "待核实过账" if current_receipts(conn, book, plan) else "待登记回执"
    if plan["problem"]:
        return "待核定结转方式"
    if run:
        return {"generated": "待独立复核", "approved": "已复核，待记账", "posted": "已记账"}.get(
            run["status"], "待核对"
        )
    if splits is None:
        if not conn.execute(
            "SELECT 1 FROM opening_bindings WHERE book_id=? AND status='active'", (book["id"],)
        ).fetchone():
            return "待绑定期初"
        splits = pl_balances(conn, book, include_closing=True)
    if not any(item["category"] in ("income", "expense") for item in splits):
        return "无待结转损益余额"
    return "待结转"


def check_basis(plan, expected):
    if not expected or expected != plan["basis"]:
        raise AccountingError("本期结转依据已变化或缺失，请刷新后核对", 409)


class ClosingAuthorityService:
    def __init__(self, db):
        self.db = db
        self.access = AccessControl()

    @staticmethod
    def _authority(conn, company_id):
        row = conn.execute(
            "SELECT id,version,authority_mode,fingerprint,config_json,confirmed_at "
            "FROM tax_pilot_profiles WHERE company_id=? AND status='confirmed' "
            "ORDER BY version DESC LIMIT 1",
            (company_id,),
        ).fetchone()
        if not row:
            return {
                "confirmed": False,
                "mode": "internal",
                "profile_id": None,
                "profile_version": None,
                "profile_fingerprint": None,
                "source_of_truth": "未确认（仅内部，不得作为对外权威）",
            }
        config = json.loads(row["config_json"]) if row["config_json"] else {}
        return {
            "confirmed": True,
            "mode": row["authority_mode"],
            "profile_id": row["id"],
            "profile_version": int(row["version"]),
            "profile_fingerprint": row["fingerprint"],
            "source_of_truth": config.get("source_of_truth") or "内部账簿"
            if row["authority_mode"] == "internal"
            else config.get("source_of_truth") or "外部凭证",
        }

    def get(self, actor, company_id):
        with self.db.transaction(actor=actor) as conn:
            self.access.company(conn, actor, company_id)
            return self._authority(conn, company_id)

    def summary(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            plan = closing_plan(conn, book)
            authority = plan["profile"]
            locked = book["period_status"] != "open" or bool(
                conn.execute(
                    "SELECT 1 FROM internal_period_locks WHERE book_id=? AND period=?",
                    (book_id, book["period"]),
                ).fetchone()
            )
            runs = conn.execute(
                "SELECT id,status,input_fingerprint FROM periodic_runs "
                "WHERE book_id=? AND kind='closing' AND period=? ORDER BY created_at DESC",
                (book_id, book["period"]),
            ).fetchall()
            evidence = conn.execute(
                "SELECT * FROM closing_external_evidence WHERE book_id=? AND period=? "
                "ORDER BY created_at DESC",
                (book_id, book["period"]),
            ).fetchall()
            counts = {}
            for row in evidence:
                counts[row["status"]] = counts.get(row["status"], 0) + 1
            return {
                "book_id": book_id,
                "period": book["period"],
                "authority": authority,
                "closing_basis": plan["basis"],
                "closing_mode": plan["mode"],
                "closing_stage": closing_stage(conn, book, plan),
                "closing_problem": plan["problem"],
                "locked": locked,
                "can_bind": bool(
                    book["permissions"]["review"]
                    and not locked
                    and not plan.get("setup_blocked")
                    and authority["confirmed"]
                ),
                "internal_runs": [dict(row) for row in runs],
                "evidence": [
                    {
                        **self._view(row),
                        "current_basis": evidence_hash(self._view(row), plan["basis"])
                        == row["content_fingerprint"],
                    }
                    for row in evidence
                ],
                "status_counts": counts,
                "double_count_blocked": authority["mode"] in ("tplus_voucher", "hybrid"),
                "next_action": (
                    "本期账套已核准在衡账结转。"
                    if plan["mode"] == "internal" and not authority["confirmed"]
                    else "确认客户结转权威模式"
                    if not authority["confirmed"]
                    else (
                        "外部模式：内部结转不得生成，请导入外部证据"
                        if authority["mode"] in ("tplus_voucher", "hybrid")
                        else "内部模式：外部证据只作核对，不参与余额"
                    )
                ),
            }

    def evidence(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            self.access.book(conn, actor, book_id, "read")
            rows = conn.execute(
                "SELECT * FROM closing_external_evidence WHERE book_id=? ORDER BY created_at DESC",
                (book_id,),
            ).fetchall()
            return [self._view(row) for row in rows]

    def bind(self, actor, request: ClosingEvidenceWrite):
        amount_cents = money_to_cents(request.amount)
        with self.db.transaction(actor=actor) as conn:
            prebook = self.access.book(conn, actor, request.book_id, "review")
            company_id = prebook["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book = self.access.book(conn, actor, request.book_id, "review")
            from ..opening.foundation import require_open

            require_open(conn, book)
            plan = closing_plan(conn, book)
            authority = plan["profile"]
            if not authority["confirmed"]:
                raise AccountingError("试点配置中的结转权威模式尚未确认", 409)
            if plan.get("setup_blocked"):
                raise AccountingError(plan["problem"], 409)
            if request.period != book["period"]:
                raise AccountingError("回执期间与当前账套期间不一致，请刷新", 409)
            check_basis(plan, request.expected_basis)
            content = evidence_hash(
                {**request.model_dump(), "amount_cents": amount_cents}, plan["basis"]
            )
            existing = conn.execute(
                "SELECT * FROM closing_external_evidence WHERE book_id=? AND source_system=? "
                "AND source_object=? AND source_id=? AND source_version=?",
                (
                    request.book_id,
                    request.source_system,
                    request.source_object,
                    request.source_id,
                    request.source_version,
                ),
            ).fetchone()
            if existing:
                if existing["authority_profile_id"] != authority["profile_id"]:
                    raise AccountingError("原回执对应其他政策版本，请核对后登记新版本", 409)
                if existing["content_fingerprint"] != content:
                    raise AccountingError("同一外部结转编号已存在且内容不同", 409)
                return {**self._view(existing), "replayed": True}
            posted = conn.execute(
                "SELECT id FROM periodic_runs WHERE book_id=? AND period=? "
                "AND kind='closing' AND status='posted' LIMIT 1",
                (request.book_id, book["period"]),
            ).fetchone()
            if posted:
                status = "conflict"
            elif authority["mode"] == "tplus_voucher":
                status = "matched"
            elif authority["mode"] == "hybrid":
                status = "needs_review"
            else:
                status = "evidence_only"
            evidence_id = uuid4().hex
            created = now()
            conn.execute(
                "INSERT INTO closing_external_evidence(id,firm_id,company_id,book_id,period,"
                "authority_mode,authority_profile_id,source_system,source_object,source_id,"
                "source_version,content_fingerprint,amount_cents,status,details_json,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    evidence_id,
                    book["firm_id"],
                    book["company_id"],
                    request.book_id,
                    book["period"],
                    authority["mode"],
                    authority["profile_id"],
                    request.source_system,
                    request.source_object,
                    request.source_id,
                    request.source_version,
                    content,
                    amount_cents,
                    status,
                    json.dumps(request.details, ensure_ascii=False, sort_keys=True),
                    actor.user_id,
                    created,
                ),
            )
            conn.execute(
                "INSERT INTO audit_events(firm_id,book_id,user_id,action,object_id,details,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    book["firm_id"],
                    request.book_id,
                    actor.user_id,
                    "closing.external_evidence",
                    evidence_id,
                    json.dumps(
                        {
                            "authority_mode": authority["mode"],
                            "status": status,
                            "source_id": request.source_id,
                            "reason": request.reason,
                            "content_fingerprint": content,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    created,
                ),
            )
            row = conn.execute(
                "SELECT * FROM closing_external_evidence WHERE id=?", (evidence_id,)
            ).fetchone()
            return self._view(row)

    @staticmethod
    def _view(row):
        return {
            "id": row["id"],
            "book_id": row["book_id"],
            "period": row["period"],
            "authority_mode": row["authority_mode"],
            "authority_profile_id": row["authority_profile_id"],
            "source_system": row["source_system"],
            "source_object": row["source_object"],
            "source_id": row["source_id"],
            "source_version": row["source_version"],
            "content_fingerprint": row["content_fingerprint"],
            "amount_cents": int(row["amount_cents"]),
            "status": row["status"],
            "details": (
                json.loads(row["details_json"])
                if isinstance(row["details_json"], str)
                else (row["details_json"] or {})
            ),
            "created_at": row["created_at"],
        }
