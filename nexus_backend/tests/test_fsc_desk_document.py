from app.documents.models import DocumentCreate
from app.documents.service import DocumentService
from test_business import business  # noqa: F401
from test_p1_02_document_vouchers import _balanced_lines


def verify_personal_docs(db, manager, book):
    svc = DocumentService(db)
    record = svc.create(
        manager,
        book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary="岗位单据核对",
            counterparty="虚构车队",
            lines=_balanced_lines(),
        ),
    )
    assert svc.todos(manager, perspective="tax")["total"] == 0
    assert svc.todos(manager, perspective="reviewer")["total"] == 0
    assert svc.todos(manager, perspective="accountant", q="车队")["items"][0]["id"] == record["id"]
    assert svc.todos(manager, perspective="accountant", q="未命中")["total"] == 0


def test_desk_document_filter(business):
    verify_personal_docs(business.db, business.manager, business.book)
