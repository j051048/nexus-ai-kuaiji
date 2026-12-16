"""B6 附件证据语义：可审计撤回、不物理删除、上传意图恢复与批量限额。"""

import hashlib
import json
from types import SimpleNamespace

import pytest

from app.accounting.directory import DirectoryService
from app.accounting.domain import Actor
from app.accounting.models import BookMemberGrant, FirmMemberGrant
from app.business.storage import MAX_FILE_BYTES, AttachmentStore, validate_attachment
from app.documents.attachments import (
    MAX_ATTACHMENTS,
    MAX_ATTACHMENT_BYTES,
    DocumentAttachmentService,
)
from app.documents.models import DocumentCreate
from app.main import create_app
from test_p1_01_document_chain import _http_auth, _http_client
from test_p1_02_document_vouchers import _balanced_lines, docs  # noqa: F401

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _new_draft(docs, summary="带证据的收入确认"):
    return docs.service.create(
        docs.creator,
        docs.book["id"],
        DocumentCreate(
            document_type="income_confirmation",
            document_date="2026-10-15",
            summary=summary,
            counterparty="合成客户",
            lines=_balanced_lines(),
        ),
    )


def _upload_attachment(attachments, docs, document, data=PDF, name="合同.pdf"):
    filename, media_type = validate_attachment(name, "application/pdf", data)
    stored = attachments.store.put_original(filename, media_type, data)
    return attachments.add(
        docs.creator,
        docs.book["id"],
        document["id"],
        document["version"],
        stored,
    )


