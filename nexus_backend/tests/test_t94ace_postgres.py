"""Imported source, automatic draft and proxy checks under the app role."""

import pytest
from app.accounting.database import Database
from app.accounting.domain import AccountingError
from app.writeoff.models import WriteoffPartInput
from test_t44_sources_postgres import bank_case  # noqa: F401
from test_postgres_integration import case, postgres, pytestmark  # noqa: F401
from test_opt02_ctrl01_writeoff_postgres import _create_item
from test_opt07_writeoff import _import_receipt, _create_order, _spec
from test_t94ace import check_bytes
from test_t94e_income import check_auto
from test_queue_worker_postgres import WORKER_URL
from test_c7c8_automation import AUTOMATION_ACCOUNTS
from test_t67_receivable_posting_postgres import operator  # noqa: F401


def test_bank_intake_and_proxy(bank_case):
    c = bank_case
    check_bytes(c, "gb18030")
    item = _create_item(c)
    receipt = _import_receipt(
        c,
        "chengdu_bank",
        [
            f"RC-94,2026-10-17,收款,{c.entity['name']},622200001111,合成回单公司,622200009999,50.00,代付规费,收款,HT-2026-01"
        ],
        key="pg94-receipt-proxy-01",
    )["created"]["receipts"][0]
    with pytest.raises(AccountingError, match="代付"):
        _create_order(
            c,
            receipt_id=receipt,
            counterparty_name=c.entity["name"],
            source_type="receipt",
            total="50.00",
            allocations=[WriteoffPartInput(item_id=item["id"], amount="50.00")],
            voucher_spec=_spec(c, "1002", "1122", "50.00", "核对代付"),
        )


def test_automatic_income_stays_in_one_book(operator):
    c = operator
    with c.db.transaction(
        write=True, actor=c.manager, company_id=c.book["company_id"], write_scope="company"
    ) as conn:
        for code, name in AUTOMATION_ACCOUNTS:
            conn.execute(
                "INSERT INTO accounts(book_id,code,name,active) VALUES(?,?,?,1) ON CONFLICT DO NOTHING",
                (c.book["id"], code, name),
            )
    assert WORKER_URL
    worker = Database(WORKER_URL)
    try:
        check_auto(c, worker=worker)
    finally:
        worker.close()
