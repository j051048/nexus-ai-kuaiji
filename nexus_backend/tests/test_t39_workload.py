"""Management workload is book-period scoped and contains aggregate evidence only."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.accounting.domain import AccountingError
from app.accounting.models import BookCreate
from app.accounting.service import AccountingService
from app.documents.models import DocumentReject, DocumentSubmit, DocumentUpdate
from test_b1_b2_b3_ledgers import env, PaymentLedgerDocumentRequest, PaymentLedgerImport, _row
from app.operations.efficiency import EfficiencyService
from app.operations.efficiency_router import build_efficiency_router
from test_b8_b9_exception_pool_metrics import _approved_document, _create_submitted
from test_p1_01_document_chain import docs
from test_stage10_efficiency import command, start


def test_five_companies_multiple_books_and_missing_samples(docs):
    accounting = AccountingService(docs.db)
    for i in range(3):
        accounting.create_book(docs.manager, BookCreate(name=f"合成单位{i}", period="2026-10"))
    accounting.create_book(
        docs.manager, BookCreate(name="演练", period="2026-10", purpose="rehearsal")
    )
    metric = EfficiencyService(docs.db)
    page = metric.workload(docs.manager, "2026-10")
    assert page["pagination"]["total"] == 5
    assert sum(len(row["books"]) for row in page["items"]) == 6
    assert all(row["credited_seconds"] is None for row in page["items"])
    for row in page["items"]:
        assert set(row["roles"]) == {"accounting", "cashier", "tax", "supervisor", "archive"}
        assert row["automation"]["submitted"] == 0
        assert row["automation"]["first_pass_rate"] is None
        assert row["automation"]["manual_change_rate"] is None
        assert row["automation"]["automated_handling_rate"] is None
    assert metric.workload(docs.manager, "2026-11")["items"] == []
    with pytest.raises(AccountingError) as denied:
        metric.workload(docs.reviewer, "2026-10")
    assert denied.value.status == 403
    with pytest.raises(AccountingError) as hidden:
        metric.workload(docs.manager, "2026-10", company_id=docs.other_tenant_book["company_id"])
    assert hidden.value.status == 404


def test_observed_timing_and_real_document_denominators(docs):
    now = [datetime(2026, 12, 1, tzinfo=timezone.utc)]
    metric = EfficiencyService(docs.db, clock=lambda: now[0])
    for book, seconds in ((docs.book, 20), (docs.book_b, 15), (docs.other_book, 44)):
        session = metric.start(docs.manager, start(book["id"]))
        now[0] += timedelta(seconds=seconds)
        metric.command(docs.manager, session["id"], command(session, "complete"))
    _approved_document(docs)
    doc = _create_submitted(docs, "曾驳回")
    docs.service.reject(
        docs.reviewer,
        docs.book["id"],
        doc["id"],
        DocumentReject(expected_version=doc["version"], note="核对错单"),
    )
    _create_submitted(docs, "待处理")
    result = metric.workload(docs.manager, "2026-10", company_id=docs.book["company_id"])
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["credited_seconds"] == 35 and item["session_count"] == 2
    assert item["roles"]["supervisor"] == {"volume": 3, "pending": 1}
    assert item["automation"]["submitted"] == 3
    assert item["automation"]["first_pass"] == 1
    assert item["automation"]["first_pass_rate"] == 0.3333
    assert item["automation"]["automated_handling"] == 0
    assert item["automation"]["manual_change"] == 0
    assert item["automation"]["rejection"] == 1
    assert item["pending"] == 1
    assert {b["book_id"]: b["automation"]["submitted"] for b in item["books"]} == {
        docs.book["id"]: 3,
        docs.book_b["id"]: 0,
    }
    assert "待处理" not in str(result) and doc["id"] not in str(result)


def test_automated_and_corrected_submissions_count_once(env):
    book = env.book["id"]
    entries = env.payment_ledger.import_rows(
        env.creator,
        book,
        PaymentLedgerImport(
            source_type="oa_paid_list",
            rows=[
                _row(),
                _row(source_ref="PAY-SECOND", supplier_name="合成乙方", invoice_no="INV-2"),
            ],
        ),
    )
    for index, entry in enumerate(entries["items"]):
        doc = env.payment_ledger.create_document(
            env.creator, book, entry["id"], PaymentLedgerDocumentRequest(expected_version=1)
        )["document"]
        if index:
            for summary in ("第一次修改", "第二次修改"):
                doc = env.documents.update(
                    env.creator,
                    book,
                    doc["id"],
                    DocumentUpdate(expected_version=doc["version"], summary=summary),
                )
        env.documents.submit(
            env.creator, book, doc["id"], DocumentSubmit(expected_version=doc["version"])
        )
    result = EfficiencyService(env.db).workload(
        env.manager, "2026-10", company_id=env.book["company_id"]
    )["items"][0]
    assert result["roles"]["cashier"] == {"volume": 2, "pending": 0}
    assert result["automation"]["submitted"] == 2
    assert result["automation"]["automated_handling_rate"] == 0.5
    assert result["automation"]["manual_change_rate"] == 0.5


def test_workload_api_validates_month_and_paginates_by_company(docs):
    app = FastAPI()
    app.state.efficiency = EfficiencyService(docs.db)
    app.include_router(build_efficiency_router(lambda: docs.manager))
    with TestClient(app) as client:
        assert client.get("/api/efficiency/workload?period=2026-13").status_code == 422
        path = "/api/efficiency/workload?period=2026-10&limit=1"
        first = client.get(path).json()
        last = client.get(path + "&offset=1").json()
        assert first["pagination"]["has_more"] and not last["pagination"]["has_more"]
        assert first["items"][0]["company_id"] != last["items"][0]["company_id"]
