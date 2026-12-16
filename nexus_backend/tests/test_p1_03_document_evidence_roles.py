"""P1 单据附件证据与生成凭证岗位授权。"""

import sqlite3
from types import SimpleNamespace

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import AccountingError, Actor
from app.accounting.models import BookMemberGrant, FirmMemberGrant
from app.accounting.service import AccountingService
from app.business.storage import AttachmentStore, validate_attachment
from app.documents.attachments import DocumentAttachmentService
from app.documents.models import (
    DocumentCreate,
    DocumentSubmit,
    DocumentVoucherRequest,
    DocumentVoucherReview,
)
from app.documents.roles import DocumentVoucherRoleService
from app.main import create_app
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import _approved_document, _balanced_lines, docs


def _permissions(docs, actor):
    with docs.db.transaction(actor=actor) as conn:
        return docs.service.access.book(conn, actor, docs.book["id"])["permissions"]


def test_voucher_roles_gate_prepare_and_review_with_replayable_grants(docs):
    role_service = DocumentVoucherRoleService(docs.db)
    document = _approved_document(docs)
    with pytest.raises(AccountingError) as denied:
        docs.service.generate_voucher(
            docs.editor,
            docs.book["id"],
            document["id"],
            DocumentVoucherRequest(expected_version=document["version"]),
        )
    assert denied.value.status == 403
    permissions = _permissions(docs, docs.editor)
    assert permissions["voucher_prepare"] is False

    granted = role_service.grant(
        docs.manager,
        docs.book["id"],
        docs.editor.user_id,
        role="voucher_maker",
        reason="授予制单岗位",
    )
    assert granted["state"] == "active" and granted["replayed"] is False
    assert _permissions(docs, docs.editor)["voucher_prepare"] is True
    assert _permissions(docs, docs.editor)["voucher_review"] is False
    requested = docs.service.generate_voucher(
        docs.editor,
        docs.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    assert requested["vouchers"]["generation"]["status"] == "pending"

    revoked = role_service.revoke(
        docs.manager,
        docs.book["id"],
        granted["id"],
        reason="收回制单岗位",
    )
    assert revoked["state"] == "revoked"
    assert _permissions(docs, docs.editor)["voucher_prepare"] is False
    other = _approved_document(docs, summary="第二笔收入确认")
    with pytest.raises(AccountingError) as revoked_denied:
        docs.service.generate_voucher(
            docs.editor,
            docs.book["id"],
            other["id"],
            DocumentVoucherRequest(expected_version=other["version"]),
        )
    assert revoked_denied.value.status == 403

    regranted = role_service.grant(
        docs.manager,
        docs.book["id"],
        docs.editor.user_id,
        role="voucher_maker",
        reason="恢复制单岗位",
    )
    assert regranted["id"] == granted["id"]
    assert regranted["state"] == "active" and regranted["replayed"] is False
    listed = role_service.list(docs.manager, docs.book["id"])
    assert listed["can_grant"] is True
    assert {"voucher_maker", "voucher_reviewer"} <= {
        item["value"] for item in listed["roles_supported"]
    }


def test_document_evidence_upload_download_duplicate_and_immutability(
    docs, tmp_path
):
    store = AttachmentStore(root=tmp_path / "document-blobs")
    attachments = DocumentAttachmentService(docs.service, store)
    created = docs.service.create(
        docs.creator,
        docs.book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary="带合同证据的收入确认",
            counterparty="合成客户",
            lines=_balanced_lines(),
        ),
    )
    data = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    name, detected = validate_attachment("合同.pdf", "application/pdf", data)
    attachments.require_upload(
        docs.creator, docs.book["id"], created["id"], created["version"]
    )
    stored = store.put_original(name, detected, data)
    result = attachments.add(
        docs.creator,
        docs.book["id"],
        created["id"],
        created["version"],
        stored,
    )
    assert result["duplicate"] is False and result["version"] == 2
    detail = docs.service.detail(
        docs.creator, docs.book["id"], created["id"]
    )
    assert detail["version"] == 2 and len(detail["attachments"]) == 1
    assert detail["attachments"][0]["filename"] == "合同.pdf"
    assert detail["events"][-1]["action"] == "updated"
    assert "上传证据附件" in detail["events"][-1]["note"]

    metadata, content = attachments.content(
        docs.creator,
        docs.book["id"],
        created["id"],
        result["attachment"]["id"],
    )
    assert content == data and metadata["filename"] == "合同.pdf"

    duplicate_stored = store.put_original(name, detected, data)
    duplicate = attachments.add(
        docs.creator,
        docs.book["id"],
        created["id"],
        detail["version"],
        duplicate_stored,
    )
    assert duplicate["duplicate"] is True and duplicate["version"] == 2
    store.discard(duplicate_stored)
    assert len(
        docs.service.detail(docs.creator, docs.book["id"], created["id"])[
            "attachments"
        ]
    ) == 1

    with pytest.raises(sqlite3.IntegrityError):
        with docs.db.transaction(
            write=True,
            actor=docs.creator,
            company_id=docs.book["company_id"],
            write_scope="company",
        ) as conn:
            conn.execute(
                "DELETE FROM accounting_document_attachments WHERE id=?",
                (result["attachment"]["id"],),
            )

    submitted = docs.service.submit(
        docs.creator,
        docs.book["id"],
        created["id"],
        DocumentSubmit(expected_version=detail["version"]),
    )
    uncommitted = store.put_original(name, detected, data)
    with pytest.raises(AccountingError) as draft_only:
        attachments.require_upload(
            docs.creator,
            docs.book["id"],
            created["id"],
            submitted["version"],
        )
    assert draft_only.value.status == 409 and "草稿" in draft_only.value.detail
    store.discard(uncommitted)


