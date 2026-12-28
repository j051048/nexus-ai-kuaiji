"""Read-only file references for a voucher, never a storage location or user-supplied URL."""

from ..accounting.domain import AccountingError
from ..documents.fleet import check_change


def linked_originals(conn, actor, book, voucher):
    scope = (book["id"], book["firm_id"], book["company_id"])
    if (voucher["book_id"], voucher["firm_id"], voucher["company_id"]) != scope or voucher[
        "period"
    ] != book["period"]:
        raise AccountingError("凭证与账套范围不一致", 404)
    files = []

    def add(kind, row, owner):
        files.append(dict(kind=kind, id=row["id"], name=row["filename"], owner_id=owner))

    if voucher["source_kind"] == "draft":
        # Free-text references in manual journals must never authorize retrieval.
        draft = conn.execute(
            "SELECT d.source_id,s.book_id,s.external_id,s.source_kind,s.fingerprint "
            "FROM drafts d JOIN sources s ON s.id=d.source_id AND s.book_id=d.book_id "
            "WHERE d.book_id=? AND d.id=?",
            (book["id"], voucher["source_id"]),
        ).fetchone()
        if draft:
            source = draft["source_id"]
            rights = book["permissions"]
            if draft["source_kind"] == "business" and (rights["edit"] or rights["review"]):
                from ..fsc.sheet_vouchers import verify_source

                # Bind to the issuing event and stored original, not a user-entered reference.
                sheet = verify_source(conn, draft, voucher["source_id"])
                if sheet:
                    add("industry_sheet", sheet, source)
            for row in conn.execute(
                "SELECT a.id,a.filename,a.event_id FROM business_mappings m "
                "JOIN business_events e ON e.id=m.event_id AND e.status='handed_off' "
                "JOIN business_attachments a ON a.event_id=m.event_id AND a.company_id=m.company_id AND a.firm_id=m.firm_id "
                "WHERE m.book_id=? AND m.firm_id=? AND m.company_id=? AND m.source_id=? AND m.draft_id=? "
                "AND NOT EXISTS(SELECT 1 FROM case_supersessions z WHERE z.event_id=a.event_id AND z.old_attachment_id=a.id) ORDER BY a.id",
                (*scope, source, voucher["source_id"]),
            ):
                add("business", row, row["event_id"])
            for row in conn.execute(
                "SELECT DISTINCT f.id,f.filename FROM bank_import_files f JOIN bank_import_source_files s ON s.file_id=f.id AND s.book_id=f.book_id "
                "WHERE f.book_id=? AND f.firm_id=? AND f.company_id=? AND s.source_id=? ORDER BY f.id",
                (*scope, source),
            ):
                add("bank", row, source)
            for row in conn.execute(
                "SELECT id,filename FROM source_originals WHERE book_id=? AND firm_id=? AND company_id=? AND source_id=? ORDER BY id",
                (*scope, source),
            ):
                add("source", row, source)
    documents = conn.execute(
        "SELECT d.*,a.id AS attachment_id,a.filename FROM accounting_document_vouchers v "
        "JOIN accounting_documents d ON d.id=v.document_id AND d.book_id=v.book_id AND d.firm_id=v.firm_id AND d.company_id=v.company_id "
        "JOIN accounting_document_attachments a ON a.document_id=d.id AND a.book_id=d.book_id AND a.firm_id=d.firm_id AND a.company_id=d.company_id "
        "WHERE v.book_id=? AND v.firm_id=? AND v.company_id=? AND v.voucher_id=? AND d.period=? "
        "AND NOT EXISTS (SELECT 1 FROM document_attachment_withdrawals w WHERE w.attachment_id=a.id AND w.document_id=d.id) "
        "ORDER BY d.id,a.id",
        (*scope, voucher["id"], book["period"]),
    ).fetchall()
    for row in documents:
        try:
            check_change(conn, row, actor)
        except AccountingError as exc:
            if exc.status != 409:
                raise
            continue
        add("document", {"id": row["attachment_id"], "filename": row["filename"]}, row["id"])
    return files
