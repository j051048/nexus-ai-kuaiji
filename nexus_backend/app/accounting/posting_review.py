"""Formal entries shown to reviewers, bound to the immutable approval audit event."""

import hashlib
import json

from ..opening.effective import VERSION_AT_PERIOD
from ..subledger.auxiliary import _entity_valid
from .domain import AccountingError

RECHECK = "正式分录或依据已变化，请重新复核后再记账或导出"


def _reviewed(conn, draft):
    row = conn.execute(
        "SELECT details FROM audit_events WHERE book_id=? AND object_id=? "
        "AND action IN ('draft.approve','draft.posting.recheck') ORDER BY id DESC LIMIT 1",
        (draft["book_id"], draft["id"]),
    ).fetchone()
    if row:
        data = json.loads(row["details"])
        if data.get("reviewed_version") == draft["version"] - (
            2 if draft["status"] == "exported" else 1
        ):
            return data.get("posting_preview")
    return None


def _archive(conn, book, kind, value):
    if kind not in {"project", "counterparty"}:
        return {"id": value} if _entity_valid(conn, book, kind, value) else None
    row = conn.execute(
        "SELECT id,code,name,version FROM company_master_entities WHERE firm_id=? "
        "AND company_id=? AND kind=? AND id=? AND active=1",
        (book["firm_id"], book["company_id"], kind, value),
    ).fetchone()
    return dict(row) if row else None


def preview(conn, draft, source, evidence, origin, lines, auxiliaries):
    b = draft["book_id"]
    approved = draft["status"] in {"approved", "exported"}
    binding = _reviewed(conn, draft) if approved else None
    if (
        approved
        and conn.execute(
            "SELECT 1 FROM vouchers WHERE book_id=? AND source_kind='draft' AND source_id=?",
            (b, draft["id"]),
        ).fetchone()
    ):
        # Older vouchers without a review snapshot must never acquire one by
        # resolving today's mappings. Their historical lines are in the ledger.
        return (binding | {"posted": True, "needs_review": False} if binding else None), []
    book = conn.execute(
        "SELECT b.id,b.period,b.firm_id,b.company_id,p.ledger_id, "
        "EXISTS (SELECT 1 FROM book_setup_events e WHERE e.book_id=b.id) AS setup "
        "FROM books b JOIN ledger_periods p ON p.book_id=b.id WHERE b.id=?",
        (b,),
    ).fetchone()
    if not book:
        return None, [RECHECK] if binding else []
    mapped = conn.execute(
        "SELECT m.book_account_code,m.created_at,m.created_by,m.account_version,v.account_id,"
        "v.code,v.name,v.normal_balance,v.auxiliary_requirements,v.status,v.is_leaf,v.effective_to,"
        "a.status AS account_status,c.version AS chart_version,"
        + VERSION_AT_PERIOD
        + " AS effective_version "
        "FROM ledger_account_mappings m JOIN ledger_accounts a ON a.id=m.account_id AND a.ledger_id=m.ledger_id "
        "JOIN ledger_account_versions v ON v.account_id=a.id AND v.version=m.account_version "
        "JOIN accounts c ON c.book_id=m.book_id AND c.code=m.book_account_code "
        "WHERE m.book_id=? AND m.ledger_id=? AND m.book_account_code IN "
        "(SELECT account_code FROM draft_lines WHERE draft_id=? AND book_id=?)",
        (book["period"], b, book["ledger_id"], draft["id"], b),
    ).fetchall()
    if not mapped and not book["setup"] and not binding:
        return None, []
    mappings = {x["book_account_code"]: x for x in mapped}
    formal = []
    issues = []
    for i, line in enumerate(lines, 1):
        code = line["account_code"]
        m = mappings.get(code)
        if not m:
            if book["setup"] or binding:
                issues.append(f"第 {i} 行科目 {code} 尚未映射到长期稳定科目，请先核对科目对照")
            continue
        if (
            m["status"] != "active"
            or m["account_status"] != "active"
            or not m["is_leaf"]
            or m["effective_version"] != m["account_version"]
            or (m["effective_to"] and m["effective_to"] < book["period"])
        ):
            issues.append(f"第 {i} 行科目 {code} 的正式科目或版本已失效，请重新选择")
        aux = auxiliaries.get(line["ordinal"], {})
        required = set(json.loads(m["auxiliary_requirements"]))
        if required - set(aux):
            issues.append(f"第 {i} 行正式科目 {m['code']} 缺少必需的辅助核算")
        archives = {}
        for key, val in aux.items():
            item = _archive(conn, book, key, val)
            if not item and (book["setup"] or key in required):
                issues.append(f"第 {i} 行辅助档案未匹配、重名或已停用，请按企业档案重新选择")
            archives[key] = item
        formal.append(
            {
                "source_code": code,
                "chart_version": m["chart_version"],
                "account_id": m["account_id"],
                "account_version": m["account_version"],
                "mapped_at": m["created_at"],
                "mapped_by": m["created_by"],
                "code": m["code"],
                "name": m["name"],
                "normal_balance": m["normal_balance"],
                "debit_cents": line["debit_cents"],
                "credit_cents": line["credit_cents"],
                "auxiliary_values": aux,
                "archives": archives,
            }
        )
    evidence_version = conn.execute(
        "SELECT MAX(id) FROM source_evidence WHERE book_id=? AND source_id=?", (b, source["id"])
    ).fetchone()[0]
    facts = {
        "book_id": b,
        "ledger_id": book["ledger_id"],
        "draft_id": draft["id"],
        "source_id": source["id"],
        "description": draft["description"],
        "evidence_ref": evidence,
        "evidence_version": evidence_version,
        "business_origin": origin,
        "lines": formal,
    }
    fp = hashlib.sha256(
        json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    changed = approved and (not binding or binding.get("fingerprint") != fp)
    if changed:
        issues.append(RECHECK)
    return facts | {"fingerprint": fp, "needs_review": changed, "posted": False}, issues


def recheck(conn, actor, book, draft, value, expected_policy_version):
    from .review_policy import ReviewPolicyService
    from ..opening.foundation import active_config, require_open

    require_open(conn, book)
    active_config(conn, book)
    receipt = ReviewPolicyService.approved_receipt(conn, draft)
    if value["review_responsibility"]["state"] != "reviewed":
        raise AccountingError("历史审核缺少事务所依据，请先办理旧稿补核", 409)
    preview = value["posting_preview"]
    if not preview["needs_review"] or preview["posted"] or value["source_inactive"]:
        raise AccountingError("当前凭证无需补核，或已记账、来源已失效", 409)
    if actor.user_id == receipt["maker_user_id"] or any(
        x["mapped_by"] == actor.user_id for x in preview["lines"]
    ):
        raise AccountingError("请由制单和科目映射维护人员以外的会计独立复核", 403)
    if expected_policy_version != receipt["policy_version"] and not (
        expected_policy_version is None and not receipt["policy_version"]
    ):
        raise AccountingError("复核政策已变化，请重新核对", 409)
    return receipt
