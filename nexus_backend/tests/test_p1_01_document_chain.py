"""P1 单据链骨架：单据头/行、状态机、统一单号与不可变审计。"""

import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.accounting.database import Database
from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import (
    BookCreate,
    BookMemberGrant,
    CompanyCreate,
    FirmCreate,
    FirmMemberGrant,
)
from app.accounting.service import AccountingService
from app.documents.models import (
    DocumentApprove,
    DocumentCancel,
    DocumentCreate,
    DocumentLineInput,
    DocumentReject,
    DocumentSubmit,
    DocumentUpdate,
)
from app.documents.service import DocumentService
from app.main import create_app
from period_fixtures import restore_period_state


@pytest.fixture
def docs(tmp_path):
    db = Database(tmp_path / "documents.db")
    directory = DirectoryService(db)
    ledger = AccountingService(db)
    service = DocumentService(db)

    def user(name):
        identity = SimpleNamespace(user_id=name, display_name=name, email=f"{name}@example.test")
        directory.register_identity(identity)
        return identity

    owner = user("owner")
    firm = directory.create_firm(owner.user_id, FirmCreate(name="P1 单据虚构事务所"))
    manager = Actor(owner.user_id, firm["id"])
    company = directory.create_company(manager, CompanyCreate(name="P1 单据虚构企业"))
    book = ledger.create_book(
        manager,
        BookCreate(name="P1 单据账套", period="2026-10", company_id=company["id"]),
    )
    book_b = ledger.create_book(
        manager,
        BookCreate(name="P1 同企业第二账套", period="2026-10", company_id=company["id"]),
    )
    with db.transaction(write=True, system=True) as conn:
        conn.execute(
            "INSERT INTO periods(book_id,period,status) VALUES(?,?,'open')",
            (book["id"], "2026-11"),
        )

    def member(name, firm_role, book_role):
        identity = user(name)
        directory.grant_firm_member(
            manager,
            FirmMemberGrant(email=identity.email, role=firm_role),
        )
        directory.grant_book_member(
            manager,
            book["id"],
            identity.user_id,
            BookMemberGrant(role=book_role),
        )
        return Actor(identity.user_id, firm["id"])

    creator = member("creator", "operator", "editor")
    editor = member("editor2", "operator", "editor")
    reviewer = member("reviewer", "reviewer", "reviewer")
    dual = member("dual", "reviewer", "reviewer")

    other_company = directory.create_company(manager, CompanyCreate(name="P1 其他虚构企业"))
    other_book = ledger.create_book(
        manager,
        BookCreate(name="P1 其他账套", period="2026-10", company_id=other_company["id"]),
    )

    other_firm = directory.create_firm(user("boss").user_id, FirmCreate(name="P1 其他虚构事务所"))
    boss = Actor("boss", other_firm["id"])
    other_tenant_company = directory.create_company(boss, CompanyCreate(name="P1 异所虚构企业"))
    other_tenant_book = ledger.create_book(
        boss,
        BookCreate(
            name="P1 异所账套",
            period="2026-10",
            company_id=other_tenant_company["id"],
        ),
    )
    return SimpleNamespace(
        db=db,
        service=service,
        book=book,
        book_b=book_b,
        other_book=other_book,
        other_tenant_book=other_tenant_book,
        manager=manager,
        creator=creator,
        editor=editor,
        reviewer=reviewer,
        dual=dual,
        boss=boss,
    )


def _create(
    service,
    actor,
    book,
    *,
    date="2026-10-15",
    document_type="income_confirmation",
    summary="确认合成收入",
    counterparty="合成客户",
    lines=None,
):
    return service.create(
        actor,
        book["id"],
        DocumentCreate(
            document_type=document_type,
            document_date=date,
            summary=summary,
            counterparty=counterparty,
            lines=lines
            or [
                DocumentLineInput(summary="主营收入", account_code="6001", amount="100.50"),
                DocumentLineInput(summary="销项税额", account_code="2221", amount="13.07"),
            ],
        ),
    )


