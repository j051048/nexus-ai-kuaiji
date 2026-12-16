from fastapi import APIRouter, Depends, Query, Request

from ..accounting.service import fingerprint
from ..batch_ops.models import CreateMonthlyOpenBatch
from .batch import BatchOpen


def build_monthly_workbench_router(actor_dependency):
    router = APIRouter(prefix="/api/monthly", tags=["客户月度进度"])

    def service(request: Request):
        return request.app.state.monthly_workbench

    def batch_ops(request: Request):
        return request.app.state.batch_operations

    def briefing(request: Request):
        return request.app.state.monthly_briefing

    @router.get("/workbench")
    def workbench(
        period: str = Query(pattern=r"^20[0-9]{2}-(?:0[1-9]|1[0-2])$"),
        search: str = Query(default="", max_length=120),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
        focus: str = Query(default="all", pattern="^(all|mine|due|materials|review|receipt)$"),
        current=Depends(actor_dependency),
        monthly=Depends(service),
    ):
        return monthly.list(current, period, search, limit, offset, focus)

    @router.get("/annual")
    def annual(
        year: int = Query(ge=2000, le=2099),
        current=Depends(actor_dependency),
        monthly=Depends(service),
    ):
        return monthly.annual(current, year)

    @router.get("/cockpit")
    def cockpit(
        period: str = Query(pattern=r"^20[0-9]{2}-(?:0[1-9]|1[0-2])$"),
        company_id: str | None = Query(default=None, max_length=200),
        status: str = Query(
            default="all", pattern="^(all|not_started|in_progress|blocked|complete)$"
        ),
        current=Depends(actor_dependency),
        monthly=Depends(service),
    ):
        return monthly.cockpit(current, period, company_id, status)

    @router.post("/batch/open", status_code=202)
    def batch_open(
        payload: BatchOpen,
        current=Depends(actor_dependency),
        batches=Depends(batch_ops),
    ):
        key = "monthly-open:" + fingerprint(payload.model_dump(mode="json"))
        return batches.create_monthly_open(
            current,
            CreateMonthlyOpenBatch(**payload.model_dump(), idempotency_key=key),
        )

    @router.get("/books/{book_id}/briefing")
    def book_briefing(
        book_id: str,
        current=Depends(actor_dependency),
        service=Depends(briefing),
    ):
        return service.briefing(current, book_id)

    return router
