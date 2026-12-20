"""Cross-company search uses an exact, non-unique-across-companies document number."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.accounting.models import BookCreate
from app.accounting.service import AccountingService
from app.documents.models import DocumentCreate, DocumentSubmit
from app.documents.router import build_document_todos_router
from app.documents.service import DocumentService
from test_p1_02_document_vouchers import docs, _balanced_lines  # noqa: F401


def pair(db, owner, first_book):
    second = AccountingService(db).create_book(
        owner, BookCreate(name="另一家单号相同企业", period="2026-10")
    )
    service = DocumentService(db)
    payload = DocumentCreate(
        document_type="income_confirmation",
        document_date="2026-10-20",
        summary="不要在搜索结果泄露摘要",
        counterparty="不要在搜索结果泄露往来",
        lines=_balanced_lines(),
    )
    first = service.create(owner, first_book, payload)
    other = service.create(owner, second["id"], payload)
    assert first["document_no"] == other["document_no"] == "记-202610-0001"
    submitted = service.submit(
        owner, first_book, first["id"], DocumentSubmit(expected_version=first["version"])
    )
    return submitted, other


def check_lookup(db, owner, first_book, member):
    first, other = pair(db, owner, first_book)
    service = DocumentService(db)
    number = first["document_no"]
    result = service.lookup_number(owner, number)
    assert {r["document_id"] for r in result["items"]} == {first["id"], other["id"]}
    assert result["has_more"] is False
    restricted = service.lookup_number(member, number)
    assert len(restricted["items"]) == 1
    row = restricted["items"][0]
    assert row["book_id"] == first_book and row["document_id"] == first["id"]
    assert row["document_no"] == number and row["version"] == first["version"]
    assert row["status_label"] == "待复核" and row["type_label"] == "收入确认单"
    assert set(row) == {
        "company_id",
        "company_name",
        "book_id",
        "book_name",
        "period",
        "document_id",
        "document_no",
        "status_label",
        "type_label",
        "version",
    }
    assert service.lookup_number(owner, number, offset=2) == {"items": [], "has_more": False}
    assert service.lookup_number(owner, "记-202611-0001") == {"items": [], "has_more": False}


def test_same_number_current_role_and_revocation(docs):
    check_lookup(docs.db, docs.manager, docs.book["id"], docs.editor)
    with docs.db.transaction(actor=docs.manager, write=True) as conn:
        conn.execute(
            "DELETE FROM book_access WHERE user_id=? AND book_id=?",
            (docs.editor.user_id, docs.book["id"]),
        )
    assert docs.service.lookup_number(docs.editor, "记-202610-0001") == {
        "items": [],
        "has_more": False,
    }


def test_lookup_http_only_exact_number_no_tenant_override(docs):
    first, _ = pair(docs.db, docs.manager, docs.book["id"])
    app = FastAPI()
    app.state.documents = docs.service
    app.include_router(build_document_todos_router(lambda: docs.editor))
    with TestClient(app) as client:
        body = {"number": first["document_no"]}
        response = client.post("/api/documents/lookup", json=body)
        assert response.status_code == 200
        assert "no-store" in response.headers["cache-control"]
        assert response.json()["items"][0]["document_id"] == first["id"]
        for invalid in (
            {"company_id": "other"},
            {"offset": -1},
            {"number": "记-202610-%"},
            {"number": "记-202613-0001"},
            {"number": "0001"},
            {"number": "记-202610-0001x"},
        ):
            assert client.post("/api/documents/lookup", json=body | invalid).status_code == 422