def _submit(service, actor, book, document):
    return service.submit(
        actor, book["id"], document["id"], DocumentSubmit(expected_version=document["version"])
    )


def test_create_assigns_unified_number_and_preserves_lines(docs):
    first = _create(docs.service, docs.creator, docs.book)
    assert first["document_no"] == "记-202610-0001"
    assert first["period"] == "2026-10"
    assert first["status"] == "draft" and first["version"] == 1
    assert first["document_type_label"] == "收入确认单"
    assert first["total_amount"] == "113.57"
    assert first["line_count"] == 2
    assert [line["line_no"] for line in first["lines"]] == [1, 2]
    assert [line["amount"] for line in first["lines"]] == ["100.50", "13.07"]
    assert first["events"][-1]["action"] == "created"
    assert first["events"][-1]["from_status"] is None
    assert first["events"][-1]["to_status"] == "draft"

    second = _create(docs.service, docs.creator, docs.book)
    assert second["document_no"] == "记-202610-0002"

    november = _create(docs.service, docs.creator, docs.book, date="2026-11-03")
    assert november["document_no"] == "记-202611-0001"
    assert november["period"] == "2026-11"

    same_company_other_book = _create(docs.service, docs.manager, docs.book_b)
    assert same_company_other_book["document_no"] == "记-202610-0003"

    detail = docs.service.detail(docs.creator, docs.book["id"], first["id"])
    assert detail["document_no"] == "记-202610-0001"
    assert detail["lines"][0]["summary"] == "主营收入"


def test_create_uses_same_period_sequence_across_books_but_per_company(docs):
    first = _create(docs.service, docs.creator, docs.book)
    assert first["document_no"] == "记-202610-0001"
    second = _create(docs.service, docs.manager, docs.book_b)
    assert second["document_no"] == "记-202610-0002"


def test_list_filters_pagination_and_scope(docs):
    draft = _create(docs.service, docs.creator, docs.book)
    approved = _create(docs.service, docs.creator, docs.book, summary="已批准收入")
    submitted = _submit(docs.service, docs.creator, docs.book, approved)
    approved = docs.service.approve(
        docs.reviewer,
        docs.book["id"],
        submitted["id"],
        DocumentApprove(expected_version=submitted["version"], note="核对无误"),
    )
    accrual = _create(
        docs.service,
        docs.creator,
        docs.book,
        document_type="accrual_amortization",
        summary="计提房租",
    )
    november = _create(docs.service, docs.creator, docs.book, date="2026-11-05")

    everything = docs.service.list(docs.creator, docs.book["id"])
    assert everything["total"] == 4
    assert everything["has_more"] is False

    only_approved = docs.service.list(docs.creator, docs.book["id"], status="approved")
    assert [item["id"] for item in only_approved["items"]] == [approved["id"]]

    only_accrual = docs.service.list(
        docs.creator, docs.book["id"], document_type="accrual_amortization"
    )
    assert [item["id"] for item in only_accrual["items"]] == [accrual["id"]]

    only_november = docs.service.list(docs.creator, docs.book["id"], period="2026-11")
    assert [item["id"] for item in only_november["items"]] == [november["id"]]

    first_page = docs.service.list(docs.creator, docs.book["id"], limit=2, offset=0)
    second_page = docs.service.list(docs.creator, docs.book["id"], limit=2, offset=2)
    assert first_page["total"] == 4 and len(first_page["items"]) == 2
    assert first_page["has_more"] is True
    assert second_page["has_more"] is False
    assert {item["id"] for item in first_page["items"] + second_page["items"]} == {
        draft["id"],
        approved["id"],
        accrual["id"],
        november["id"],
    }


