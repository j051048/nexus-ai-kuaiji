from fastapi import APIRouter, Depends, Query, Request
from .efficiency_models import Observation, SessionStart, SessionCommand


def build_efficiency_router(actor_dependency):
    router = APIRouter(prefix="/api", tags=["人工效率测量"])

    def service(request: Request):
        return request.app.state.efficiency

    @router.get("/efficiency/portfolio")
    def portfolio(
        period: str = Query(pattern=r"^20[0-9]{2}-(?:0[1-9]|1[0-2])$"),
        company_id: str | None = Query(None, min_length=1, max_length=100),
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0, le=1_000_000),
        current=Depends(actor_dependency),
        efficiency=Depends(service),
    ):
        return efficiency.portfolio(
            current, period, company_id=company_id, limit=limit, offset=offset
        )

    @router.get("/efficiency/workload")
    def workload(
        period: str = Query(pattern=r"^20[0-9]{2}-(?:0[1-9]|1[0-2])$"),
        company_id: str | None = Query(None, min_length=1, max_length=100),
        limit: int = Query(5, ge=1, le=20),
        summary: bool = False,
        offset: int = Query(0, ge=0, le=1_000_000),
        current=Depends(actor_dependency),
        efficiency=Depends(service),
    ):
        if summary:
            if company_id or offset:
                from ..accounting.domain import AccountingError

                raise AccountingError("完整汇总不能指定单个单位或页码", 422)
            return efficiency.workload_summary(current, period)
        return efficiency.workload(
            current, period, company_id=company_id, limit=limit, offset=offset
        )

    @router.post("/efficiency/observations")
    def observe(
        payload: Observation, current=Depends(actor_dependency), efficiency=Depends(service)
    ):
        return efficiency.observe(current, payload)

    @router.get("/efficiency/sessions")
    def own(
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        current=Depends(actor_dependency),
        efficiency=Depends(service),
    ):
        return efficiency.own(current, limit, offset)

    @router.post("/efficiency/sessions")
    def start(
        payload: SessionStart, current=Depends(actor_dependency), efficiency=Depends(service)
    ):
        return efficiency.start(current, payload)

    @router.post("/efficiency/sessions/{session_id}/commands")
    def command(
        session_id: str,
        payload: SessionCommand,
        current=Depends(actor_dependency),
        efficiency=Depends(service),
    ):
        return efficiency.command(current, session_id, payload)

    @router.get("/books/{book_id}/efficiency")
    def overview(book_id: str, current=Depends(actor_dependency), efficiency=Depends(service)):
        return efficiency.overview(current, book_id)

    return router
