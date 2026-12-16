"""Document evidence attachments: draft-only uploads with immutable metadata.

Uploaded originals are never modified or physically deleted. A draft document
may withdraw an attachment with an auditable reason; the withdrawal is kept in
an append-only table and the original bytes stay in private storage.
"""

from uuid import uuid4

from ..accounting.domain import AccountingError
from ..accounting.service import now

MAX_ATTACHMENTS = 10
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024


class DocumentAttachmentService:
    def __init__(self, documents, store):
        self.documents = documents
        self.db = documents.db
        self.access = documents.access
        self.store = store

    @staticmethod
    def _serialize(row):
        return {
            "id": row["id"],
            "filename": row["filename"],
            "media_type": row["media_type"],
            "sha256": row["sha256"],
            "size_bytes": row["size_bytes"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    def _uploadable(self, conn, actor, book_id, document_id, expected_version):
        book = self.access.book(conn, actor, book_id, "edit")
        row = self.documents._require_document(conn, book, document_id, for_update=True)
        self.documents._require_version(row, expected_version)
        if row["status"] != "draft":
            raise AccountingError("只有草稿单据可以上传证据附件", 409)
        self.documents._require_open_period(conn, book_id, row["period"])
        return book, row

    def _company_of(self, actor, book_id, document_id, expected_version):
        with self.db.transaction(actor=actor) as conn:
            book, _ = self._uploadable(
                conn, actor, book_id, document_id, expected_version
            )
            return book["company_id"]

    def require_upload(self, actor, book_id, document_id, expected_version):
        with self.db.transaction(actor=actor) as conn:
            self._uploadable(conn, actor, book_id, document_id, expected_version)

    def _add_in_transaction(
        self, conn, actor, book_id, document_id, expected_version, stored
    ):
        if stored.get("_upload_replay"):
            book = self.access.book(conn, actor, book_id, "edit")
            row = self.documents._require_document(conn, book, document_id)
            existing = conn.execute(
                "SELECT * FROM accounting_document_attachments "
                "WHERE id=? AND document_id=? AND book_id=? AND firm_id=? "
                "AND company_id=?",
                (
                    stored["id"],
                    document_id,
                    book_id,
                    book["firm_id"],
                    book["company_id"],
                ),
            ).fetchone()
            if existing is None:
                raise AccountingError(
                    "上传凭证绑定的证据附件不存在，请人工核对", 409
                )
            if any(
                existing[key] != stored[key]
                for key in ("filename", "media_type", "sha256", "size_bytes")
            ):
                raise AccountingError(
                    "上传凭证与已登记的证据附件不一致，请人工核对", 409
                )
            return {
                "attachment": self._serialize(existing),
                "version": row["version"],
                "duplicate": True,
            }
        book, row = self._uploadable(
            conn, actor, book_id, document_id, expected_version
        )
        active = (
            "NOT EXISTS (SELECT 1 FROM document_attachment_withdrawals w "
            "WHERE w.attachment_id=a.id)"
        )
        duplicate = conn.execute(
            "SELECT * FROM accounting_document_attachments a "
            "WHERE a.document_id=? AND a.sha256=? AND a.filename=? "
            "AND a.media_type=? AND NOT EXISTS ("
            "SELECT 1 FROM document_attachment_withdrawals w "
            "WHERE w.attachment_id=a.id) "
            "ORDER BY a.created_at, a.id LIMIT 1",
            (
                document_id,
                stored["sha256"],
                stored["filename"],
                stored["media_type"],
            ),
        ).fetchone()
        if duplicate is not None:
            if "_upload_replay" in stored:
                raise AccountingError(
                    "该文件已作为当前证据附件存在，不能通过上传凭证重复绑定", 409
                )
            return {
                "attachment": self._serialize(duplicate),
                "version": row["version"],
                "duplicate": True,
            }
        attachments = conn.execute(
            "SELECT COUNT(*) AS count, COALESCE(SUM(a.size_bytes), 0) AS size "
            "FROM accounting_document_attachments a WHERE a.document_id=? "
            f"AND {active}",
            (document_id,),
        ).fetchone()
        if (
            attachments["count"] >= MAX_ATTACHMENTS
            or attachments["size"] + stored["size_bytes"] > MAX_ATTACHMENT_BYTES
        ):
            raise AccountingError(
                "每张单据最多 10 个证据附件，合计不超过 50 MB", 409
            )
        at = now()
        attachment_id = stored["id"]
        conn.execute(
            "INSERT INTO accounting_document_attachments "
            "(id, firm_id, company_id, book_id, document_id, storage_key, filename, "
            " media_type, sha256, size_bytes, created_by, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                attachment_id,
                book["firm_id"],
                book["company_id"],
                book_id,
                document_id,
                stored["storage_key"],
                stored["filename"],
                stored["media_type"],
                stored["sha256"],
                stored["size_bytes"],
                actor.user_id,
                at,
            ),
        )
        updated = conn.execute(
            "UPDATE accounting_documents SET version=version+1, updated_by=?, "
            "updated_at=? WHERE id=? AND version=?",
            (actor.user_id, at, document_id, row["version"]),
        )
        if updated.rowcount != 1:
            raise AccountingError("单据已被更新，请刷新后重试", 409)
        self.documents._append_event(
            conn,
            book["firm_id"],
            book["company_id"],
            document_id,
            "updated",
            "draft",
            "draft",
            actor,
            f"上传证据附件：{stored['filename']}"[:1000],
            at,
        )
        self.store.retain(stored)
        return {
            "attachment": {
                "id": attachment_id,
                "filename": stored["filename"],
                "media_type": stored["media_type"],
                "sha256": stored["sha256"],
                "size_bytes": stored["size_bytes"],
                "created_by": actor.user_id,
                "created_at": at,
            },
            "version": row["version"] + 1,
            "duplicate": False,
        }

    def add(
        self, actor, book_id, document_id, expected_version, stored, conn=None
    ):
        if conn is not None:
            return self._add_in_transaction(
                conn, actor, book_id, document_id, expected_version, stored
            )
        company_id = self._company_of(
            actor, book_id, document_id, expected_version
        )
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as transaction:
            return self._add_in_transaction(
                transaction,
                actor,
                book_id,
                document_id,
                expected_version,
                stored,
            )

    def content(self, actor, book_id, document_id, attachment_id):
        with self.db.transaction(actor=actor) as conn:
            book = self.access.book(conn, actor, book_id, "read")
            row = self.documents._require_document(conn, book, document_id)
            attachment = conn.execute(
                "SELECT * FROM accounting_document_attachments "
                "WHERE id=? AND document_id=? AND book_id=? AND firm_id=? "
                "AND company_id=?",
                (
                    attachment_id,
                    document_id,
                    book_id,
                    book["firm_id"],
                    book["company_id"],
                ),
            ).fetchone()
            if attachment is None:
                raise AccountingError("证据附件不存在或无权访问", 404)
            withdrawn = conn.execute(
                "SELECT 1 FROM document_attachment_withdrawals "
                "WHERE attachment_id=? AND document_id=?",
                (attachment_id, document_id),
            ).fetchone()
            if withdrawn is not None:
                raise AccountingError("证据附件已撤回，不再作为当前证据提供", 409)
            metadata = self._serialize(attachment)
            metadata["storage_key"] = attachment["storage_key"]
        return metadata, self.store.read(metadata)

    def withdraw(
        self, actor, book_id, document_id, attachment_id, expected_version, reason
    ):
        reason = (reason or "").strip()
        if len(reason) < 2 or len(reason) > 500:
            raise AccountingError("撤回原因须为 2–500 个字符", 422)
        with self.db.transaction(actor=actor) as conn:
            book, _ = self._uploadable(
                conn, actor, book_id, document_id, expected_version
            )
            company_id = book["company_id"]
        with self.db.transaction(
            write=True, actor=actor, company_id=company_id, write_scope="company"
        ) as conn:
            book, row = self._uploadable(
                conn, actor, book_id, document_id, expected_version
            )
            attachment = conn.execute(
                "SELECT * FROM accounting_document_attachments "
                "WHERE id=? AND document_id=? AND book_id=? AND firm_id=? "
                "AND company_id=?",
                (
                    attachment_id,
                    document_id,
                    book_id,
                    book["firm_id"],
                    book["company_id"],
                ),
            ).fetchone()
            if attachment is None:
                raise AccountingError("证据附件不存在或无权访问", 404)
            existing = conn.execute(
                "SELECT id FROM document_attachment_withdrawals "
                "WHERE attachment_id=?",
                (attachment_id,),
            ).fetchone()
            if existing is not None:
                raise AccountingError("证据附件已撤回，不能重复撤回", 409)
            at = now()
            withdrawal_id = uuid4().hex
            conn.execute(
                "INSERT INTO document_attachment_withdrawals "
                "(id, firm_id, company_id, book_id, document_id, attachment_id, "
                " reason, withdrawn_by, withdrawn_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    withdrawal_id,
                    book["firm_id"],
                    book["company_id"],
                    book_id,
                    document_id,
                    attachment_id,
                    reason,
                    actor.user_id,
                    at,
                ),
            )
            updated = conn.execute(
                "UPDATE accounting_documents SET version=version+1, updated_by=?, "
                "updated_at=? WHERE id=? AND version=?",
                (actor.user_id, at, document_id, row["version"]),
            )
            if updated.rowcount != 1:
                raise AccountingError("单据已被更新，请刷新后重试", 409)
            self.documents._append_event(
                conn,
                book["firm_id"],
                book["company_id"],
                document_id,
                "updated",
                "draft",
                "draft",
                actor,
                f"撤回证据附件：{attachment['filename']}（原因：{reason}）"[:1000],
                at,
            )
            return {
                "attachment": self._serialize(attachment),
                "withdrawal": {
                    "id": withdrawal_id,
                    "reason": reason,
                    "withdrawn_by": actor.user_id,
                    "withdrawn_at": at,
                },
                "version": row["version"] + 1,
                "withdrawn": True,
            }

    def discard(self, stored):
        self.store.discard(stored)