def test_withdraw_is_auditable_append_only_and_keeps_original_bytes(docs, tmp_path):
    store = AttachmentStore(root=tmp_path / "document-blobs")
    attachments = DocumentAttachmentService(docs.service, store)
    document = _new_draft(docs)
    uploaded = _upload_attachment(attachments, docs, document)
    attachment = uploaded["attachment"]
    version_after_upload = uploaded["version"]

    metadata, content = attachments.content(
        docs.creator, docs.book["id"], document["id"], attachment["id"]
    )
    assert content == PDF and metadata["filename"] == "合同.pdf"

    # Version and reason are validated on the server.
    with pytest.raises(Exception) as stale:
        attachments.withdraw(
            docs.creator,
            docs.book["id"],
            document["id"],
            attachment["id"],
            version_after_upload - 1,
            "版本过期",
        )
    assert getattr(stale.value, "status", None) == 409
    with pytest.raises(Exception) as short_reason:
        attachments.withdraw(
            docs.creator,
            docs.book["id"],
            document["id"],
            attachment["id"],
            version_after_upload,
            " ",
        )
    assert getattr(short_reason.value, "status", None) == 422
    directory = DirectoryService(docs.db)
    identity = SimpleNamespace(
        user_id="b6viewer",
        display_name="b6viewer",
        email="b6viewer@example.test",
    )
    directory.register_identity(identity)
    directory.grant_firm_member(
        docs.manager, FirmMemberGrant(email=identity.email, role="operator")
    )
    directory.grant_book_member(
        docs.manager,
        docs.book["id"],
        identity.user_id,
        BookMemberGrant(role="viewer"),
    )
    viewer = Actor(identity.user_id, docs.manager.firm_id)
    with pytest.raises(Exception) as denied:
        attachments.withdraw(
            viewer,
            docs.book["id"],
            document["id"],
            attachment["id"],
            version_after_upload,
            "复核人不能撤回",
        )
    assert getattr(denied.value, "status", None) == 403

    withdrawn = attachments.withdraw(
        docs.creator,
        docs.book["id"],
        document["id"],
        attachment["id"],
        version_after_upload,
        "上传了错误的合同扫描件",
    )
    assert withdrawn["withdrawn"] is True
    assert withdrawn["version"] == version_after_upload + 1
    assert withdrawn["withdrawal"]["reason"] == "上传了错误的合同扫描件"
    assert withdrawn["withdrawal"]["withdrawn_by"] == docs.creator.user_id

    detail = docs.service.detail(docs.creator, docs.book["id"], document["id"])
    assert detail["attachments"] == []
    assert len(detail["withdrawn_attachments"]) == 1
    item = detail["withdrawn_attachments"][0]
    assert item["id"] == attachment["id"]
    assert item["withdrawal"]["reason"] == "上传了错误的合同扫描件"
    assert detail["events"][-1]["action"] == "updated"
    assert "撤回证据附件" in detail["events"][-1]["note"]
    assert "上传了错误的合同扫描件" in detail["events"][-1]["note"]

    with pytest.raises(Exception) as gone:
        attachments.content(
            docs.creator, docs.book["id"], document["id"], attachment["id"]
        )
    assert getattr(gone.value, "status", None) == 409

    # The original metadata row and bytes are retained, not physically deleted.
    with docs.db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM accounting_document_attachments WHERE id=?",
            (attachment["id"],),
        ).fetchone()
        assert row is not None and row["sha256"] == hashlib.sha256(PDF).hexdigest()
        withdrawal = conn.execute(
            "SELECT * FROM document_attachment_withdrawals WHERE attachment_id=?",
            (attachment["id"],),
        ).fetchone()
        assert withdrawal["reason"] == "上传了错误的合同扫描件"
    assert (
        store.read(
            {
                "storage_key": row["storage_key"],
                "size_bytes": row["size_bytes"],
                "sha256": row["sha256"],
            }
        )
        == PDF
    )

    with pytest.raises(Exception) as repeated:
        attachments.withdraw(
            docs.creator,
            docs.book["id"],
            document["id"],
            attachment["id"],
            withdrawn["version"],
            "重复撤回",
        )
    assert getattr(repeated.value, "status", None) == 409

    # Append-only: withdrawal rows cannot be modified or deleted, and the
    # underlying attachment row is still protected from physical deletion.
    for sql in (
        "UPDATE document_attachment_withdrawals SET reason='篡改' WHERE attachment_id=?",
        "DELETE FROM document_attachment_withdrawals WHERE attachment_id=?",
        "DELETE FROM accounting_document_attachments WHERE id=?",
    ):
        with pytest.raises(Exception):
            with docs.db.transaction(
                write=True,
                actor=docs.creator,
                company_id=docs.book["company_id"],
                write_scope="company",
            ) as conn:
                conn.execute(sql, (attachment["id"],))

    # A withdrawn attachment no longer consumes the per-document quota.
    replacement = _upload_attachment(attachments, docs, _new_draft(docs, "替换件"))
    assert replacement["duplicate"] is False
    fresh = _new_draft(docs, "撤回后可重传")
    first = attachments.add(
        docs.creator,
        docs.book["id"],
        fresh["id"],
        fresh["version"],
        store.put_original("合同.pdf", "application/pdf", PDF),
    )
    attachments.withdraw(
        docs.creator,
        docs.book["id"],
        fresh["id"],
        first["attachment"]["id"],
        first["version"],
        "替换为新合同",
    )
    again = attachments.add(
        docs.creator,
        docs.book["id"],
        fresh["id"],
        first["version"] + 1,
        store.put_original("合同.pdf", "application/pdf", PDF),
    )
    assert again["duplicate"] is False and again["version"] == first["version"] + 2


def test_withdraw_rejected_once_document_leaves_draft(docs, tmp_path):
    store = AttachmentStore(root=tmp_path / "document-blobs")
    attachments = DocumentAttachmentService(docs.service, store)
    document = _new_draft(docs)
    uploaded = _upload_attachment(attachments, docs, document)
    from app.documents.models import DocumentSubmit

    docs.service.submit(
        docs.creator,
        docs.book["id"],
        document["id"],
        DocumentSubmit(expected_version=uploaded["version"]),
    )
    with pytest.raises(Exception) as closed:
        attachments.withdraw(
            docs.creator,
            docs.book["id"],
            document["id"],
            uploaded["attachment"]["id"],
            uploaded["version"] + 1,
            "提交后不允许撤回",
        )
    assert getattr(closed.value, "status", None) == 409


def test_batch_upload_limits_are_enforced_server_side(docs, tmp_path):
    store = AttachmentStore(root=tmp_path / "document-blobs")
    attachments = DocumentAttachmentService(docs.service, store)
    document = _new_draft(docs)
    version = document["version"]
    for index in range(MAX_ATTACHMENTS):
        data = PDF + f"% file {index}\n".encode()
        stored = store.put_original(
            f"证据{index}.pdf", "application/pdf", data
        )
        added = attachments.add(
            docs.creator, docs.book["id"], document["id"], version, stored
        )
        assert added["duplicate"] is False
        version = added["version"]
    overflow = store.put_original(
        "第11件.pdf", "application/pdf", PDF + b"% overflow\n"
    )
    with pytest.raises(Exception) as over_limit:
        attachments.add(
            docs.creator, docs.book["id"], document["id"], version, overflow
        )
    assert getattr(over_limit.value, "status", None) == 409
    assert "10" in str(getattr(over_limit.value, "detail", ""))


