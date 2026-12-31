"""Period-specific accounting setup over existing chart, policies and frozen balances."""

import json
import re
from typing import Literal

from pydantic import Field, StrictStr, model_validator

from ..accounting.database import PostgresConnection
from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError
from ..accounting.models import InputModel
from ..accounting.service import now
from ..accounting.catalog import CatalogService
from ..accounting.queries import inactive_source_sql
from ..periodic.authority import ClosingAuthorityService
from ..subledger.auxiliary import DIMENSIONS, _entity_valid
from ..tplus.authority import authority_summary
from .effective import VERSION_AT_PERIOD
from .service import _fingerprint

Word = Literal["记", "收", "付", "转"]


class Decision(InputModel):
    expected_version: int = Field(strict=True, ge=1)
    reason: StrictStr = Field(min_length=3, max_length=500)


class SetupDraft(InputModel):
    expected_version: int = Field(strict=True, ge=0)
    source: Literal["local", "external"]
    external_id: StrictStr = Field(default="", max_length=80)
    levels: StrictStr = Field(default="4-2-2-2", pattern=r"^4(-[1-6]){0,5}$")
    currency: Literal["CNY"] = "CNY"
    unit_decimals: int = Field(default=2, ge=0, le=10, strict=True)
    quantity_decimals: int = Field(default=2, ge=0, le=10, strict=True)
    words: dict[Word, Word]
    reason: StrictStr = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def complete(self):
        if set(self.words) != set("记收付转"):
            raise ValueError("请逐项核对记、收、付、转四种凭证字")
        if (self.source == "external") != bool(self.external_id):
            raise ValueError("接入 T+ 时须指定唯一外部账套编号")
        if sum(map(int, self.levels.split("-"))) > 30:
            raise ValueError("科目编码总长不能超过30")
        return self


def require_open(conn, book):
    if not conn.execute(
        "SELECT 1 FROM periods p WHERE p.book_id=? AND p.period=? AND p.status='open' "
        "AND NOT EXISTS(SELECT 1 FROM internal_period_locks l WHERE l.book_id=p.book_id AND l.period=p.period)",
        (book["id"], book["period"]),
    ).fetchone():
        raise AccountingError("当前期间已关闭或锁定，不能修改核算设置", 409)


def check_aux(conn, book, aux):
    if not isinstance(aux, dict) or any(
        k not in DIMENSIONS
        or not isinstance(v, str)
        or not v.strip()
        or not _entity_valid(conn, book, k, v)
        for k, v in aux.items()
    ):
        raise AccountingError("辅助档案已停用、类型不符或不属于本企业，请按档案重新选择", 422)


def _latest(conn, book_id):
    return conn.execute(
        "SELECT * FROM book_setup_events WHERE book_id=? ORDER BY version DESC,state ASC LIMIT 1",
        (book_id,),
    ).fetchone()


