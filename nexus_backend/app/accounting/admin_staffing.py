"""Read-only coverage of the shared centre. No simulated leave changes a grant."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .access import FIRM_MANAGERS
from .admin_service import _audit_reason
from .directory import DirectoryService
from .domain import AccountingError
from .duty_roles import DutyRoleService
from .review_policy import FirmReviewControlService, ReviewPolicyService
from .service import now

POSITIONS = {"B": "核算会计", "C": "税务会计", "D": "出纳", "E": "财务主管", "A": "档案管理"}


class IntakeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    mode: Literal["internal", "file", "interface", "mixed"]
    expected_version: int = Field(ge=0, strict=True)
    reason: str = Field(min_length=5, max_length=200)


def intake(conn, actor, company_id):
    row = conn.execute(
        "SELECT mode,version FROM admin_intake_modes WHERE firm_id=? AND company_id=?",
        (actor.firm_id, company_id),
    ).fetchone()
    return dict(row) if row else {"mode": "internal", "version": 0}


def set_intake(service, actor, company_id, command):
    with service.db.transaction(
        actor=actor, write=True, company_id=company_id, write_scope="company"
    ) as conn:
        service.access.require_manager(conn, actor)
        company = service.require_admin_company(conn, actor, company_id)
        if company["status"] != "active":
            raise AccountingError("请先恢复单位服务", 409)
        service.access.company(conn, actor, company_id, manage=True)
        prior = intake(conn, actor, company_id)
        version = command.expected_version
        if prior["version"] != version or prior["mode"] == command.mode:
            raise AccountingError("资料来源已更新或没有变化，请刷新后核对", 409)
        values = (command.mode, actor.user_id, now(), actor.firm_id, company_id)
        if version:
            cursor = conn.execute(
                "UPDATE admin_intake_modes SET mode=?,updated_by=?,updated_at=?,version=version+1 WHERE firm_id=? AND company_id=? AND version=?",
                (*values, version),
            )
        else:
            cursor = conn.execute(
                "INSERT INTO admin_intake_modes(mode,updated_by,updated_at,firm_id,company_id,version) VALUES (?,?,?,?,?,1) ON CONFLICT(firm_id,company_id) DO NOTHING",
                values,
            )
        if cursor.rowcount != 1:
            raise AccountingError("资料来源已更新，请刷新后核对", 409)
        result = {"mode": command.mode, "version": version + 1}
        DirectoryService._audit(
            conn,
            actor,
            "admin.intake_mode.update",
            company_id,
            {
                "company_id": company_id,
                "before": prior,
                "after": result,
                "reason": _audit_reason(command.reason, company),
            },
        )
        return result


def _positions(person):
    p = person["capabilities"]
    if person["firm_role"] not in ("operator", "reviewer") or not p["read"] or person["conflicts"]:
        return
    duty = {entry["role"] for entry in person["duty_roles"]}
    # A duty label alone cannot open the receivable register. Match the
    # effective operator and editor required for preparing and recording it.
    if (
        person["firm_role"] == "operator"
        and person["book_role"] == "editor"
        and p["edit"]
        and p["voucher_prepare"]
        and "accounting_operator" in duty
    ):
        yield "B"
    if p["edit"] and "tax_operator" in duty:
        yield "C"
    if p["pay"]:
        yield "D"
    if (
        p["review"]
        and not p["export"]
        and (person["book_role"] == "reviewer" or person["delegated_reviewer"])
    ):
        yield "E"
    if p["export"] and not p["review"] and "archive_manager" in duty:
        yield "A"


def _coverage(positions):
    # One person holding two compatible duties is still only one person.
    assigned = {}

    def place(position, seen):
        for candidate in positions[position]:
            uid = candidate["user_id"]
            if uid not in seen:
                seen.add(uid)
                if uid not in assigned or place(assigned[uid], seen):
                    assigned[uid] = position
                    return True
        return False

    return [k for k in ("B", "E", "A", "D", "C") if not place(k, set())]


def _trial_export(conn, firm_id, company_id, book_id, period):
    # A hand-off is evidence of a drill only. It is not a posting receipt.
    return bool(
        conn.execute(
            """SELECT 1 FROM tplus_export_batches x JOIN audit_events e ON e.firm_id=x.firm_id
        AND e.book_id=x.book_id AND e.action='tplus_export.review'
        AND x.idempotency_key='handoff:' || e.object_id AND x.created_by<>e.user_id
        WHERE x.firm_id=? AND x.company_id=? AND x.book_id=? AND x.period=?
        AND x.dataset='vouchers' AND x.row_count>0 AND x.current_version=1
        AND x.status IN ('exported','receipt_matched') LIMIT 1""",
            (firm_id, company_id, book_id, period),
        ).fetchone()
    )


def book_coverage(
    service, conn, actor, company_id, period, *, external, recipients, absent=None, actions=False
):
    controls = FirmReviewControlService.get_in_transaction(conn, actor.firm_id)
    duty = DutyRoleService(service.db, service.access)
    rows = []
    books = conn.execute(
        """SELECT b.id,b.name,b.purpose,p.status FROM books b JOIN periods p ON p.book_id=b.id AND p.period=b.period
        WHERE b.firm_id=? AND b.company_id=? AND b.period=? ORDER BY b.name,b.id""",
        (actor.firm_id, company_id, period),
    ).fetchall()
    for book in books:
        bid = book["id"]
        policy = ReviewPolicyService.policy_in_transaction(conn, bid)
        matrix = duty._matrix(
            conn,
            actor,
            {"firm_id": actor.firm_id, "company_id": company_id, "permissions": {}},
            bid,
        )
        users = [u for u in matrix["users"] if u["user_id"] != absent]
        single = policy["mode"] == "single_operator"
        blocked_policy = single and controls["single_operator_disabled"]
        positions = {k: [] for k in POSITIONS}
        for person in users:
            for slot in _positions(person):
                positions[slot].append(
                    {
                        "user_id": person["user_id"],
                        "name": person["user_name"],
                        "role": person["book_role"],
                        "until": person["delegation_ends_at"],
                        "temporary": person["delegated_reviewer"],
                    }
                )
        # External documents and their reversals need an explicit voucher reviewer.
        # Keep ordinary ledger review separate, including when simulating leave.
        voucher_review_gap = False
        if external and positions["E"]:
            qualified = {u["user_id"] for u in users if u["capabilities"]["voucher_review"]}
            positions["E"] = [e for e in positions["E"] if e["user_id"] in qualified]
            voucher_review_gap = not positions["E"]
        missing = _coverage(positions)
        independent = bool(
            policy["mode"] == "independent"
            and any(b["user_id"] != e["user_id"] for b in positions["B"] for e in positions["E"])
        )
        # Legacy internal submission uses the actual ledger policy. Never report
        # a single operator or a manager fallback as an independent five-person team.
        pairs = [
            (u, v)
            for u in users
            for v in users
            if u["capabilities"]["edit"]
            and v["capabilities"]["review"]
            and (single or u["user_id"] != v["user_id"])
        ]
        approvers = [
            u["user_id"]
            for u in users
            if u["firm_role"] in ("reviewer", "operator") and u["capabilities"]["approve_payment"]
        ]
        payment_gap = (
            matrix["funding"]["explicit_requires_grant"]
            and matrix["funding"]["mode"] == "explicit"
            and not any(maker["user_id"] != uid for maker in positions["D"] for uid in approvers)
        )
        exporters = [u for u in users if u["capabilities"]["export"]]
        reason = ""
        if book["status"] != "open":
            reason = "本期已锁定，不能接收新资料"
        elif not policy["mode"]:
            reason = "需关联账套复核政策"
        elif blocked_policy:
            reason = "共享中心已禁止单人办理，请调整复核政策"
        elif external and single:
            reason = "外部供数须设置独立复核"
        elif voucher_review_gap:
            reason = "财务主管缺少单据凭证及红冲复核授权，请配置单据凭证复核岗"
        elif external and missing:
            reason = "缺少可独立办理的" + "、".join(POSITIONS[k] for k in missing)
        elif external and payment_gap:
            reason = "缺少独立付款审批授权"
        elif not exporters:
            reason = "缺少有效的导出授权"
        elif not pairs:
            reason = "缺少有效的经办或复核人员"
        if book["status"] == "open":
            for person in users:
                if person["capabilities"]["edit"]:
                    if person["company_role"] == "finance":
                        recipients["finance"].add(person["user_id"])
                    if person["firm_role"] in FIRM_MANAGERS or person["book_role"] in (
                        "editor",
                        "reviewer",
                    ):
                        recipients["direct"].add(person["user_id"])
        rows.append(
            {
                "book_id": bid,
                "book_name": book["name"],
                "mode": policy["mode"],
                "positions": positions,
                "missing": missing,
                "independent": independent,
                "reason": reason,
                "voucher_review_gap": voucher_review_gap,
                "payment_gap": payment_gap,
                "manager_dependent": bool(pairs)
                and (
                    not any(u["firm_role"] not in FIRM_MANAGERS for u in exporters)
                    or not any(
                        m["firm_role"] not in FIRM_MANAGERS and r["firm_role"] not in FIRM_MANAGERS
                        for m, r in pairs
                    )
                ),
                "conflicts": [u["user_name"] for u in users if u["conflicts"]],
                "external_trial": external
                and _trial_export(conn, actor.firm_id, company_id, bid, period),
            }
        )
        if actions:
            from .staffing_actions import check_actions

            scope = dict(
                book,
                firm_id=actor.firm_id,
                company_id=company_id,
                period=period,
                period_status=book["status"],
            )
            rows[-1]["actions"] = check_actions(conn, scope, users, service.db)
    return rows


def staffing(service, actor, period, absent=None, *, actions=False):
    from .onboarding import inspect_company

    rows = []
    units = []
    with service.db.transaction(actor=actor) as conn:
        service.access.require_manager(conn, actor)
        if (
            absent
            and not conn.execute(
                "SELECT 1 FROM memberships m JOIN users u ON m.user_id=u.id AND u.active=1 WHERE m.firm_id=? AND m.user_id=? AND m.role IN ('operator','reviewer')",
                (actor.firm_id, absent),
            ).fetchone()
        ):
            raise AccountingError("未找到可试算的人员", 404)
        companies = conn.execute(
            "SELECT c.id,c.name FROM companies c JOIN firm_clients f ON f.company_id=c.id WHERE f.firm_id=? AND f.status='active' AND c.status='active' ORDER BY c.name,c.id",
            (actor.firm_id,),
        ).fetchall()
        for company in companies:
            cid = company["id"]
            detail = []
            result = inspect_company(
                service, conn, actor, cid, period, staff=detail, absent=absent, actions=actions
            )
            first = next((s for s in result["blockers"] if s["id"] != "trial"), None)
            unit = {
                "company_id": cid,
                "company_name": company["name"],
                "can_start": result["can_start"],
                "intake_mode": result["intake_mode"],
                "trial_verified": result["trial_verified"],
                "blocker": first["title"] if first else "",
            }
            units.append(unit)
            for book in detail:
                rows.append({**unit, **book})
    return {"period": period, "absent": absent, "rows": rows, "units": units}
