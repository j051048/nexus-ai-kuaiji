"""Shared period-end amounts by account and auxiliary dimensions."""

import json
from ..accounting.domain import AccountingError


def pl_balances(conn, book, *, include_closing=False):
    """Generate against pre-close movements, verify the lock against actual balances."""
    binding = conn.execute(
        "SELECT * FROM opening_bindings WHERE book_id=? AND status='active'", (book["id"],)
    ).fetchone()
    if not binding:
        raise AccountingError("未绑定期初，不能结转", 409)
    closing_vouchers = (
        []
        if include_closing
        else [
            row[0]
            for row in conn.execute(
                "SELECT voucher_id FROM periodic_runs WHERE book_id=? AND kind='closing' "
                "AND status='posted' AND voucher_id IS NOT NULL",
                (book["id"],),
            )
        ]
    )
    rows = conn.execute(
        "SELECT l.account_id,l.category_snapshot AS category,l.aux_json,"
        "SUM(l.debit_cents) AS debit,SUM(l.credit_cents) AS credit "
        "FROM voucher_lines l JOIN vouchers v ON v.id=l.voucher_id WHERE v.book_id=? "
        + (
            "AND v.id NOT IN (" + ",".join("?" * len(closing_vouchers)) + ") "
            if closing_vouchers
            else ""
        )
        + "GROUP BY l.account_id,l.category_snapshot,l.aux_json",
        (book["id"], *closing_vouchers),
    ).fetchall()
    opening_rows = conn.execute(
        "SELECT ol.account_id,v.category,ol.aux_json,SUM(ol.opening_cents) AS amount "
        "FROM opening_lines ol JOIN ledger_account_versions v "
        "ON v.account_id=ol.account_id AND v.version=ol.account_version "
        "WHERE ol.package_version_id=? "
        "GROUP BY ol.account_id,v.category,ol.aux_json",
        (binding["package_version_id"],),
    ).fetchall()

    def aux_dict(raw):
        try:
            value = json.loads(raw or "{}")
        except (TypeError, ValueError):
            value = {}
        return value if isinstance(value, dict) else {}

    balances = {}
    for row in rows:
        aux_json = json.dumps(aux_dict(row["aux_json"]), ensure_ascii=False, sort_keys=True)
        key = (row["account_id"], aux_json)
        entry = balances.setdefault(
            key,
            {
                "account_id": row["account_id"],
                "aux": aux_dict(row["aux_json"]),
                "categories": set(),
                "balance": 0,
            },
        )
        entry["categories"].add(row["category"] or "")
        entry["balance"] += int(row["debit"]) - int(row["credit"])
    for row in opening_rows:
        aux_json = json.dumps(aux_dict(row["aux_json"]), ensure_ascii=False, sort_keys=True)
        key = (row["account_id"], aux_json)
        entry = balances.setdefault(
            key,
            {
                "account_id": row["account_id"],
                "aux": aux_dict(row["aux_json"]),
                "categories": set(),
                "balance": 0,
            },
        )
        entry["categories"].add(row["category"] or "")
        entry["balance"] += int(row["amount"])
    result = []
    for entry in balances.values():
        categories = {value for value in entry["categories"] if value}
        if len(categories) > 1:
            raise AccountingError("同一科目辅助余额存在多个分类版本，请先核对旧版本", 409)
        if entry["balance"] == 0:
            continue
        result.append(
            {
                "account_id": entry["account_id"],
                "aux": entry["aux"],
                "category": next(iter(categories), ""),
                "balance": entry["balance"],
            }
        )
    result.sort(
        key=lambda value: (
            value["account_id"],
            json.dumps(value["aux"], ensure_ascii=False, sort_keys=True),
        )
    )
    return result