def test_state_machine_approve_and_reject_paths(docs):
    approved = _create(docs.service, docs.creator, docs.book)
    submitted = _submit(docs.service, docs.creator, docs.book, approved)
    assert submitted["status"] == "submitted" and submitted["version"] == 2
    assert submitted["submitted_by"] == docs.creator.user_id
    result = docs.service.approve(
        docs.reviewer,
        docs.book["id"],
        approved["id"],
        DocumentApprove(expected_version=2, note="核对无误"),
    )
    assert result["status"] == "approved" and result["version"] == 3
    assert result["reviewed_by"] == docs.reviewer.user_id
    assert result["review_note"] == "核对无误"
    assert [event["action"] for event in result["events"]] == [
        "created",
        "submitted",
        "approved",
    ]
    assert [event["sequence"] for event in result["events"]] == [1, 2, 3]
    with pytest.raises(AccountingError) as blocked:
        docs.service.update(
            docs.creator,
            docs.book["id"],
            approved["id"],
            DocumentUpdate(expected_version=3, summary="试图修改已批准单据"),
        )
    assert blocked.value.status == 409
    assert "只有草稿单据可以修改" in blocked.value.detail

    rejected = _create(docs.service, docs.creator, docs.book, summary="待驳回收入")
    rejected = _submit(docs.service, docs.creator, docs.book, rejected)
    rejected = docs.service.reject(
        docs.reviewer,
        docs.book["id"],
        rejected["id"],
        DocumentReject(expected_version=rejected["version"], note="附件不完整"),
    )
    assert rejected["status"] == "rejected"
    assert rejected["review_note"] == "附件不完整"
    with pytest.raises(AccountingError) as rejected_edit:
        docs.service.update(
            docs.creator,
            docs.book["id"],
            rejected["id"],
            DocumentUpdate(expected_version=rejected["version"], summary="改摘要"),
        )
    assert rejected_edit.value.status == 409

    resubmitted = _submit(docs.service, docs.creator, docs.book, rejected)
    assert resubmitted["status"] == "submitted"
    assert resubmitted["reviewed_by"] is None
    assert resubmitted["review_note"] == ""
    final = docs.service.approve(
        docs.reviewer,
        docs.book["id"],
        rejected["id"],
        DocumentApprove(expected_version=resubmitted["version"]),
    )
    assert final["status"] == "approved"
    assert [event["action"] for event in final["events"]] == [
        "created",
        "submitted",
        "rejected",
        "submitted",
        "approved",
    ]


def test_self_review_and_submitter_separation(docs):
    own = _create(docs.service, docs.dual, docs.book, summary="自审拦截")
    own = _submit(docs.service, docs.dual, docs.book, own)
    with pytest.raises(AccountingError) as self_approve:
        docs.service.approve(
            docs.dual,
            docs.book["id"],
            own["id"],
            DocumentApprove(expected_version=own["version"]),
        )
    assert self_approve.value.status == 403
    assert "独立复核人" in self_approve.value.detail
    with pytest.raises(AccountingError) as self_reject:
        docs.service.reject(
            docs.dual,
            docs.book["id"],
            own["id"],
            DocumentReject(expected_version=own["version"], note="自我驳回"),
        )
    assert self_reject.value.status == 403
    cancelled = docs.service.cancel(
        docs.dual,
        docs.book["id"],
        own["id"],
        DocumentCancel(expected_version=own["version"], reason="本人撤回"),
    )
    assert cancelled["status"] == "cancelled"

    other = _create(docs.service, docs.creator, docs.book, summary="提交人自审拦截")
    other = docs.service.submit(
        docs.reviewer,
        docs.book["id"],
        other["id"],
        DocumentSubmit(expected_version=other["version"]),
    )
    with pytest.raises(AccountingError) as submitter_approve:
        docs.service.approve(
            docs.reviewer,
            docs.book["id"],
            other["id"],
            DocumentApprove(expected_version=other["version"]),
        )
    assert submitter_approve.value.status == 403
    approved = docs.service.approve(
        docs.manager,
        docs.book["id"],
        other["id"],
        DocumentApprove(expected_version=other["version"]),
    )
    assert approved["status"] == "approved"

    no_review = _create(docs.service, docs.creator, docs.book, summary="无复核权")
    no_review = _submit(docs.service, docs.creator, docs.book, no_review)
    with pytest.raises(AccountingError) as denied:
        docs.service.approve(
            docs.editor,
            docs.book["id"],
            no_review["id"],
            DocumentApprove(expected_version=no_review["version"]),
        )
    assert denied.value.status == 403

    with pytest.raises(AccountingError) as cancel_denied:
        docs.service.cancel(
            docs.editor,
            docs.book["id"],
            no_review["id"],
            DocumentCancel(expected_version=no_review["version"], reason="越权作废"),
        )
    assert cancel_denied.value.status == 403
    assert "制单人或具备复核权限" in cancel_denied.value.detail


