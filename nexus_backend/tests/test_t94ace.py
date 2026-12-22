"""Pilot receipts. No real files, bank calls or booking on upload."""

import base64
import hashlib

import pytest

from app.accounting.domain import AccountingError
from app.writeoff.intake import Intake, Upload
from app.writeoff.models import WriteoffPartInput, WriteoffSuggestionQuery
from test_flow3 import data
from test_opt07_writeoff import case, _create_order, _spec, _import_receipt, _remaining  # noqa: F401
from test_t60_bank_recheck import _receipt, _statement


def check_bytes(c, encoding):
    name = c.writeoff._read_book(c.manager, c.book["id"])["company_name"]
    values = data(c, name)
    raw = values["content"].encode(encoding)
    values["content"] = "data:text/csv;base64," + base64.b64encode(raw).decode()
    upload = Upload(**values)
    flow = Intake(c.writeoff)
    preview = flow.preview(c.maker, upload)
    assert preview["sha256"] == hashlib.sha256(raw).hexdigest()
    assert preview["income"] == 72000
    task = flow.submit(c.maker, upload, preview["fingerprint"])
    loaded, _ = flow.load(c.reviewer, upload.book_id, task["id"])
    assert loaded.content == upload.content
    result = flow.register(c.reviewer, upload.book_id, task["id"], preview["fingerprint"])
    assert result["file"]["sha256"] == preview["sha256"]
    assert flow.preview(c.maker, Upload(**data(c, name)))["rows"][0]["status"] == "duplicate"


@pytest.mark.parametrize("encoding", ["gb18030", "utf-8-sig"])
def test_bank_preserves_exact_bytes(case, encoding):
    check_bytes(case, encoding)


def check_proxy(c):
    item = c.item("合成客户甲", "receivable", "100.00", 5, "1122")
    receipt = _import_receipt(
        c,
        "chengdu_bank",
        [
            "RC-94,2026-10-17,收款,合成客户甲,622200001111,合成回单公司,622200009999,50.00,代付规费,收款,HT-2026-01"
        ],
        key="t94-receipt-proxy-01",
    )["created"]["receipts"][0]
    with pytest.raises(AccountingError, match="代付"):
        _create_order(
            c,
            receipt_id=receipt,
            source_type="receipt",
            total="50.00",
            allocations=[WriteoffPartInput(item_id=item["id"], amount="50.00")],
            voucher_spec=_spec(c, "1002", "1122", "50.00", "核对代付"),
        )
    assert _remaining(c, item) == 10000
    proposal = c.writeoff.suggestions(c.maker, WriteoffSuggestionQuery(book_id=c.book["id"]))[
        "proposals"
    ][0]
    assert not proposal["candidate_allocations"] and "代付" in proposal["voucher_draft_hint"]


def test_same_name_does_not_clear_proxy_hint(case):
    check_proxy(case)


def check_contract(c):
    item = c.item("合成客户甲", "receivable", "100.00", 5, "1122")
    _receipt(c, "T94R")
    _statement(c, "T94S")

    def query(**kwargs):
        return c.writeoff.suggestions(
            c.maker, WriteoffSuggestionQuery(book_id=c.book["id"], **kwargs)
        )["proposals"]

    assert not query(contract_no="OTHER")
    row = query()[0]
    assert row["candidate_allocations"][0]["remaining_after_cents"] == 5000
    assert "50.00" in row["voucher_draft_hint"]
    assert _remaining(c, item) == 10000


def test_contract_search_and_partial_settlement(case):
    check_contract(case)