def test_attachment_aggregate_bytes_limit_rejects_without_insert_or_version_bump(
    docs, tmp_path
):
    """合计 50 MB 上限：只构造元数据 size_bytes，不写入 50 MB 真实文件。"""
    store = AttachmentStore(root=tmp_path / "document-blobs")
    attachments = DocumentAttachmentService(docs.service, store)
    document = _new_draft(docs, summary="合计大小上限")
    version = document["version"]
    # 5 个附件各声明 10 MB，合计恰好 50 MB 仍允许。
    for index in range(5):
        data = PDF + f"% placeholder {index}\n".encode()
        stored = store.put_original(
            f"元数据证据{index}.pdf", "application/pdf", data
        )
        stored["size_bytes"] = 10 * 1024 * 1024
        added = attachments.add(
            docs.creator, docs.book["id"], document["id"], version, stored
        )
        assert added["duplicate"] is False
        version = added["version"]
    assert version == document["version"] + 5
    # 再多一个任意大小的有效附件就超过 50 MB。
    overflow = store.put_original(
        "超合计.pdf", "application/pdf", PDF + b"% aggregate overflow\n"
    )
    with pytest.raises(Exception) as over_bytes:
        attachments.add(
            docs.creator, docs.book["id"], document["id"], version, overflow
        )
    assert getattr(over_bytes.value, "status", None) == 409
    assert "50 MB" in str(getattr(over_bytes.value, "detail", ""))
    with docs.db.transaction() as conn:
        summary = conn.execute(
            "SELECT COUNT(*) AS count, COALESCE(SUM(size_bytes), 0) AS size "
            "FROM accounting_document_attachments WHERE document_id=?",
            (document["id"],),
        ).fetchone()
        current = conn.execute(
            "SELECT version FROM accounting_documents WHERE id=?",
            (document["id"],),
        ).fetchone()
    assert summary["count"] == 5
    assert summary["size"] == MAX_ATTACHMENT_BYTES
    assert current["version"] == version


def test_single_document_attachment_over_10mb_is_rejected_before_storage(docs, tmp_path):
    """单文件 10 MB 上限：超限字节在登记/落盘前被拒绝。"""
    oversized = PDF + b"0" * (MAX_FILE_BYTES - len(PDF) + 1)
    assert len(oversized) == MAX_FILE_BYTES + 1
    with pytest.raises(Exception) as too_large:
        validate_attachment("超大证据.pdf", "application/pdf", oversized)
    assert getattr(too_large.value, "status", None) == 413
    assert "10 MB" in str(getattr(too_large.value, "detail", ""))
    store = AttachmentStore(root=tmp_path / "document-blobs")
    with pytest.raises(Exception) as store_reject:
        store.put_original("超大证据.pdf", "application/pdf", oversized)
    assert getattr(store_reject.value, "status", None) == 413
    attachments = DocumentAttachmentService(docs.service, store)
    document = _new_draft(docs, summary="单文件上限")
    with docs.db.transaction() as conn:
        summary = conn.execute(
            "SELECT COUNT(*) AS count FROM accounting_document_attachments "
            "WHERE document_id=?",
            (document["id"],),
        ).fetchone()
    assert summary["count"] == 0
    assert attachments.store is store


def _upload_intent(client, headers, purpose, data, filename, media_type):
    created = client.post(
        "/api/uploads",
        headers=headers,
        json={
            "purpose": purpose,
            "filename": filename,
            "media_type": media_type,
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        },
    )
    assert created.status_code == 201, created.text
    identifier = created.json()["id"]
    saved = client.put(
        f"/api/uploads/{identifier}/content", headers=headers, content=data
    )
    assert saved.status_code == 200, saved.text
    return identifier