def test_version_conflicts_and_draft_edits(docs):
    document = _create(docs.service, docs.creator, docs.book)
    with pytest.raises(AccountingError) as stale:
        docs.service.update(
            docs.creator,
            docs.book["id"],
            document["id"],
            DocumentUpdate(expected_version=99, summary="旧版本"),
        )
    assert stale.value.status == 409
    assert "刷新后重试" in stale.value.detail

    edited = docs.service.update(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentUpdate(
            expected_version=1,
            summary="更新后的摘要",
            lines=[
                DocumentLineInput(summary="收入", account_code="6001", amount="200.00"),
                DocumentLineInput(summary="税额", account_code="2221", amount="50.25"),
            ],
        ),
    )
    assert edited["version"] == 2 and edited["total_amount"] == "250.25"
    assert edited["summary"] == "更新后的摘要"
    assert len(edited["lines"]) == 2

    same_month = docs.service.update(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentUpdate(expected_version=2, document_date="2026-10-28"),
    )
    assert same_month["version"] == 3
    assert same_month["document_date"] == "2026-10-28"
    assert same_month["document_no"] == document["document_no"]

    with pytest.raises(AccountingError) as cross_period:
        docs.service.update(
            docs.creator,
            docs.book["id"],
            document["id"],
            DocumentUpdate(expected_version=3, document_date="2026-11-01"),
        )
    assert cross_period.value.status == 409
    assert "不能更改所属期间" in cross_period.value.detail

    _submit(docs.service, docs.creator, docs.book, same_month)
    with pytest.raises(AccountingError) as submitted_edit:
        docs.service.update(
            docs.creator,
            docs.book["id"],
            document["id"],
            DocumentUpdate(expected_version=4, summary="待复核时修改"),
        )
    assert submitted_edit.value.status == 409


def test_closed_or_missing_period_blocks_postings(docs):
    draft = _create(docs.service, docs.creator, docs.book)
    pending = _create(docs.service, docs.creator, docs.book, summary="待复核单据")
    pending = _submit(docs.service, docs.creator, docs.book, pending)
    restore_period_state(docs.db, docs.book["id"], "closed")
    with pytest.raises(AccountingError) as closed:
        _create(docs.service, docs.creator, docs.book, summary="关账后新增")
    assert closed.value.status == 409 and "已关闭" in closed.value.detail
    with pytest.raises(AccountingError) as closed_update:
        docs.service.update(
            docs.creator,
            docs.book["id"],
            draft["id"],
            DocumentUpdate(expected_version=draft["version"], summary="关账后修改"),
        )
    assert closed_update.value.status == 409 and "已关闭" in closed_update.value.detail
    with pytest.raises(AccountingError) as closed_submit:
        _submit(docs.service, docs.creator, docs.book, draft)
    assert closed_submit.value.status == 409 and "已关闭" in closed_submit.value.detail
    with pytest.raises(AccountingError) as closed_approve:
        docs.service.approve(
            docs.reviewer,
            docs.book["id"],
            pending["id"],
            DocumentApprove(expected_version=pending["version"]),
        )
    assert closed_approve.value.status == 409 and "已关闭" in closed_approve.value.detail
    with pytest.raises(AccountingError) as closed_reject:
        docs.service.reject(
            docs.reviewer,
            docs.book["id"],
            pending["id"],
            DocumentReject(expected_version=pending["version"], note="关账后驳回"),
        )
    assert closed_reject.value.status == 409 and "已关闭" in closed_reject.value.detail
    cancelled = docs.service.cancel(
        docs.creator,
        docs.book["id"],
        pending["id"],
        DocumentCancel(expected_version=pending["version"], reason="关账后作废"),
    )
    assert cancelled["status"] == "cancelled"