def test_voucher_review_requires_explicit_review_role(docs):
    directory = DirectoryService(docs.db)
    identity = SimpleNamespace(
        user_id="reviewer2",
        display_name="reviewer2",
        email="reviewer2@example.test",
    )
    directory.register_identity(identity)
    directory.grant_firm_member(
        docs.manager,
        FirmMemberGrant(email=identity.email, role="reviewer"),
    )
    directory.grant_book_member(
        docs.manager,
        docs.book["id"],
        identity.user_id,
        BookMemberGrant(role="reviewer"),
    )
    reviewer = Actor(identity.user_id, docs.manager.firm_id)
    assert _permissions(docs, reviewer)["review"] is True
    assert _permissions(docs, reviewer)["voucher_review"] is False
    document = _approved_document(docs)
    docs.service.generate_voucher(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentVoucherRequest(expected_version=document["version"]),
    )
    with pytest.raises(AccountingError) as denied:
        docs.service.review_voucher(
            reviewer,
            docs.book["id"],
            document["id"],
            DocumentVoucherReview(
                expected_version=document["version"], reason="无单据凭证复核岗位"
            ),
        )
    assert denied.value.status == 403

    DocumentVoucherRoleService(docs.db).grant(
        docs.manager,
        docs.book["id"],
        reviewer.user_id,
        role="voucher_reviewer",
        reason="授予单据凭证复核岗位",
    )
    posted = docs.service.review_voucher(
        reviewer,
        docs.book["id"],
        document["id"],
        DocumentVoucherReview(
            expected_version=document["version"], reason="单据与凭证预览核对一致"
        ),
    )
    assert posted["vouchers"]["generation"]["status"] == "posted"


def test_http_document_attachment_upload_and_download(tmp_path):
    app = create_app(
        tmp_path / "document-attachments-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    data = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    payload = {
        "document_type": "receipt_settlement",
        "document_date": "2026-10-15",
        "summary": "HTTP 证据上传",
        "counterparty": "合成付款方",
        "lines": [
            {"summary": "银行存款", "account_code": "1002", "amount": "100.00"},
            {"summary": "应收账款", "account_code": "1122", "amount": "100.00"},
        ],
    }
    with _http_client(app) as client:
        accountant = _http_auth(client, "accountant")
        reviewer = _http_auth(client, "reviewer")
        book_id = client.get("/api/workbench", headers=accountant).json()["books"][0][
            "id"
        ]
        created = client.post(
            f"/api/books/{book_id}/documents", headers=accountant, json=payload
        )
        assert created.status_code == 201, created.text
        document = created.json()
        uploaded = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/attachments",
            headers=accountant,
            params={"expected_version": document["version"]},
            files={"file": ("证据.pdf", data, "application/pdf")},
        )
        assert uploaded.status_code == 201, uploaded.text
        attachment = uploaded.json()["attachment"]
        assert uploaded.json()["version"] == document["version"] + 1

        detail = client.get(
            f"/api/books/{book_id}/documents/{document['id']}",
            headers=accountant,
        )
        assert detail.status_code == 200
        assert [item["id"] for item in detail.json()["attachments"]] == [
            attachment["id"]
        ]

        downloaded = client.get(
            f"/api/books/{book_id}/documents/{document['id']}"
            f"/attachments/{attachment['id']}/content",
            headers=reviewer,
        )
        assert downloaded.status_code == 200
        assert downloaded.content == data
        assert downloaded.headers["X-Content-SHA256"] == attachment["sha256"]
        assert "sandbox" in downloaded.headers["Content-Security-Policy"]

        duplicate = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/attachments",
            headers=accountant,
            params={"expected_version": uploaded.json()["version"]},
            files={"file": ("证据.pdf", data, "application/pdf")},
        )
        assert duplicate.status_code == 201
        assert duplicate.json()["duplicate"] is True
        assert duplicate.json()["version"] == uploaded.json()["version"]

        submitted = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/submit",
            headers=accountant,
            json={"expected_version": uploaded.json()["version"]},
        )
        assert submitted.status_code == 200, submitted.text
        after_submit = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/attachments",
            headers=accountant,
            params={"expected_version": submitted.json()["version"]},
            files={"file": ("证据.pdf", data, "application/pdf")},
        )
        assert after_submit.status_code == 409


def test_workbench_and_book_choices_report_voucher_role_permissions(docs):
    accounting = AccountingService(docs.db)

    def permissions(actor):
        workbench = accounting.workbench(actor)
        book = next(
            item for item in workbench["books"] if item["id"] == docs.book["id"]
        )
        return book["permissions"]

    before = permissions(docs.editor)
    assert before["voucher_prepare"] is False and before["voucher_review"] is False
    DocumentVoucherRoleService(docs.db).grant(
        docs.manager,
        docs.book["id"],
        docs.editor.user_id,
        role="voucher_maker",
        reason="工作台权限展示测试",
    )
    after = permissions(docs.editor)
    assert after["voucher_prepare"] is True and after["voucher_review"] is False