def _facts(conn, book_id):
    book = conn.execute(
        "SELECT b.id,b.firm_id,b.company_id,b.period,p.ledger_id FROM books b "
        "JOIN ledger_periods p ON p.book_id=b.id WHERE b.id=?",
        (book_id,),
    ).fetchone()
    if not book:
        raise AccountingError("账套不存在或无权访问", 404)
    period, ledger = book["period"], book["ledger_id"]
    pol = conn.execute(
        "SELECT id,version,standard_kind,taxpayer_kind,formal_book_system,formal_book_system_name,"
        "industry,currency,approved_by,is_synthetic FROM accounting_policies WHERE ledger_id=? AND status='active' "
        "AND effective_from<=? AND (effective_to IS NULL OR effective_to>=?)",
        (ledger, period, period),
    ).fetchone()
    binding = conn.execute(
        "SELECT b.package_version_id,b.snapshot_fingerprint,p.policy_id FROM opening_bindings b "
        "JOIN opening_package_versions v ON v.id=b.package_version_id AND v.status='frozen' AND b.snapshot_fingerprint=v.config_fingerprint "
        "JOIN opening_packages p ON p.id=v.package_id AND p.ledger_id=b.ledger_id AND p.target_period=b.period "
        "WHERE b.book_id=? AND b.ledger_id=? AND b.status='active'",
        (book_id, ledger),
    ).fetchone()
    accounts = [
        dict(x)
        for x in conn.execute(
            "SELECT a.id,a.status,v.version AS current_version,v.code,v.name,v.parent_account_id,v.is_leaf,"
            "v.normal_balance,v.category,v.effective_from,v.effective_to,v.auxiliary_requirements FROM ledger_accounts a "
            "JOIN ledger_account_versions v ON v.account_id=a.id AND v.version="
            + VERSION_AT_PERIOD
            + " WHERE a.ledger_id=? ORDER BY v.code,a.id",
            (period, ledger),
        ).fetchall()
    ]
    maps = [
        dict(x)
        for x in conn.execute(
            "SELECT m.book_account_code,m.account_id,m.account_version,c.version,c.active,"
            "c.auxiliary_requirements FROM ledger_account_mappings m JOIN accounts c ON c.book_id=m.book_id AND c.code=m.book_account_code "
            "WHERE m.book_id=? AND m.ledger_id=? ORDER BY m.book_account_code",
            (book_id, ledger),
        ).fetchall()
    ]
    for a in accounts + maps:
        a["auxiliary_requirements"] = json.loads(a["auxiliary_requirements"])
    basis = authority_summary(conn, book["firm_id"], book["company_id"])
    close = ClosingAuthorityService._authority(conn, book["company_id"])
    return {
        "book": dict(book),
        "policy": dict(pol) if pol else None,
        "opening": dict(binding) if binding else None,
        "accounts": accounts,
        "mappings": maps,
        "authority": basis["authority"],
        "authority_version": basis["version"],
        "closing": close["mode"] if close["confirmed"] else None,
        "profile_id": close["profile_id"],
    }


def mapping_impact(conn, dialect, book_id):
    """Scope stale checks to the edited code, without exposing individual draft IDs."""
    codes = {
        r["code"]: {"version": r["version"], "drafts": [], "templates": []}
        for r in conn.execute(
            "SELECT code,version FROM accounts WHERE book_id=? AND active=1", (book_id,)
        ).fetchall()
    }
    for row in conn.execute(
        "SELECT DISTINCT l.account_code,d.id,d.version FROM drafts d JOIN draft_lines l ON l.draft_id=d.id AND l.book_id=d.book_id "
        "JOIN sources s ON s.id=d.source_id AND s.book_id=d.book_id WHERE d.book_id=? AND d.status='draft' AND NOT ("
        + inactive_source_sql(dialect)
        + ") ORDER BY l.account_code,d.id",
        (book_id,),
    ).fetchall():
        if row["account_code"] in codes:
            codes[row["account_code"]]["drafts"].append((row["id"], row["version"]))
    for row in CatalogService._templates(conn, book_id, active_only=True):
        template = CatalogService._template(row)
        for code in {line["account_code"] for line in template["lines"]} & codes.keys():
            codes[code]["templates"].append((template["id"], template["version"]))
    return {
        code: dict(
            pending=len(facts["drafts"]),
            templates=len(facts["templates"]),
            snapshot=_fingerprint([book_id, code, facts]),
        )
        for code, facts in codes.items()
    }


def _impact(conn, facts):
    # Counts follow the current mapping. Posted vouchers keep their stable account ID.
    book_id = facts["book"]["id"]
    result = {
        a["id"]: {"opening_cents": None, "drafts": 0, "vouchers": 0} for a in facts["accounts"]
    }
    if facts["opening"]:
        for r in conn.execute(
            "SELECT account_id,SUM(opening_cents) AS total FROM opening_lines WHERE package_version_id=? GROUP BY account_id",
            (facts["opening"]["package_version_id"],),
        ).fetchall():
            if r["account_id"] in result:
                result[r["account_id"]]["opening_cents"] = int(r["total"])
    for key, sql in (
        (
            "drafts",
            "SELECT m.account_id,COUNT(DISTINCT d.draft_id) AS total FROM draft_lines d JOIN ledger_account_mappings m ON m.book_id=d.book_id AND m.book_account_code=d.account_code WHERE d.book_id=? GROUP BY m.account_id",
        ),
        (
            "vouchers",
            "SELECT l.account_id,COUNT(DISTINCT v.id) AS total FROM voucher_lines l JOIN vouchers v ON v.id=l.voucher_id WHERE v.book_id=? GROUP BY l.account_id",
        ),
    ):
        for r in conn.execute(sql, (book_id,)).fetchall():
            if r["account_id"] in result:
                result[r["account_id"]][key] = r["total"]
    return result


