"""HTTP routes for the P1 document chain skeleton."""

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response

from ..accounting.domain import AccountingError
from ..business.storage import MAX_FILE_BYTES, validate_attachment
from .models import (
    DocumentApprove,
    DocumentAttachmentWithdraw,
    DocumentBatchApprove,
    DocumentBatchReject,
    DocumentBatchReversal,
    DocumentBatchVoucher,
    DocumentCancel,
    DocumentCreate,
    DocumentCrossBookBatchRetry,
    DocumentExceptionCreate,
    DocumentNumberLookup,
    DocumentReject,
    DocumentReversalRequest,
    DocumentStatus,
    DocumentSubmit,
    DocumentType,
    DocumentUpdate,
    DocumentVoucherRequest,
    DocumentVoucherReview,
    DocumentVoucherWithdrawal,
    TodoKind,
)


def build_document_router(actor_dependency):
    router = APIRouter(prefix="/api/books/{book_id}/documents", tags=["单据链"])

    def service(request: Request):
        return request.app.state.documents

    def attachments(request: Request):
        return request.app.state.documents.attachments

    @router.get("")
    def list_documents(
        book_id: str,
        status: DocumentStatus | None = Query(default=None),
        document_type: DocumentType | None = Query(default=None),
        period: str | None = Query(default=None, pattern=r"^20\d{2}-(0[1-9]|1[0-2])$"),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.list(
            current,
            book_id,
            status=status,
            document_type=document_type,
            period=period,
            limit=limit,
            offset=offset,
        )

    @router.post("", status_code=201)
    def create_document(
        book_id: str,
        payload: DocumentCreate,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.create(current, book_id, payload)

    # Batch routes must stay above /{document_id}/... so "batch" is never
    # captured as a document id.
    @router.post("/batch/approve")
    def batch_approve_documents(
        book_id: str,
        payload: DocumentBatchApprove,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.batch_approve(current, book_id, payload)

    @router.post("/batch/reject")
    def batch_reject_documents(
        book_id: str,
        payload: DocumentBatchReject,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.batch_reject(current, book_id, payload)

    @router.post("/batch/voucher")
    def batch_generate_vouchers(
        book_id: str,
        payload: DocumentBatchVoucher,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.batch_voucher(current, book_id, payload)

    @router.post("/batch/reversal")
    def batch_request_reversals(
        book_id: str,
        payload: DocumentBatchReversal,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.batch_reversal(current, book_id, payload)

    @router.get("/voucher-reconciliation")
    def voucher_reconciliation(
        book_id: str,
        period: str | None = Query(default=None, pattern=r"^20\d{2}-(0[1-9]|1[0-2])$"),
        document_type: DocumentType | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.voucher_reconciliation(
            current,
            book_id,
            period=period,
            document_type=document_type,
            limit=limit,
            offset=offset,
        )

    @router.get("/{document_id}")
    def document_detail(
        book_id: str,
        document_id: str,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.detail(current, book_id, document_id)

    @router.patch("/{document_id}")
    def update_document(
        book_id: str,
        document_id: str,
        payload: DocumentUpdate,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.update(current, book_id, document_id, payload)

    @router.post("/{document_id}/submit")
    def submit_document(
        book_id: str,
        document_id: str,
        payload: DocumentSubmit,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.submit(current, book_id, document_id, payload)

    @router.post("/{document_id}/approve")
    def approve_document(
        book_id: str,
        document_id: str,
        payload: DocumentApprove,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.approve(current, book_id, document_id, payload)

    @router.post("/{document_id}/reject")
    def reject_document(
        book_id: str,
        document_id: str,
        payload: DocumentReject,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.reject(current, book_id, document_id, payload)

    @router.post("/{document_id}/cancel")
    def cancel_document(
        book_id: str,
        document_id: str,
        payload: DocumentCancel,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.cancel(current, book_id, document_id, payload)

    @router.post("/{document_id}/exceptions", status_code=201)
    def add_document_exception(
        book_id: str,
        document_id: str,
        payload: DocumentExceptionCreate,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.add_exception(current, book_id, document_id, payload)

    @router.post("/{document_id}/voucher")
    def generate_voucher(
        book_id: str,
        document_id: str,
        payload: DocumentVoucherRequest,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.generate_voucher(current, book_id, document_id, payload)

    @router.post("/{document_id}/voucher/approve")
    def review_voucher(
        book_id: str,
        document_id: str,
        payload: DocumentVoucherReview,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.review_voucher(current, book_id, document_id, payload)

    @router.post("/{document_id}/voucher/withdraw")
    def withdraw_voucher_request(
        book_id: str,
        document_id: str,
        payload: DocumentVoucherWithdrawal,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.withdraw_voucher_request(
            current, book_id, document_id, "generation", payload
        )

    @router.post("/{document_id}/reversal")
    def request_reversal(
        book_id: str,
        document_id: str,
        payload: DocumentReversalRequest,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.request_reversal(current, book_id, document_id, payload)

    @router.post("/{document_id}/reversal/approve")
    def review_reversal(
        book_id: str,
        document_id: str,
        payload: DocumentVoucherReview,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.review_reversal(current, book_id, document_id, payload)

    @router.post("/{document_id}/reversal/withdraw")
    def withdraw_reversal_request(
        book_id: str,
        document_id: str,
        payload: DocumentVoucherWithdrawal,
        current=Depends(actor_dependency),
        documents=Depends(service),
    ):
        return documents.withdraw_voucher_request(
            current, book_id, document_id, "reversal", payload
        )

    @router.post("/{document_id}/attachments", status_code=201)
    def upload_attachment(
        book_id: str,
        document_id: str,
        request: Request,
        expected_version: int = Query(ge=1),
        file: UploadFile | None = File(default=None),
        upload_id: str | None = Form(default=None),
        current=Depends(actor_dependency),
        attachment_service=Depends(attachments),
    ):
        claimed = bool(upload_id)
        uploads = request.app.state.uploads if claimed else None
        stored = None
        try:
            if claimed:
                return uploads.consume(
                    current,
                    upload_id,
                    "document_attachment",
                    document_id,
                    lambda conn, metadata: attachment_service.add(
                        current,
                        book_id,
                        document_id,
                        expected_version,
                        metadata,
                        conn=conn,
                    ),
                )
            attachment_service.require_upload(current, book_id, document_id, expected_version)
            if file is None:
                raise AccountingError("请选择文件，或先完成大文件上传校验", 422)
            data = file.file.read(MAX_FILE_BYTES + 1)
            name, detected = validate_attachment(file.filename, file.content_type, data)
            stored = attachment_service.store.put_original(name, detected, data)
            result = attachment_service.add(current, book_id, document_id, expected_version, stored)
            if result["duplicate"]:
                attachment_service.discard(stored)
            return result
        except AccountingError:
            if not claimed and stored is not None:
                attachment_service.discard(stored)
            raise
        finally:
            if file is not None:
                file.file.close()

    @router.post("/{document_id}/attachments/{attachment_id}/withdraw")
    def withdraw_attachment(
        book_id: str,
        document_id: str,
        attachment_id: str,
        payload: DocumentAttachmentWithdraw,
        current=Depends(actor_dependency),
        attachment_service=Depends(attachments),
    ):
        return attachment_service.withdraw(
            current,
            book_id,
            document_id,
            attachment_id,
            payload.expected_version,
            payload.reason,
        )

    @router.get("/{document_id}/attachments/{attachment_id}/content")
    def download_attachment(
        book_id: str,
        document_id: str,
        attachment_id: str,
        current=Depends(actor_dependency),
        attachment_service=Depends(attachments),
    ):
        metadata, data = attachment_service.content(current, book_id, document_id, attachment_id)
        return Response(
            content=data,
            media_type=metadata["media_type"],
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(metadata["filename"], safe=""),
                "Content-Security-Policy": "sandbox; default-src 'none'",
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "X-Content-SHA256": metadata["sha256"],
            },
        )

    return router


def build_document_todos_router(actor_dependency):
    """Cross-book personal todo list for the document workbench."""
    router = APIRouter(prefix="/api/documents", tags=["单据工作台"])

    @router.post("/lookup")
    def document_lookup(
        request: Request,
        response: Response,
        payload: DocumentNumberLookup,
        current=Depends(actor_dependency),
    ):
        # Read only. Keep the number out of URLs, browser history and access logs.
        response.headers["Cache-Control"] = "private, no-store"
        return request.app.state.documents.lookup_number(
            current, payload.number, offset=payload.offset
        )

    @router.get("/todos")
    def document_todos(
        request: Request,
        company_id: str | None = Query(default=None, max_length=64),
        period: str | None = Query(default=None, pattern=r"^20\d{2}-(0[1-9]|1[0-2])$"),
        status: DocumentStatus | None = Query(default=None),
        kind: TodoKind | None = Query(default=None),
        book_id: str | None = Query(None, min_length=1, max_length=100),
        perspective: str | None = Query(default=None, min_length=1, max_length=20),
        q: str = Query(default="", max_length=200),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        current=Depends(actor_dependency),
    ):
        return request.app.state.documents.todos(
            current,
            company_id=company_id,
            period=period,
            status=status,
            kind=kind,
            perspective=perspective,
            book_id=book_id,
            q=q,
            limit=limit,
            offset=offset,
        )

    @router.post("/batch/retry")
    def retry_voucher_batch(
        request: Request,
        payload: DocumentCrossBookBatchRetry,
        current=Depends(actor_dependency),
    ):
        return request.app.state.documents.retry_voucher_batch(current, payload)

    return router
