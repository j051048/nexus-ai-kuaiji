import pytest
from test_t59_followups import _base_docs, docs, _company_id, AutomationService, staged_invoice


def payment(docs, number="25442000000000000101"):
    from app.documents.payment_ledger import (
        PaymentLedgerService,
        PaymentLedgerImport,
        PaymentLedgerRow,
    )

    service = PaymentLedgerService(docs.db, docs.service, None, None)
    data = PaymentLedgerImport(
        source_type="oa_paid_list",
        rows=[
            PaymentLedgerRow(
                source_ref="oa-060",
                supplier_name="合成供应商",
                amount="1130.00",
                payment_date="2026-10-05",
                invoice_status="received",
                invoice_no=number,
                invoice_amount="1130.00",
                account_code="6602",
                counter_account_code="1002",
            )
        ],
    )
    return service.import_rows(docs.manager, docs.book["id"], data)


def test_invoice_review_rechecks_oa_after_suggestion(docs, tmp_path):
    from test_t59_followups import run_queued
    from app.automation.models import SuggestionConfirm
    from app.accounting.domain import AccountingError

    actor = docs.manager
    book = docs.book["id"]
    svc, upload_id = staged_invoice(docs.db, actor, _company_id(docs), tmp_path)
    svc.create(actor, book, upload_id)
    (job,) = AutomationService(docs.db).followups(actor, book)["items"]
    assert run_queued(docs.db, job["id"])
    service = AutomationService(docs.db)
    (item,) = service.list_suggestions(actor, book)["items"]
    assert item["status"] == "suggested"
    payment(docs)
    with pytest.raises(AccountingError, match="付款台账"):
        service.confirm(actor, item["id"], SuggestionConfirm(expected_version=1))
    with docs.db.transaction(actor=actor) as conn:
        assert (
            conn.execute("SELECT count(*) FROM drafts WHERE book_id=?", (book,)).fetchone()[0] == 0
        )


def test_prior_oa_goes_to_exception(docs, tmp_path):
    from test_t59_followups import run_queued

    actor = docs.manager
    book = docs.book["id"]
    svc, upload_id = staged_invoice(docs.db, actor, _company_id(docs), tmp_path)
    payment(docs)
    svc.create(actor, book, upload_id)
    (job,) = AutomationService(docs.db).followups(actor, book)["items"]
    assert run_queued(docs.db, job["id"])
    service = AutomationService(docs.db)
    (item,) = service.list_suggestions(actor, book)["items"]
    assert item["status"] == "manual_review" and item["exception_item_id"]
    assert item["evidence"]["reasons"][0]["code"] == "payment_overlap"


def test_oa_after_accrual_cannot_create_duplicate_document(docs, tmp_path):
    from test_t59_followups import run_queued
    from app.automation.models import SuggestionConfirm
    from app.accounting.domain import AccountingError
    from app.documents.payment_ledger import PaymentLedgerService, PaymentLedgerDocumentRequest

    actor, book = docs.manager, docs.book["id"]
    svc, upload_id = staged_invoice(docs.db, actor, _company_id(docs), tmp_path)
    svc.create(actor, book, upload_id)
    (job,) = AutomationService(docs.db).followups(actor, book)["items"]
    assert run_queued(docs.db, job["id"])
    service = AutomationService(docs.db)
    (item,) = service.list_suggestions(actor, book)["items"]
    service.confirm(actor, item["id"], SuggestionConfirm(expected_version=1))
    payment(docs)
    with docs.db.transaction(actor=actor) as conn:
        row = conn.execute(
            "SELECT id,version FROM payment_ledger_entries WHERE book_id=?", (book,)
        ).fetchone()
    ledger = PaymentLedgerService(docs.db, docs.service, None, None)
    with pytest.raises(AccountingError, match="发票已挂账"):
        ledger.create_document(
            actor, book, row["id"], PaymentLedgerDocumentRequest(expected_version=row["version"])
        )
