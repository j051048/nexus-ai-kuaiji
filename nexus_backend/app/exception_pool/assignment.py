"""Pool assignments route visible work, never confer the right to act."""

import json

from ..accounting.access import AccessControl
from ..accounting.database import PostgresConnection
from ..accounting.domain import AccountingError, Actor

# Shared by queue selection and live item assignment. A desk is not a grant.
INSPECTION_DESKS = {
    "tax": (("invoice", "followup_invoice"), "税务会计"),
    "cashier": (("bank", "followup_bank_import"), "出纳"),
    "accountant": (
        ("materials", "followup_bank_intake", "followup_auto_draft", "industry", "sheetprepare"),
        "核算会计",
    ),
    "reviewer": (("close", "sheetconfirm"), "财务主管"),
    "archive": (("tplus",), "档案员"),
}
SOURCE_STEPS = {"sheetconfirm", "sheetprepare"}


def inspection_code(item):
    prefix, _, tail = item["dedup_key"].partition(":")
    return tail.partition(":")[0] if prefix == "inspection" else ""


def _sheet_record(conn, item):
    from .sheet_checks import source_sheet

    source = source_sheet(conn, item)
    if not source:
        return None
    return conn.execute(
        "SELECT id,created_by,confirmed_by,status FROM fsc_import_envelopes "
        "WHERE id=? AND firm_id=? AND company_id=? AND book_id=? AND fingerprint=?",
        (source["id"], item["firm_id"], item["company_id"], item["book_id"], source["fingerprint"]),
    ).fetchone()


def replaced_steps(conn, firm_id, company_id, book_id):
    """Match only audited successor versions of the same batch, never another upload."""
    from .inspection_rules import source_key

    rows = conn.execute(
        "SELECT old.id,old.sha256,n.id AS current_id,v.detail_json "
        "FROM fsc_import_envelopes old JOIN fsc_import_envelopes n ON n.book_id=old.book_id "
        "AND n.firm_id=old.firm_id AND n.company_id=old.company_id AND n.period=old.period "
        "AND n.source_system=old.source_system AND n.source_object=old.source_object "
        "AND n.external_id=old.external_id AND n.source_version=old.source_version+1 "
        "JOIN fsc_import_envelope_events v ON v.envelope_id=n.id AND v.actor_id=n.created_by AND v.event='sheet.revision' "
        "WHERE old.firm_id=? AND old.company_id=? AND old.book_id=? "
        "AND old.source_system='industry_original' AND old.status='superseded'",
        (firm_id, company_id, book_id),
    )
    result = {}
    for row in rows:
        detail = row["detail_json"]
        data = detail if isinstance(detail, dict) else json.loads(detail)
        if data.get("previous_id") == row["id"] and data.get("previous_sha256") == row["sha256"]:
            for code in SOURCE_STEPS:
                result[source_key(code, book_id, row["id"])] = row["current_id"]
    return result


def resolution_blocker(conn, item):
    """A manual note cannot stand in for independent confirmation or voucher creation."""
    code = inspection_code(item)
    if code not in SOURCE_STEPS:
        return None
    record = _sheet_record(conn, item)
    if not record and item["dedup_key"] in replaced_steps(
        conn, item["firm_id"], item["company_id"], item["book_id"]
    ):
        # Already assigned notices still need an explicit operator decision.
        return None
    if (
        not record
        or record["status"] != "confirmed"
        or not record["confirmed_by"]
        or record["confirmed_by"] == record["created_by"]
    ):
        return "原表尚未独立确认，请先核对原表并完成确认。"
    if code == "sheetprepare":
        from ..fsc.sheet_vouchers import _drafts

        if not _drafts(conn, item["book_id"], record["id"]):
            return "原表尚未生成凭证草稿，请先完成制单。"
    return None


def may_handle(conn, actor, item, *, access=None):
    if not item["book_id"]:
        return True  # company-level authorization is enforced separately
    from ..workspace.desks import require_desk

    access = access or AccessControl()
    code = inspection_code(item)
    desk = next((key for key, (kinds, _) in INSPECTION_DESKS.items() if code in kinds), None)
    bid = item["book_id"]
    try:
        book = access.book(conn, actor, bid)
        if book["company_id"] != item["company_id"] or book["firm_id"] != item["firm_id"]:
            return False
        if not desk:
            return True
        grant = require_desk(conn, actor, access.firm_role(conn, actor), desk)
        if grant is not None and bid not in grant:
            return False
    except AccountingError:
        return False

    rights = book["permissions"]
    if code == "industry":
        return rights["edit"] and access.can_prepare(conn, actor, book)
    if code == "materials":
        return rights["edit"]
    if code in SOURCE_STEPS:
        record = _sheet_record(conn, item)
        if not record or not rights["edit"]:
            return False
        if code == "sheetconfirm":
            return rights["review"] and record["created_by"] != actor.user_id
        return (
            rights["voucher_prepare"]
            and access.can_prepare(conn, actor, book)
            and record["confirmed_by"] != actor.user_id
        )
    return True


def restricted_handlers(conn, item):
    """Under PG RLS a reviewer cannot query other users' individual grants."""
    code = inspection_code(item)
    if not code or not isinstance(conn, PostgresConnection):
        return None
    excluded = None
    if code in SOURCE_STEPS:
        record = _sheet_record(conn, item)
        if not record:
            return []
        excluded = record["created_by" if code == "sheetconfirm" else "confirmed_by"]
    rows = conn.execute(
        "SELECT user_id,name FROM accounting.fsc_inspection_handlers(?)", (item["id"],)
    )
    return [dict(row) for row in rows if row["user_id"] != excluded]


def stale_assignment(conn, item):
    if not item["assignee_id"] or not inspection_code(item) or not item["book_id"]:
        return False
    candidates = restricted_handlers(conn, item)
    if candidates is not None:
        return not any(row["user_id"] == item["assignee_id"] for row in candidates)
    target = Actor(user_id=item["assignee_id"], firm_id=item["firm_id"])
    return not may_handle(conn, target, item)


def unclaimed_inspections(conn, actor, desk, company_id, period, book_id):
    """Restore stale assignments to the authorized desk before ordering or paging."""
    clauses = [
        "p.firm_id=?",
        "p.assignee_id IS NOT NULL",
        "p.assignee_id<>?",
        "p.merged_into IS NULL",
        "p.status<>'resolved'",
    ]
    args = [actor.firm_id, actor.user_id]
    for name, value in (("p.company_id", company_id), ("b.period", period), ("p.book_id", book_id)):
        if value:
            clauses.append(name + "=?")
            args.append(value)
    codes = INSPECTION_DESKS[desk][0]
    clauses.append("(" + " OR ".join("p.dedup_key LIKE ?" for _ in codes) + ")")
    args.extend(f"inspection:{code}:%" for code in codes)
    rows = conn.execute(
        "SELECT p.id,p.assignee_id,p.firm_id,p.company_id,p.book_id,p.dedup_key "
        "FROM exception_pool_items p JOIN books b ON b.id=p.book_id AND b.firm_id=p.firm_id AND b.company_id=p.company_id "
        "WHERE " + " AND ".join(clauses),
        args,
    ).fetchall()
    cache = {}
    for row in rows:
        code = inspection_code(row)
        key = (
            row["assignee_id"],
            row["book_id"],
            row["dedup_key"] if code in SOURCE_STEPS else code,
        )
        if key not in cache:
            cache[key] = stale_assignment(conn, row)
        if cache[key]:
            yield row["id"]