def test_http_document_attachment_upload_intent_is_replayable_exactly_once(tmp_path):
    app = create_app(
        tmp_path / "b6-http.db",
        seed=True,
        attachment_root=tmp_path / "originals",
    )
    payload = {
        "document_type": "receipt_settlement",
        "document_date": "2026-10-15",
        "summary": "B6 上传意图证据",
        "counterparty": "合成付款方",
        "lines": [
            {"summary": "银行存款", "account_code": "1002", "amount": "100.00"},
            {"summary": "应收账款", "account_code": "1122", "amount": "100.00"},
        ],
    }
    with _http_client(app) as client:
        accountant = _http_auth(client, "accountant")
        book_id = client.get("/api/workbench", headers=accountant).json()["books"][0][
            "id"
        ]
        first = client.post(
            f"/api/books/{book_id}/documents", headers=accountant, json=payload
        )
        assert first.status_code == 201, first.text
        second = client.post(
            f"/api/books/{book_id}/documents", headers=accountant, json=payload
        )
        assert second.status_code == 201, second.text
        document = first.json()
        upload_id = _upload_intent(
            client, accountant, "document_attachment", PDF, "合同.pdf", "application/pdf"
        )
        request = {
            "headers": accountant,
            "params": {"expected_version": document["version"]},
            "data": {"upload_id": upload_id},
        }
        accepted = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/attachments",
            **request,
        )
        assert accepted.status_code == 201, accepted.text
        assert accepted.json()["duplicate"] is False
        replay = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/attachments",
            **request,
        )
        assert replay.status_code == 201, replay.text
        assert replay.json()["attachment"] == accepted.json()["attachment"]
        assert replay.json()["version"] == accepted.json()["version"]
        assert replay.json()["duplicate"] is True
        attachment = accepted.json()["attachment"]
        with app.state.service.db.transaction() as conn:
            intent = conn.execute(
                "SELECT * FROM upload_intents WHERE id=?", (upload_id,)
            ).fetchone()
            binding = json.loads(intent["binding_json"])
            assert intent["state"] == "consumed"
            assert binding["purpose"] == "document_attachment"
            assert binding["target_kind"] == "accounting_document"
            assert binding["target_id"] == document["id"]
            assert binding["book_id"] == book_id
            assert binding["attachment_table"] == "accounting_document_attachments"
            assert intent["consumed_ref"] == (
                f"accounting_document_attachments:{attachment['id']}"
            )
            count = conn.execute(
                "SELECT COUNT(*) FROM accounting_document_attachments "
                "WHERE document_id=?",
                (document["id"],),
            ).fetchone()[0]
            assert count == 1

        # A consumed upload cannot be re-bound to another document.
        other = second.json()
        mismatch = client.post(
            f"/api/books/{book_id}/documents/{other['id']}/attachments",
            headers=accountant,
            params={"expected_version": other["version"]},
            data={"upload_id": upload_id},
        )
        assert mismatch.status_code == 409, mismatch.text

        # An upload intent issued for another purpose cannot be used as document evidence.
        wrong = _upload_intent(
            client, accountant, "event_attachment", PDF, "合同.pdf", "application/pdf"
        )
        refused = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/attachments",
            headers=accountant,
            params={"expected_version": accepted.json()["version"]},
            data={"upload_id": wrong},
        )
        assert refused.status_code in {403, 409, 422}, refused.text

        # Multipart upload without a file or upload intent is rejected.
        empty = client.post(
            f"/api/books/{book_id}/documents/{document['id']}/attachments",
            headers=accountant,
            params={"expected_version": accepted.json()["version"]},
        )
        assert empty.status_code == 422, empty.text

        # HTTP withdrawal returns the new auditable detail version.
        withdrawn = client.post(
            f"/api/books/{book_id}/documents/{document['id']}"
            f"/attachments/{attachment['id']}/withdraw",
            headers=accountant,
            json={
                "expected_version": accepted.json()["version"],
                "reason": "扫描件不清晰，撤回重传",
            },
        )
        assert withdrawn.status_code == 200, withdrawn.text
        body = withdrawn.json()
        assert body["withdrawn"] is True
        assert body["withdrawal"]["reason"] == "扫描件不清晰，撤回重传"
        detail = client.get(
            f"/api/books/{book_id}/documents/{document['id']}",
            headers=accountant,
        )
        assert detail.status_code == 200
        assert detail.json()["attachments"] == []
        assert detail.json()["withdrawn_attachments"][0]["id"] == attachment["id"]
        download = client.get(
            f"/api/books/{book_id}/documents/{document['id']}"
            f"/attachments/{attachment['id']}/content",
            headers=accountant,
        )
        assert download.status_code == 409