def _issues(conn, facts, config):
    issues = []
    if config.get("words"):
        seen = set()
        for row in conn.execute(
            "SELECT voucher_type,voucher_no FROM vouchers WHERE book_id=?",
            (facts["book"]["id"],),
        ).fetchall():
            key = (config["words"].get(row["voucher_type"], row["voucher_type"]), row["voucher_no"])
            if key in seen:
                issues.append(
                    f"凭证字合并后 {key[0]}-{key[1]} 重号，请保留原凭证号并调整凭证字对照"
                )
                break
            seen.add(key)
    policy = facts["policy"]
    if not policy or not policy["approved_by"]:
        issues.append("缺少经独立核准的本期核算政策，请先办理核算政策")
    elif policy["is_synthetic"] or policy["formal_book_system"] != config["source"]:
        issues.append("核算政策为演练数据或正式账来源不一致")
    external = config["source"] == "external"
    if external != (facts["authority"] == "external"):
        issues.append("请先在财务软件交接中核对主账来源")
    if (external and facts["closing"] not in ("hybrid", "tplus_voucher")) or (
        not external and facts["closing"] in ("hybrid", "tplus_voucher")
    ):
        issues.append("结转方式与主账来源不一致，请先核定结转方式")
    if not facts["opening"] or not policy or facts["opening"]["policy_id"] != policy["id"]:
        issues.append("请绑定与本期核算政策一致的已冻结期初")
    if not facts["mappings"]:
        issues.append("尚未完成制单科目与正式科目映射")
    chart = {a["id"]: a for a in facts["accounts"]}
    period = facts["book"]["period"]
    levels = list(map(int, config["levels"].split("-")))
    for a in chart.values():
        p = chart.get(a["parent_account_id"])
        if a["parent_account_id"]:
            depth = 1
            seen = {a["id"]}
            while p and p["id"] not in seen:
                seen.add(p["id"])
                depth += 1
                if not p["parent_account_id"]:
                    break
                p = chart.get(p["parent_account_id"])
            parent = chart.get(a["parent_account_id"])
            if (
                not p
                or p["parent_account_id"]
                or parent["is_leaf"]
                or depth > len(levels)
                or not re.fullmatch(
                    re.escape(parent["code"]) + r"\.?[0-9]{" + str(levels[depth - 1]) + "}",
                    a["code"],
                )
            ):
                issues.append(f"{a['code']} 上级或编码级长不匹配")
    if facts["opening"]:
        lines = conn.execute(
            "SELECT line_no,account_id,account_version,aux_json FROM opening_lines WHERE package_version_id=? ORDER BY line_no",
            (facts["opening"]["package_version_id"],),
        ).fetchall()
        verified = set()
        for line in lines:
            a = chart.get(line["account_id"])
            if (
                not a
                or line["account_version"] != a["current_version"]
                or not a["is_leaf"]
                or a["status"] != "active"
                or a["effective_from"] > period
                or (a["effective_to"] and a["effective_to"] < period)
            ):
                issues.append(f"期初第{line['line_no']}行的正式科目已失效，请重新核对期初")
                continue
            aux = json.loads(line["aux_json"])
            key = (a["id"], line["aux_json"])
            if key in verified:
                continue
            if not isinstance(aux, dict) or set(aux) != set(a["auxiliary_requirements"]):
                issues.append(f"{a['code']} 期初辅助与科目要求不一致，请核对档案和期初")
                continue
            try:
                check_aux(conn, facts["book"], aux)
                verified.add(key)
            except AccountingError:
                issues.append(f"{a['code']} 期初辅助档案不可用，请核对档案和期初")
    for m in facts["mappings"]:
        a = chart.get(m["account_id"])
        if (
            not a
            or not a["is_leaf"]
            or a["status"] != "active"
            or not m["active"]
            or a["current_version"] != m["account_version"]
            or a["effective_from"] > period
            or (a["effective_to"] and a["effective_to"] < period)
        ):
            issues.append(m["book_account_code"] + " 映射失效，请选择本期有效的末级科目")
        elif set(a["auxiliary_requirements"]) != set(m["auxiliary_requirements"]):
            issues.append(m["book_account_code"] + " 辅助核算要求不一致")
    return issues


