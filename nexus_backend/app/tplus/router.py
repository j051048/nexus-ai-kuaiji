"""HTTP routes for D1 ledger authority and D3 T+ export batches / receipts."""

from fastapi import APIRouter, Depends, Query, Request

from .models import (
    AuthoritySwitchRequest,
    BatchStatus,
    Dataset,
    ExportBatchCreate,
    ExportBatchRebuild,
    ReceiptSubmit,
)


def build_tplus_router(actor_dependency):
    router = APIRouter(prefix="/api/tplus", tags=["账务权威与 T+ 导出批次"])

    def service(request: Request):
        return request.app.state.tplus

    @router.get("/authority")
    def authority(
        company_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.get_authority(actor, company_id)

    @router.post("/authority/switch")
    def switch_authority(
        payload: AuthoritySwitchRequest,
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.switch_authority(actor, payload)

    @router.get("/authority/events")
    def authority_events(
        company_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.authority_history(actor, company_id)

    @router.get("/overview")
    def overview(
        book_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.overview(actor, book_id)

    @router.get("/export-batches")
    def export_batches(
        book_id: str = Query(min_length=1, max_length=100),
        dataset: Dataset | None = None,
        status: BatchStatus | None = None,
        limit: int = 20,
        offset: int = 0,
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.list_batches(actor, book_id, dataset, status, limit, offset)

    @router.post("/export-batches/review-preview")
    def review_preview(
        payload: ExportBatchCreate, actor=Depends(actor_dependency), tplus=Depends(service)
    ):
        return tplus.review_preview(actor, payload)

    @router.post("/export-batches/authorize")
    def authorize_export(
        payload: ExportBatchCreate, actor=Depends(actor_dependency), tplus=Depends(service)
    ):
        return tplus.authorize_export(actor, payload)

    @router.post("/export-batches/preview")
    def preview_export_batch(
        payload: ExportBatchCreate, actor=Depends(actor_dependency), tplus=Depends(service)
    ):
        return tplus.preview_batch(actor, payload)

    @router.post("/export-batches", status_code=201)
    def create_export_batch(
        payload: ExportBatchCreate,
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.create_batch(actor, payload)

    @router.get("/export-batches/{batch_id}")
    def export_batch_detail(
        batch_id: str,
        version: int | None = Query(default=None, ge=1),
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.get_batch(actor, batch_id, version)

    @router.get("/export-batches/{batch_id}/content")
    def export_batch_content(
        batch_id: str,
        version: int | None = Query(default=None, ge=1),
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.get_batch_content(actor, batch_id, version)

    @router.get("/export-batches/{batch_id}/rejected")
    def rejected(
        batch_id: str,
        version: int = Query(ge=1),
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.rejected_file(actor, batch_id, version)

    @router.post("/export-batches/{batch_id}/rebuild")
    def rebuild_export_batch(
        batch_id: str,
        payload: ExportBatchRebuild,
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.rebuild_batch(actor, batch_id, payload)

    @router.post("/export-batches/{batch_id}/receipts", status_code=201)
    def submit_receipt(
        batch_id: str,
        payload: ReceiptSubmit,
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.submit_receipt(actor, batch_id, payload)

    @router.get("/export-batches/{batch_id}/receipts")
    def list_receipts(
        batch_id: str,
        actor=Depends(actor_dependency),
        tplus=Depends(service),
    ):
        return tplus.list_receipts(actor, batch_id)

    return router
