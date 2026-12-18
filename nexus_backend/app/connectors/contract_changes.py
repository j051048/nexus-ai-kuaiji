"""Dated full snapshots of an existing fleet contract in its original ledger."""

import json

from ..accounting.access import AccessControl
from ..accounting.domain import AccountingError


def effective_version(versions, day):
    # An inaccessible change must not cause fallback to the earlier version.
    selected = [v for v in versions if v[1].get("effective_date", "") <= day]
    if not selected or any(not v[0] for v in selected):
        return None, {}
    return max(selected, key=lambda v: v[1].get("effective_date", ""))


def contract_history(conn, actor, book, key):
    entries = conn.execute(
        "SELECT r.id, r.record_json, i.book_id FROM connector_records r "
        "JOIN connector_imports i ON i.id=r.first_import_id AND i.firm_id=r.firm_id AND i.company_id=r.company_id "
        "LEFT JOIN ledger_periods s ON s.book_id=i.book_id AND s.company_id=r.company_id AND s.firm_id=r.firm_id "
        "LEFT JOIN ledger_periods d ON d.book_id=? AND d.ledger_id=s.ledger_id AND d.company_id=s.company_id AND d.firm_id=s.firm_id "
        "WHERE r.firm_id=? AND r.company_id=? AND r.channel='chuguan_contract' "
        "AND (i.book_id=? OR d.ledger_id IS NOT NULL) AND (r.external_key=? OR substr(r.external_key,1,?)=?)",
        (book["id"], actor.firm_id, book["company_id"], book["id"], key, len(key) + 1, key + "@"),
    ).fetchall()
    versions = []
    access = AccessControl()
    checked = {book["id"]: True}
    for row in entries:
        snapshot = json.loads(row["record_json"])
        if snapshot.get("contract_no") != key:
            continue
        bid = row["book_id"]
        if bid not in checked:
            try:
                access.book(conn, actor, bid)
                checked[bid] = True
            except AccountingError as exc:
                if exc.status not in (403, 404):
                    raise
                checked[bid] = False
        versions.append((row["id"] if checked[bid] else None, snapshot))
    return versions


def check_change(conn, actor, book, record):
    if not record.get("change_type"):
        return
    day = record["effective_date"]
    if not book or book["period_status"] != "open" or day[:7] != book["period"]:
        raise ValueError("请在变更生效所在的开放期间登记合同变更")
    key = record["contract_no"]
    versions = contract_history(conn, actor, book, key)
    if not versions or any(not version[0] for version in versions):
        raise ValueError("缺少可核对的本账套原合同或变更记录")
    if any(v[1] == record for v in versions):
        return
    for _, prior in versions:
        if prior.get("effective_date", "") >= day or prior.get("signed_date", "") > day:
            raise ValueError("合同变更须按生效日期顺序登记，同日请合并为一个版本")
        if prior.get("status") not in ("active", "有效", "生效", "执行中"):
            raise ValueError("合同已终止或状态待核对，不能继续变更")
    rows = conn.execute(
        "SELECT r.record_json FROM connector_records r "
        "JOIN connector_record_links l ON l.record_id=r.id AND l.firm_id=r.firm_id AND l.company_id=r.company_id "
        "WHERE r.firm_id=? AND r.company_id=? AND r.channel='chuguan_receivable' "
        "AND l.engine='receivable_register' AND l.entity_type='income_confirmation'",
        (actor.firm_id, book["company_id"]),
    ).fetchall()
    for row in rows:
        item = json.loads(row["record_json"])
        if item.get("contract_no") == key and item.get("receivable_date", "") >= day:
            raise ValueError("生效日之后已有收入确认单，须先按原单处理更正")