def _basis(conn, book_id, facts=None):
    if isinstance(conn, PostgresConnection):
        value = conn.execute("SELECT accounting.book_setup_basis(?)", (book_id,)).fetchone()[0]
        if not value:
            raise AccountingError("账套范围或授权已变化", 403)
        return value
    return _fingerprint(facts or _facts(conn, book_id))


def active_config(conn, book):
    event = _latest(conn, book["id"])
    if not event:
        return None
    if event["state"] != "active":
        raise AccountingError("账套启用申请尚未独立核准", 409)
    if _basis(conn, book["id"]) != event["basis_hash"]:
        raise AccountingError("核算配置已变化，请重新核准账套启用", 409)
    return json.loads(event["config_json"])


def archives_for(conn, actor, book):
    rows = conn.execute(
        "SELECT id,code,name,kind,active,version FROM company_master_entities WHERE firm_id=? AND company_id=? "
        "AND kind IN ('counterparty','project') ORDER BY kind,code",
        (actor.firm_id, book["company_id"]),
    ).fetchall()
    archives = [dict(r) for r in rows]
    for dim, sql in [
        ("department", "SELECT id,name FROM departments WHERE company_id=? ORDER BY name,id"),
        (
            "employee",
            "SELECT u.id,u.name FROM users u JOIN company_memberships m ON m.user_id=u.id WHERE m.company_id=? AND u.active=1 ORDER BY u.name,u.id",
        ),
    ]:
        archives.extend(
            {"id": r["id"], "name": r["name"], "code": r["id"], "kind": dim, "active": 1}
            for r in conn.execute(sql, (book["company_id"],)).fetchall()
        )
    return archives


