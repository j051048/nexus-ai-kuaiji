from fastapi import APIRouter, Depends, Request

from .bank_formats import bank_format_catalog
from .proxy import Check, Checks
from .intake import Handoff, Intake, Registration, Upload
from .models import (
    WriteoffConfirm,
    WriteoffImportCreate,
    WriteoffOrderCreate,
    WriteoffPost,
    WriteoffReject,
    WriteoffReview,
    WriteoffReverse,
    WriteoffSuggestionQuery,
    WriteoffVersionRequest,
)


def build_writeoff_router(actor_dependency):
    router = APIRouter(prefix="/api/writeoff", tags=["银行回单与往来核销"])

    def service(request: Request):
        return request.app.state.writeoff

    @router.get("/banks")
    def banks(current=Depends(actor_dependency), writeoff=Depends(service)):
        return {"banks": bank_format_catalog()}

    @router.get("/proxy-checks")
    def proxy_checks(book_id: str, current=Depends(actor_dependency), writeoff=Depends(service)):
        return Checks(writeoff).list(current, book_id)

    @router.post("/proxy-checks/link")
    def link_proxy(
        book_id: str, payload: Check, current=Depends(actor_dependency), writeoff=Depends(service)
    ):
        return Checks(writeoff).link(current, book_id, payload)

    @router.post("/proxy-checks")
    def confirm_proxy(
        book_id: str, payload: Check, current=Depends(actor_dependency), writeoff=Depends(service)
    ):
        return Checks(writeoff).confirm(current, book_id, payload)

    @router.get("/overview")
    def overview(
        book_id: str,
        exception_id: str | None = None,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.overview(current, book_id, exception_id=exception_id)

    @router.get("/open-items")
    def open_items(
        book_id: str,
        q: str | None = None,
        kind: str | None = None,
        limit: int = 50,
        offset: int = 0,
        ids: str | None = None,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        id_list = [item.strip() for item in ids.split(",") if item.strip()] if ids else None
        return writeoff.list_open_items(
            current,
            book_id,
            q=q,
            kind=kind,
            limit=limit,
            offset=offset,
            ids=id_list,
        )

    @router.post("/intake/preview")
    def preview(payload: Upload, current=Depends(actor_dependency), writeoff=Depends(service)):
        return Intake(writeoff).preview(current, payload)

    @router.post("/intake")
    def handoff(payload: Handoff, current=Depends(actor_dependency), writeoff=Depends(service)):
        return Intake(writeoff).submit(current, payload.upload, payload.fingerprint)

    @router.get("/intake")
    def tasks(book_id: str, current=Depends(actor_dependency), writeoff=Depends(service)):
        return Intake(writeoff).tasks(current, book_id)

    @router.get("/intake/history")
    def history(
        book_id: str,
        limit: int = 50,
        offset: int = 0,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return Intake(writeoff).history(current, book_id, limit, offset)

    @router.get("/intake/{task}")
    def reread(
        task: str, book_id: str, current=Depends(actor_dependency), writeoff=Depends(service)
    ):
        flow = Intake(writeoff)
        upload, _ = flow.load(current, book_id, task)
        return flow.preview(current, upload)

    @router.post("/intake/{task}/register")
    def register(
        task: str,
        payload: Registration,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return Intake(writeoff).register(current, payload.book_id, task, payload.fingerprint)

    @router.post("/imports")
    def import_file(
        payload: WriteoffImportCreate,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.import_file(current, payload)

    @router.post("/suggestions")
    def suggestions(
        payload: WriteoffSuggestionQuery,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.suggestions(current, payload)

    @router.post("/orders")
    def create_order(
        payload: WriteoffOrderCreate,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.create_order(current, payload)

    @router.get("/orders")
    def list_orders(
        book_id: str,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.list_orders(current, book_id)

    @router.get("/orders/{order_id}")
    def get_order(
        order_id: str,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.get_order(current, order_id)

    @router.post("/orders/{order_id}/accept")
    def accept(
        order_id: str,
        payload: WriteoffVersionRequest,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.accept(current, order_id, payload)

    @router.post("/orders/{order_id}/reject")
    def reject(
        order_id: str,
        payload: WriteoffReject,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.reject(current, order_id, payload)

    @router.post("/orders/{order_id}/confirm")
    def confirm(
        order_id: str,
        payload: WriteoffConfirm,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.confirm(current, order_id, payload)

    @router.post("/orders/{order_id}/review")
    def review(
        order_id: str,
        payload: WriteoffReview,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.review(current, order_id, payload)

    @router.post("/orders/{order_id}/post")
    def post(
        order_id: str,
        payload: WriteoffPost,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.post(current, order_id, payload)

    @router.post("/orders/{order_id}/reverse")
    def reverse(
        order_id: str,
        payload: WriteoffReverse,
        current=Depends(actor_dependency),
        writeoff=Depends(service),
    ):
        return writeoff.reverse(current, order_id, payload)

    return router
