"""T59/60: commit-to-review without a second run button. No remote dependencies."""

import hashlib
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.automation.models import SettingsUpdate
from app.automation.service import AutomationService
from app.business.storage import AttachmentStore
from app.invoices.service import InvoiceImportService
from app.uploads import UploadCreate, UploadIntentService
from test_c7c8_automation import (
    INVOICE_HEADER,
    _base_docs,
    docs,
    _company_id,
    _income_request,
)


def staged_invoice(db, actor, company, tmp_path, manager=None):
    tax_id = "91" + hashlib.sha256(company.encode()).hexdigest()[:16].upper()
    with db.transaction(write=True, actor=manager or actor) as conn:
        conn.execute(
            "UPDATE companies SET tax_id=?,version=version+1 WHERE id=?", (tax_id, company)
        )
    store = AttachmentStore(tmp_path / "local-originals")
    uploads = UploadIntentService(db, store)
    svc = InvoiceImportService(db, store, uploads)
    data = (
        INVOICE_HEADER
        + "\n数电票（增值税专用发票）,,25442000000000000101,2026-10-05,合成销方企业,"
        + tax_id
        + ",合成购方企业,91320100BUYER001,1000.00,130.00,1130.00,正常\n"
    ).encode("utf-8-sig")
    created = uploads.create(
        actor,
        UploadCreate(
            purpose="invoice_import",
            filename="合成发票清单.csv",
            media_type="text/csv",
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
        ),
    )
    uploads.store_content(actor, created["id"], data)
    return svc, created["id"]


def check_intake(db, actor, company, book, tmp_path):
    svc, upload_id = staged_invoice(db, actor, company, tmp_path)
    svc.preview(actor, book, upload_id)
    automation = AutomationService(db)
    assert automation.followups(actor, book)["items"] == []
    batch = svc.create(actor, book, upload_id)
    assert svc.create(actor, book, upload_id)["id"] == batch["id"]
    (pending,) = automation.followups(actor, book)["items"]
    assert pending["source_id"] == batch["id"] and pending["state"] == "queued"
    from app.automation.followups import process_one

    worker_db = db
    if db.is_postgres:
        from app.accounting.database import Database
        from test_queue_worker_postgres import WORKER_URL

        worker_db = Database(WORKER_URL)
    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(lambda _: process_one(worker_db, job_id=pending["id"]), range(2)))
    (completed,) = automation.followups(actor, book)["items"]
    assert completed["state"] == "done", completed
    assert completed["summary"]["total"] == 1
    assert not process_one(worker_db, job_id=pending["id"])
    if worker_db is not db:
        worker_db.close()
    with db.transaction(actor=actor) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM automation_suggestions WHERE book_id=?", (book,)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute("SELECT count(*) FROM drafts WHERE book_id=?", (book,)).fetchone()[0] == 0
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM automation_runs WHERE book_id=?", (book,)
            ).fetchone()[0]
            == 1
        )


def test_import_auto_run_once(docs, tmp_path):
    check_intake(docs.db, docs.manager, _company_id(docs), docs.book["id"], tmp_path)


def test_enqueue_failure_rolls_back_import_and_consumption(docs, tmp_path, monkeypatch):
    svc, upload_id = staged_invoice(docs.db, docs.manager, _company_id(docs), tmp_path)

    def interrupt(*a, **kw):
        raise RuntimeError("transaction interrupted")

    with monkeypatch.context() as patch:
        patch.setattr("app.automation.followups.enqueue", interrupt)
        with pytest.raises(RuntimeError, match="transaction interrupted"):
            svc.create(docs.manager, docs.book["id"], upload_id)
    with docs.db.transaction(actor=docs.manager) as conn:
        assert not conn.execute("SELECT id FROM invoice_import_batches").fetchall()
    assert svc.create(docs.manager, docs.book["id"], upload_id)["row_count"] == 1


def run_queued(db, job_id):
    from app.automation.followups import process_one

    if not db.is_postgres:
        return process_one(db, job_id=job_id)
    from app.accounting.database import Database
    from test_queue_worker_postgres import WORKER_URL

    worker = Database(WORKER_URL)
    try:
        return process_one(worker, job_id=job_id)
    finally:
        worker.close()


