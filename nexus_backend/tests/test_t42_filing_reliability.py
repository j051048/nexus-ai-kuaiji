"""Scope and retry checks for manual filing evidence."""

import pytest

from app.accounting.domain import AccountingError
from app.tax import filings
from test_next05_filing_evidence import body, business, tax, upload  # noqa: F401


def test_filing_list_cannot_mistake_a_different_month_for_empty(tax):
    other = "2026-11"
    with pytest.raises(AccountingError) as error:
        filings.list_for(tax.tax, tax.manager, tax.book["id"], other)
    assert error.value.status == 422
    assert filings.list_page(tax.tax, tax.manager, tax.book["id"]) == {
        "book_id": tax.book["id"],
        "period": "2026-10",
        "filings": [],
    }


def test_supplement_rechecks_scope_and_keeps_original_record(tax):
    original = filings.record(tax.tax, tax.manager, body(tax))
    created, _ = upload(tax)
    scope = {"book_id": tax.book["id"], "period": "2026-10"}

    def attach(actor, **override):
        return filings.attach(
            tax.uploads, tax.tax, actor, original["id"], created["id"], **{**scope, **override}
        )

    for wrong in [{"book_id": tax.other_book["id"]}, {"period": "2026-11"}]:
        with pytest.raises(AccountingError) as error:
            attach(tax.manager, **wrong)
        assert error.value.status == 409
    with pytest.raises(AccountingError) as denied:
        attach(tax.actors["finance"])
    assert denied.value.status in (403, 404)
    assert attach(tax.manager)["filing_id"] == original["id"]
    with pytest.raises(AccountingError) as duplicate:
        filings.record(tax.tax, tax.manager, body(tax))
    assert duplicate.value.status == 409
    rows = filings.list_for(tax.tax, tax.manager, **scope)
    assert len(rows) == 1
    assert rows[0]["id"] == original["id"] and rows[0]["attachment"]
