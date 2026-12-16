"""HTTP routes for D2 T+ opening migration batches, uploads, builds and freeze receipts."""

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response

from .models import BuildRequest, Category, FreezeRequest, BatchCreate


def build_tplus_opening_router(actor_dependency):
    router = APIRouter(prefix="/api/tplus-opening", tags=["T+ 期初迁移"])

    def service(request: Request):
        return request.app.state.tplus_opening

    @router.get("/templates")
    def templates(
        book_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        return opening.templates(actor, book_id)

    @router.get("/batches")
    def list_batches(
        book_id: str = Query(min_length=1, max_length=100),
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0, le=1_000_000),
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        return opening.list_batches(actor, book_id, limit, offset)

    @router.post("/batches", status_code=201)
    def create_batch(
        payload: BatchCreate,
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        return opening.create_batch(actor, payload)

    @router.get("/batches/{batch_id}")
    def batch_detail(
        batch_id: str,
        version: int | None = Query(default=None, ge=1),
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        return opening.get_batch(actor, batch_id, version)

    @router.post("/batches/{batch_id}/uploads", status_code=201)
    async def upload(
        batch_id: str,
        file: UploadFile = File(...),
        category: Category = Form(...),
        expected_version: int = Form(...),
        upload_key: str = Form(...),
        reason: str = Form(""),
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        from app.accounting.domain import AccountingError
        from app.legacy_migration.normalization import MAX_BYTES
        from starlette.concurrency import run_in_threadpool

        with opening.db.transaction(actor=actor) as conn:
            opening._batch_row(conn, actor, batch_id, "edit")
        try:
            data = await file.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise AccountingError("期初迁移单个文件最多10MB，请分拆文件", 413)
            if not 8 <= len(upload_key) <= 120:
                raise AccountingError("上传编号须为 8–120 字符")
            return await run_in_threadpool(
                opening.upload,
                actor,
                batch_id,
                file.filename,
                data,
                category,
                expected_version,
                upload_key,
                reason,
            )
        finally:
            await file.close()

    @router.post("/batches/{batch_id}/builds", status_code=201)
    def build_version(
        batch_id: str,
        payload: BuildRequest,
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        return opening.build(actor, batch_id, payload)

    @router.post("/batches/{batch_id}/freeze", status_code=201)
    def freeze_batch(
        batch_id: str,
        payload: FreezeRequest,
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        return opening.freeze(actor, batch_id, payload)

    @router.get("/batches/{batch_id}/receipt")
    def receipt(
        batch_id: str,
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        return opening.get_receipt(actor, batch_id)

    @router.get("/batches/{batch_id}/versions/{version}")
    def version_detail(
        batch_id: str,
        version: int,
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        return opening.get_version(actor, batch_id, version)

    @router.get("/batches/{batch_id}/records")
    def records(
        batch_id: str,
        version: int | None = Query(default=None, ge=1),
        category: Category | None = None,
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0, le=1_000_000),
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        return opening.get_records(actor, batch_id, version, category, limit, offset)

    @router.get("/batches/{batch_id}/differences")
    def differences(
        batch_id: str,
        version: int | None = Query(default=None, ge=1),
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        return opening.get_differences(actor, batch_id, version)

    @router.get("/batches/{batch_id}/differences/download")
    def download_differences(
        batch_id: str,
        version: int | None = Query(default=None, ge=1),
        actor=Depends(actor_dependency),
        opening=Depends(service),
    ):
        value = opening.differences_csv(actor, batch_id, version)
        return Response(
            value["content"],
            media_type=value["media_type"],
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''" + quote(value["filename"]),
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return router
