"""HTTP routes for the unified exception pool and automation metrics (B8/B9)."""

from fastapi import APIRouter, Depends, Query, Request

from ..accounting.review_models import ReviewItem
from .models import (
    PoolAssign,
    PoolCategory,
    PoolClaim,
    PoolComment,
    PoolManualCreate,
    PoolMerge,
    PoolReopen,
    PoolResolve,
    PoolSourceType,
    PoolStart,
    PoolStatus,
)


def build_exception_pool_router(actor_dependency):
    router = APIRouter(prefix="/api/exception-pool", tags=["异常池"])

    def service(request: Request):
        return request.app.state.exception_pool

    @router.get("")
    def listing(
        company_id: str | None = None,
        book_id: str | None = None,
        status: PoolStatus | None = None,
        source_type: PoolSourceType | None = None,
        source_id: str | None = Query(default=None, min_length=1, max_length=160),
        category: PoolCategory | None = None,
        assignee_id: str | None = None,
        overdue: bool = False,
        mine: bool = False,
        q: str | None = Query(default=None, max_length=100),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100000),
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.list(
            actor,
            company_id=company_id,
            book_id=book_id,
            status=status,
            source_type=source_type,
            source_id=source_id,
            category=category,
            assignee_id=assignee_id,
            overdue=overdue,
            mine=mine,
            q=q,
            limit=limit,
            offset=offset,
        )

    @router.get("/inspections")
    def inspection_report(book_id: str, actor=Depends(actor_dependency), pool=Depends(service)):
        from .inspections import inspections

        return inspections(pool.db, actor, book_id)

    @router.post("/inspections")
    def inspect_now(book_id: str, actor=Depends(actor_dependency), pool=Depends(service)):
        from .inspections import inspections

        return inspections(pool.db, actor, book_id, refresh=True)

    @router.post("/sync")
    def sync(
        company_id: str | None = None,
        book_id: str | None = None,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.sync(actor, company_id=company_id, book_id=book_id)

    @router.post("/review-followup")
    def followup(
        request: Request,
        payload: ReviewItem,
        reason: str,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        result = pool.review_followup(actor, request.app.state.review, payload, reason)
        return {k: result[k] for k in ("id", "status", "assignee_id")}

    @router.post("/items", status_code=201)
    def create_manual(
        payload: PoolManualCreate,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.create_manual(actor, payload)

    @router.get("/assignees")
    def assignees(
        company_id: str,
        item_id: str | None = None,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.assignees(actor, company_id, item_id=item_id)

    @router.get("/items/{item_id}")
    def detail(
        item_id: str,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.get(actor, item_id)

    @router.post("/items/{item_id}/assign")
    def assign(
        item_id: str,
        payload: PoolAssign,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.assign(actor, item_id, payload)

    @router.post("/items/{item_id}/claim")
    def claim(
        item_id: str,
        payload: PoolClaim,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.claim(actor, item_id, payload)

    @router.post("/items/{item_id}/start")
    def start(
        item_id: str,
        payload: PoolStart,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.start(actor, item_id, payload)

    @router.post("/items/{item_id}/comments")
    def comment(
        item_id: str,
        payload: PoolComment,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.comment(actor, item_id, payload)

    @router.post("/items/{item_id}/resolve")
    def resolve(
        item_id: str,
        payload: PoolResolve,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.resolve(actor, item_id, payload)

    @router.post("/items/{item_id}/reopen")
    def reopen(
        item_id: str,
        payload: PoolReopen,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.reopen(actor, item_id, payload)

    @router.post("/items/{item_id}/merge")
    def merge(
        item_id: str,
        payload: PoolMerge,
        actor=Depends(actor_dependency),
        pool=Depends(service),
    ):
        return pool.merge(actor, item_id, payload)

    return router


def build_automation_metrics_router(actor_dependency):
    router = APIRouter(prefix="/api/automation-metrics", tags=["自动化指标"])

    def service(request: Request):
        return request.app.state.automation_metrics

    @router.get("")
    def overview(
        company_id: str | None = None,
        book_id: str | None = None,
        document_type: str | None = None,
        period: str | None = Query(default=None, pattern=r"^20\d{2}-(0[1-9]|1[0-2])$"),
        date_from: str | None = Query(default=None, alias="from", max_length=40),
        date_to: str | None = Query(default=None, alias="to", max_length=40),
        actor=Depends(actor_dependency),
        metrics=Depends(service),
    ):
        return metrics.compute(
            actor,
            company_id=company_id,
            book_id=book_id,
            document_type=document_type,
            period=period,
            date_from=date_from,
            date_to=date_to,
        )

    return router
