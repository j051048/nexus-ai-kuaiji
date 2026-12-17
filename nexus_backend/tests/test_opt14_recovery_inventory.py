"""OPT14: recovery inventory must bind funding, write-off and OPT evidence.

The release proof is intentionally stricter than an ordinary backup check:
accounts, source text and external document keys are hashed, yet changing any
of them invalidates the digest. Missing OPT contract tables or columns must
fail closed instead of silently releasing a restored environment.
"""

from __future__ import annotations

import json

import pytest

from scripts import release_recovery_hold as release
from test_n03_recovery import InventoryConnection


REQUIRED = {
    "payment_sources": (
        "book_id",
        "source_key",
        "approval_status",
        "source_status",
        "settlement_status",
        "approved_amount_cents",
        "paid_amount_cents",
        "payee_account",
    ),
    "book_funding_policies": ("book_id", "mode"),
    "book_funding_authorizations": ("book_id", "user_id", "auth_role", "state"),
    "payment_orders": ("book_id", "funding_source_id", "maker_user_id", "status"),
    "payment_ledger_entries": ("book_id", "funding_source_id", "payment_order_id"),
    "tax_external_verifications": ("book_id", "period", "decision", "return_fingerprint"),
    "writeoff_bank_files": ("book_id", "bank", "sha256"),
    "writeoff_receipts": ("book_id", "external_key", "state"),
    "writeoff_statement_meta": ("line_id", "book_id", "external_key"),
    "writeoff_orders": (
        "book_id",
        "order_no",
        "writeoff_status",
        "voucher_status",
        "total_cents",
    ),
    "writeoff_allocations": ("order_id", "item_id", "amount_cents", "status"),
    "writeoff_reversals": ("order_id", "idempotency_key", "request_fingerprint"),
    "writeoff_exceptions": ("book_id", "kind", "dedup_key"),
    "writeoff_events": ("book_id", "order_id", "kind", "detail_json"),
    "assistant_group_policy_grants": ("policy_id", "grantor_company_id", "grantee_company_id"),
}


def test_all_opt_tables_are_bound_to_the_release_inventory():
    missing = sorted(set(REQUIRED) - set(release.INVENTORY_TABLES))
    assert missing == [], f"恢复清单缺少 OPT 表：{missing}"
    missing_declared = sorted(set(REQUIRED) - set(release.REQUIRED_COLUMNS))
    assert missing_declared == [], f"恢复清单缺少 OPT 字段声明：{missing_declared}"


@pytest.mark.parametrize("table,fields", sorted(REQUIRED.items()))
def test_opt_business_fields_are_required(table, fields):
    declared = release.REQUIRED_COLUMNS[table]
    missing = [name for name in fields if name not in declared]
    assert missing == [], f"{table} 缺少字段：{missing}"


def _row(table, **changes):
    row = dict.fromkeys(release.REQUIRED_COLUMNS[table])
    row.update(
        id="synthetic-" + table,
        firm_id="firm-a",
        company_id="company-a",
        book_id="book-a",
        created_by="accountant-a",
        created_at="2026-10-01T00:00:00+00:00",
    )
    row.update(changes)
    return row


def test_funding_account_and_source_text_are_hashed_but_content_bound():
    connection = InventoryConnection()
    connection.tables["payment_sources"] = [
        _row(
            "payment_sources",
            source_key="oa_approval:OA-2026-001",
            source_ref="private-supplier-reference",
            supplier_name="私有供应商名称",
            payee_account="6222000011112222",
            review_reason="私有复核说明",
            approved_amount_cents=10000,
            paid_amount_cents=0,
        )
    ]
    first = release.pending_inventory(connection)
    wired = first["tables"]["payment_sources"][0]
    serialized = json.dumps(first, ensure_ascii=False)
    for secret in ("6222000011112222", "私有供应商名称", "私有复核说明", "private-supplier"):
        assert secret not in serialized
    assert wired["payee_account"] != "6222000011112222"
    assert wired["source_key"] == "oa_approval:OA-2026-001"

    connection.tables["payment_sources"][0]["payee_account"] = "6222000033334444"
    assert release.pending_inventory(connection)["sha256"] != first["sha256"]
    connection.tables["payment_sources"][0]["payee_account"] = "6222000011112222"
    connection.tables["payment_sources"][0]["paid_amount_cents"] = 10000
    assert release.pending_inventory(connection)["sha256"] != first["sha256"]


@pytest.mark.parametrize(
    "table,field,value",
    [
        ("writeoff_orders", "writeoff_status", "confirmed"),
        ("writeoff_orders", "voucher_id", "voucher-a"),
        ("writeoff_orders", "total_cents", 99),
        ("writeoff_allocations", "subledger_allocation_id", "allocation-a"),
        ("writeoff_receipts", "matched_line_id", "line-a"),
        ("writeoff_events", "detail_json", '{"private":"event detail"}'),
        ("payment_ledger_entries", "funding_source_id", "source-b"),
        ("assistant_group_policy_grants", "revoked_at", "2026-10-02T00:00:00+00:00"),
        ("tax_external_verifications", "decision", "matched"),
    ],
)
def test_changing_opt_evidence_invalidates_the_release_digest(table, field, value):
    connection = InventoryConnection()
    connection.tables[table] = [_row(table)]
    before = release.pending_inventory(connection)
    connection.tables[table][0][field] = value
    assert release.pending_inventory(connection)["sha256"] != before["sha256"]


def test_missing_opt_column_fails_closed_before_release():
    connection = InventoryConnection()
    connection.tables["payment_sources"] = [{"id": "legacy", "state": "paid"}]
    with pytest.raises(ValueError, match="payment_sources"):
        release.pending_inventory(connection)
