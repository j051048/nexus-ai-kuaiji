"""HTTP routes for E2/E3/E5 read-only reconciliation and operating analysis.

Every endpoint is a GET and never writes; no e-tax bureau is contacted, no invoice
is verified online and no model computes amounts.
"""

from fastapi import APIRouter, Depends, Query, Request


def build_analytics_router(actor_dependency):
    router = APIRouter(prefix="/api/analytics", tags=["E2/E3/E5 对账与经营分析"])

    def analytics(request: Request):
        return request.app.state.analytics

    @router.get("/reimbursement")
    def reimbursement_recon(
        book_id: str = Query(min_length=1, max_length=100),
        period: str = Query(min_length=7, max_length=7),
        as_of: str | None = Query(default=None, max_length=10),
        batch_id: str | None = Query(default=None, max_length=100),
        actor=Depends(actor_dependency),
        service=Depends(analytics),
    ):
        return service.reimbursement_recon(
            actor, book_id, period, as_of=as_of, batch_id=batch_id
        )

    @router.get("/revenue")
    def revenue_recon(
        book_id: str = Query(min_length=1, max_length=100),
        period: str = Query(min_length=7, max_length=7),
        as_of: str | None = Query(default=None, max_length=10),
        actor=Depends(actor_dependency),
        service=Depends(analytics),
    ):
        return service.revenue_recon(actor, book_id, period, as_of=as_of)

    @router.get("/operating")
    def operating_overview(
        book_id: str = Query(min_length=1, max_length=100),
        period: str = Query(min_length=7, max_length=7),
        dimension: str = Query(default="vehicle", max_length=20),
        as_of: str | None = Query(default=None, max_length=10),
        actor=Depends(actor_dependency),
        service=Depends(analytics),
    ):
        return service.operating_overview(
            actor, book_id, period, dimension=dimension, as_of=as_of
        )

    @router.get("/operating/{dimension}/{key:path}")
    def operating_drilldown(
        dimension: str,
        key: str,
        book_id: str = Query(min_length=1, max_length=100),
        period: str = Query(min_length=7, max_length=7),
        as_of: str | None = Query(default=None, max_length=10),
        actor=Depends(actor_dependency),
        service=Depends(analytics),
    ):
        return service.operating_drilldown(
            actor, book_id, period, dimension, key, as_of=as_of
        )

    @router.get("/daily")
    def daily_report(
        book_id: str = Query(min_length=1, max_length=100),
        date_from: str = Query(min_length=10, max_length=10),
        date_to: str = Query(min_length=10, max_length=10),
        actor=Depends(actor_dependency),
        service=Depends(analytics),
    ):
        return service.daily(actor, book_id, date_from, date_to)

    return router