def test_missing_period_is_rejected_while_another_month_is_open(docs):
    november = _create(docs.service, docs.creator, docs.book, date="2026-11-05")
    assert november["period"] == "2026-11"
    with pytest.raises(AccountingError) as missing:
        _create(docs.service, docs.creator, docs.book, date="2026-12-05")
    assert missing.value.status == 409 and "不存在" in missing.value.detail


def test_cross_book_and_cross_firm_access_is_hidden(docs):
    document = _create(docs.service, docs.creator, docs.book)
    with pytest.raises(AccountingError) as other_book:
        docs.service.detail(docs.creator, docs.other_book["id"], document["id"])
    assert other_book.value.status == 404
    with pytest.raises(AccountingError) as other_book_list:
        docs.service.list(docs.creator, docs.other_book["id"])
    assert other_book_list.value.status == 404
    with pytest.raises(AccountingError) as other_firm_list:
        docs.service.list(docs.boss, docs.book["id"])
    assert other_firm_list.value.status == 404
    with pytest.raises(AccountingError) as other_firm_create:
        _create(docs.service, docs.boss, docs.book)
    assert other_firm_create.value.status == 404


def test_document_rows_and_events_are_database_guarded(docs):
    document = _create(docs.service, docs.creator, docs.book)
    submitted = _submit(docs.service, docs.creator, docs.book, document)
    approved = docs.service.approve(
        docs.reviewer,
        docs.book["id"],
        document["id"],
        DocumentApprove(expected_version=submitted["version"]),
    )

    def tamper(sql, params):
        with pytest.raises(sqlite3.IntegrityError):
            with docs.db.transaction(write=True, system=True) as conn:
                conn.execute(sql, params)

    tamper(
        "UPDATE accounting_documents SET status='draft', version=version+1 WHERE id=?",
        (approved["id"],),
    )
    tamper(
        "UPDATE accounting_documents SET document_no=?, version=version+1 WHERE id=?",
        ("记-202610-9999", approved["id"]),
    )
    tamper(
        "DELETE FROM accounting_documents WHERE id=?",
        (approved["id"],),
    )
    tamper(
        "UPDATE accounting_document_lines SET amount_cents=amount_cents+1 WHERE document_id=?",
        (approved["id"],),
    )
    tamper(
        "UPDATE accounting_document_events SET note='篡改' WHERE document_id=?",
        (approved["id"],),
    )
    tamper(
        "DELETE FROM accounting_document_events WHERE document_id=?",
        (approved["id"],),
    )
    stored = docs.service.detail(docs.creator, docs.book["id"], document["id"])
    assert stored["status"] == "approved"
    assert stored["document_no"] == document["document_no"]
    assert len(stored["events"]) == 3