class Foundation:
    def __init__(self, opening):
        self.opening = opening
        self.db = opening.db

    def _scope(self, conn, actor, book_id, write=False):
        book = AccessControl().book(conn, actor, book_id, "review" if write else "read")
        ledger = conn.execute(
            "SELECT ledger_id FROM ledger_periods WHERE book_id=?", (book_id,)
        ).fetchone()
        if not ledger:
            raise AccountingError("请先接入长期账套", 409)
        self.opening._ledger(conn, actor, ledger["ledger_id"])
        if write:
            require_open(conn, book)
        return book

    def options(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = AccessControl().book(conn, actor, book_id, "read")
            if not (book["permissions"]["edit"] or book["permissions"]["review"]):
                raise AccountingError("无权维护分录", 403)
            row = _latest(conn, book_id)
            return {
                "book_id": book_id,
                "items": [a for a in archives_for(conn, actor, book) if a["active"]]
                if row
                else None,
            }

    def overview(self, actor, book_id):
        with self.db.transaction(actor=actor) as conn:
            book = self._scope(conn, actor, book_id)
            from ..accounting.decision_history import policy_basis

            facts = _facts(conn, book_id)
            archives = archives_for(conn, actor, book)
            event = _latest(conn, book_id)
            config = (
                json.loads(event["config_json"])
                if event
                else {
                    "levels": "4-2-2-2",
                    "source": "external" if facts["authority"] == "external" else "local",
                }
            )
            blockers = _issues(conn, facts, config)
            status = event["state"] if event else "not_started"
            if event and event["basis_hash"] != _basis(conn, book_id, facts):
                status = "stale"
                blockers.insert(0, "科目、政策或期初已变化，请重新提交启用申请")
            writable = book["permissions"]["review"]
            try:
                require_open(conn, book)
            except AccountingError:
                writable = False
            history = [
                dict(r)
                for r in conn.execute(
                    "SELECT version,state,reason,created_at,created_by,approved_by FROM book_setup_events WHERE book_id=? ORDER BY version DESC,state LIMIT 20",
                    (book_id,),
                ).fetchall()
            ]
            return {
                **facts,
                "decision_basis": policy_basis(conn, book),
                "impact": _impact(conn, facts),
                "mapping_impact": mapping_impact(conn, self.db.dialect, book_id),
                "archives": archives,
                "config": config,
                "blockers": blockers,
                "history": history,
                "status": status,
                "can_write": writable,
                "version": event["version"] if event else 0,
                "can_approve": bool(
                    writable
                    and status == "pending"
                    and actor.user_id != event["created_by"]
                    and not blockers
                ),
            }

    def save(self, actor, book_id, request):
        return self._append(actor, book_id, request, False)

    def approve(self, actor, book_id, request):
        return self._append(actor, book_id, request, True)

    def _append(self, actor, book_id, request, approve):
        with self.db.transaction(actor=actor) as read:
            company = AccessControl().book(read, actor, book_id, "review")["company_id"]
        with self.db.transaction(
            actor=actor, write=True, company_id=company, write_scope="company"
        ) as conn:
            book = self._scope(conn, actor, book_id, True)
            prior = _latest(conn, book_id)
            version = prior["version"] if prior else 0
            if version != request.expected_version:
                raise AccountingError("启用申请版本已变化，请刷新", 409)
            facts = _facts(conn, book_id)
            ledger = facts["book"]["ledger_id"]
            basis = _basis(conn, book_id, facts)
            if approve:
                if not prior or prior["state"] != "pending":
                    raise AccountingError("没有待核准的申请", 409)
                if actor.user_id == prior["created_by"]:
                    raise AccountingError("请由另一位有权人员独立核准", 409)
                if prior["basis_hash"] != basis:
                    raise AccountingError("配置已变化，请重新提交启用申请", 409)
                config = json.loads(prior["config_json"])
                blockers = _issues(conn, facts, config)
                if blockers:
                    raise AccountingError("；".join(blockers[:5]), 409)
                maker = prior["created_by"]
            else:
                version += 1
                config = request.model_dump(exclude={"expected_version", "reason"})
                maker = actor.user_id
            if conn.execute(
                "SELECT 1 FROM tplus_export_batches WHERE book_id=? AND status<>'receipt_matched'",
                (book_id,),
            ).fetchone():
                raise AccountingError("仍有在途回执，请先核对后再申请", 409)
            active = conn.execute(
                "SELECT config_json FROM book_setup_events WHERE book_id=? AND state='active' ORDER BY version DESC LIMIT 1",
                (book_id,),
            ).fetchone()
            if (
                active
                and config != json.loads(active["config_json"])
                and conn.execute("SELECT 1 FROM vouchers WHERE book_id=?", (book_id,)).fetchone()
            ):
                raise AccountingError("本期已有正式凭证，不能改变已启用的账套参数", 409)
            if config["external_id"]:
                if isinstance(conn, PostgresConnection):
                    # An external book number is unique across this firm's ledgers.
                    # Lock the same normalized key before the conflict read.
                    conn.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(?), hashtext(lower(?)))",
                        ("book-setup:" + actor.firm_id, config["external_id"]),
                    )
                    conflict = conn.execute(
                        "SELECT accounting.book_setup_conflict(?,?)",
                        (book_id, config["external_id"]),
                    ).fetchone()[0]
                else:
                    conflict = conn.execute(
                        "SELECT 1 FROM book_setup_events e WHERE e.firm_id=? AND e.ledger_id<>? "
                        "AND lower(json_extract(e.config_json,'$.external_id'))=lower(?) "
                        "AND (e.state='active' OR NOT EXISTS(SELECT 1 FROM book_setup_events n "
                        "WHERE n.book_id=e.book_id AND n.version>e.version)) LIMIT 1",
                        (actor.firm_id, ledger, config["external_id"]),
                    ).fetchone()
                if conflict:
                    raise AccountingError("外部账套编号已关联其他账套", 409)
            state = "active" if approve else "pending"
            conn.execute(
                "INSERT INTO book_setup_events(book_id,firm_id,company_id,ledger_id,version,state,config_json,basis_hash,created_by,approved_by,reason,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    book_id,
                    actor.firm_id,
                    book["company_id"],
                    ledger,
                    version,
                    state,
                    json.dumps(config, ensure_ascii=False, sort_keys=True),
                    basis,
                    maker,
                    actor.user_id if approve else None,
                    request.reason,
                    now(),
                ),
            )
            self.opening._audit(
                conn,
                actor,
                ledger,
                "opening.setup." + state,
                book_id,
                {"version": version, "basis": basis, "reason": request.reason},
            )
            return {
                "status": state,
                "version": version,
                "approved_by": actor.user_id if approve else None,
                "blockers": _issues(conn, facts, config),
            }