def check_recovery(db, actor, book, monkeypatch, disable, author, reviewer):
    from test_t62_draft_control import prime,trial_id
    automation = AutomationService(db)
    sample=prime(automation,author,reviewer,_income_request(book))
    automation.update_settings(
        actor,
        SettingsUpdate(
            book_id=book,
            l3_enabled=True,
            l3_whitelist=["income_confirmation"],
            reason="验证草稿接续",
            trial_ids=trial_id(automation,actor,book),
            expected_version=0,
        ),
    )

    def crash(*args, **kwargs):
        raise SystemExit("interrupted")

    request = _income_request(book, idempotency_key="t59-interrupted")
    with monkeypatch.context() as patch:
        patch.setattr(automation, "_confirm", crash)
        with pytest.raises(SystemExit):
            automation.run_document_classification(actor, request)
    if disable:
        automation.update_settings(
            actor,
            SettingsUpdate(
                book_id=book,
                l3_enabled=False,
                l3_whitelist=[],
                reason="暂停自动草稿",
                expected_version=1,
            ),
        )
    assert automation.run_document_classification(actor, request)["idempotent_replay"]
    (job,) = automation.followups(actor, book)["items"]
    assert run_queued(db, job["id"])
    assert not run_queued(db, job["id"])
    (pending,) = automation.followups(actor, book)["items"]
    assert pending["state"] == ("attention" if disable else "done")
    with db.transaction(actor=actor) as conn:
        rows = conn.execute(
            "SELECT status FROM accounting_documents WHERE book_id=? AND id<>?", (book,sample["id"])
        ).fetchall()
        assert [r["status"] for r in rows] == ([] if disable else ["draft"])
        assert conn.execute(
            "SELECT count(*) FROM automation_confirm_attempts WHERE book_id=?", (book,)
        ).fetchone()[0] == (1 if disable else 2)  # includes the manual comparison


@pytest.mark.parametrize("disable", [False, True])
def test_recover_saved_l3_after_interrupt(docs, monkeypatch, disable):
    check_recovery(docs.db, docs.manager, docs.book["id"], monkeypatch, disable, docs.creator, docs.reviewer)


def test_failed_check_rolls_back_and_leaves_queue(docs, tmp_path, monkeypatch):
    from app.automation.followups import process_one

    actor, book = docs.manager, docs.book["id"]
    svc, upload = staged_invoice(docs.db, actor, _company_id(docs), tmp_path)
    svc.create(actor, book, upload)
    service = AutomationService(docs.db)

    def fail(*_args):
        raise ValueError("unexpected local result")

    with monkeypatch.context() as patch:
        patch.setattr("app.automation.followups._finish", fail)
        assert process_one(docs.db)
    (item,) = service.followups(actor, book)["items"]
    assert item["state"] == "attention"
    assert not service.list_suggestions(actor, book)["items"]
    assert not process_one(docs.db)


def test_retired_template_is_not_reused_on_resume(docs, monkeypatch):
    from app.automation.models import DocumentClassificationRequest
    from app.documents.accrual_ledger import AccrualLedgerService, MappingTemplateCreate

    book_id = docs.book["id"]
    service = AutomationService(docs.db)
    ledger = AccrualLedgerService(docs.db, docs.service)
    created = ledger.create_mapping_template(
        docs.manager,
        book_id,
        MappingTemplateCreate(
            code="TMP-LEASE-01",
            name="租赁摊销模板",
            source_kind="lease",
            debit_account_code="6602",
            credit_account_code="2202",
        ),
    )
    template_id = created["template"]["id"]

    request = DocumentClassificationRequest(
        book_id=book_id,
        source_text="计提租赁摊销：出租方 合成出租方 2026-10-15 当月租金摊销",
        document_type="accrual_amortization",
        document_date="2026-10-15",
        counterparty="合成出租方",
        summary="租赁摊销",
        amount="100.00",
        template_id=template_id,
        source_ref="摊销-002",
    )

    from test_t62_draft_control import prime,trial_id
    sample=prime(service,docs.creator,docs.reviewer,request)
    service.update_settings(
        docs.manager,
        SettingsUpdate(
            book_id=book_id,
            l3_enabled=True,
            l3_whitelist=["accrual_amortization"],
            reason="测试停用模板",
            trial_ids=trial_id(service,docs.manager,book_id,"accrual_amortization"),
            expected_version=0,
        ),
    )

    def stop(*args, **kwargs):
        raise SystemExit()

    with monkeypatch.context() as patch:
        patch.setattr(service, "_confirm", stop)
        with pytest.raises(SystemExit):
            service.run_document_classification(docs.manager, request)
    ledger.retire_mapping_template(docs.manager, book_id, template_id)
    (job,) = service.followups(docs.manager, book_id)["items"]
    assert run_queued(docs.db, job["id"])
    with docs.db.transaction(actor=docs.manager) as conn:
        assert not conn.execute(
            "SELECT id FROM accounting_documents WHERE book_id=? AND id<>?", (book_id,sample["id"])
        ).fetchall()
    assert service.followups(docs.manager, book_id)["items"][0]["state"] == "attention"