def test_document_models_reject_invalid_input():
    base = {
        "document_type": "income_confirmation",
        "document_date": "2026-10-15",
        "summary": "确认收入",
        "lines": [{"summary": "收入", "amount": "1.00"}],
    }
    with pytest.raises(ValidationError):
        DocumentCreate(**{**base, "document_date": "2026-02-30"})
    with pytest.raises(ValidationError):
        DocumentCreate(**{**base, "document_date": "2026-1-05"})
    with pytest.raises(ValidationError):
        DocumentCreate(**{**base, "lines": []})
    with pytest.raises(ValidationError):
        DocumentCreate(**{**base, "lines": [{"summary": "收入", "amount": "0"}]})
    with pytest.raises(ValidationError):
        DocumentCreate(**{**base, "lines": [{"summary": "收入", "amount": "1.001"}]})
    with pytest.raises(ValidationError):
        DocumentCreate(
            **{
                **base,
                "lines": [{"summary": "收入", "amount": "1.00", "payload": {"x": "y" * 5000}}],
            }
        )
    with pytest.raises(ValidationError):
        DocumentCreate(**{**base, "unknown": 1})
    with pytest.raises(ValidationError):
        DocumentUpdate(expected_version=1)
    with pytest.raises(ValidationError):
        DocumentUpdate(expected_version=0, summary="x")
    with pytest.raises(ValidationError):
        DocumentUpdate(expected_version=1, summary=None)
    with pytest.raises(ValidationError):
        DocumentReject(expected_version=1, note="")
    with pytest.raises(ValidationError):
        DocumentCancel(expected_version=1, reason="x")


def _http_client(app):
    try:
        return TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 5678))
    except TypeError:

        @app.middleware("http")
        async def _loopback_client(request, call_next):
            request.scope["client"] = ("127.0.0.1", 5678)
            return await call_next(request)

        return TestClient(app, base_url="http://127.0.0.1")


def _http_auth(client, persona):
    response = client.get("/api/session", params={"persona": persona})
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["token"]}


def test_http_document_routes_and_self_review(tmp_path):
    app = create_app(
        tmp_path / "documents-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    payload = {
        "document_type": "receipt_settlement",
        "document_date": "2026-10-15",
        "summary": "HTTP 收款核销",
        "counterparty": "合成付款方",
        "lines": [
            {"summary": "银行存款", "account_code": "1002", "amount": "100.00"},
            {"summary": "应收账款", "account_code": "1122", "amount": "100.00"},
        ],
    }
    with _http_client(app) as client:
        accountant = _http_auth(client, "accountant")
        reviewer = _http_auth(client, "reviewer")
        books = client.get("/api/workbench", headers=accountant).json()["books"]
        assert books
        book_id = books[0]["id"]

        created = client.post(f"/api/books/{book_id}/documents", headers=accountant, json=payload)
        assert created.status_code == 201, created.text
        document = created.json()
        assert document["document_no"].startswith("记-202610-")
        assert document["status"] == "draft"
        assert document["total_amount"] == "200.00"

        listed = client.get(
            f"/api/books/{book_id}/documents",
            headers=accountant,
            params={"period": "2026-10", "document_type": "receipt_settlement"},
        )
        assert listed.status_code == 200
        assert document["id"] in [item["id"] for item in listed.json()["items"]]

        detail = client.get(f"/api/books/{book_id}/documents/{document['id']}", headers=accountant)
        assert detail.status_code == 200 and len(detail.json()["lines"]) == 2

        early_voucher = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/voucher",
            headers=accountant,
            json={"expected_version": document["version"]},
        )
        assert early_voucher.status_code == 409

        submitted = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/submit",
            headers=accountant,
            json={"expected_version": document["version"]},
        )
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["status"] == "submitted"

        self_created = client.post(
            f"/api/books/{book_id}/documents", headers=reviewer, json=payload
        )
        assert self_created.status_code == 201, self_created.text
        self_doc = self_created.json()
        self_submit = client.post(
            f"/api/books/{book_id}/documents/{self_doc['id']}/submit",
            headers=reviewer,
            json={"expected_version": self_doc["version"]},
        )
        assert self_submit.status_code == 200, self_submit.text
        blocked = client.post(
            f"/api/books/{book_id}/documents/{self_doc['id']}/approve",
            headers=reviewer,
            json={"expected_version": self_submit.json()["version"]},
        )
        assert blocked.status_code == 403

        approved = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/approve",
            headers=reviewer,
            json={"expected_version": submitted.json()["version"], "note": "核对无误"},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved"

        missing = client.get(f"/api/books/{book_id}/documents/not-found", headers=accountant)
        assert missing.status_code == 404
