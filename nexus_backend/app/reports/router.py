from fastapi import APIRouter, Depends, Query, Request, Response

from .models import (
    ReportCommand,
    ReportDifferenceNote,
    ReportGenerate,
    ReportNote,
    ReportReconcile,
)
from .profit import ProfitMappingWrite
from .cash_allocation import Allocation, Verify, CashFlow


def build_report_router(actor_dependency):
    router = APIRouter(prefix="/api/reports", tags=["B04报表"])

    def service(request: Request):
        return request.app.state.reports

    def profit(request: Request):
        return request.app.state.profit

    def fleet(request: Request):
        return request.app.state.fleet

    @router.get("/cash-allocation/{book_id}")
    def cash_allocations(book_id: str, current=Depends(actor_dependency), reports=Depends(service)):
        return CashFlow(reports).overview(current, book_id)

    @router.post("/cash-allocation/{book_id}")
    def save_cash(
        book_id: str, body: Allocation, current=Depends(actor_dependency), reports=Depends(service)
    ):
        return CashFlow(reports).save(current, book_id, body)

    @router.post("/cash-allocation/{book_id}/review")
    def review_cash(
        book_id: str, body: Verify, current=Depends(actor_dependency), reports=Depends(service)
    ):
        return CashFlow(reports).verify(current, book_id, body)

    @router.get("/profit/mapping")
    def profit_mapping(
        book_id: str = Query(min_length=1, max_length=100),
        current=Depends(actor_dependency),
        profit=Depends(profit),
    ):
        return profit.mapping(current, book_id)

    @router.put("/profit/mapping")
    def save_profit_mapping(
        payload: ProfitMappingWrite,
        book_id: str = Query(min_length=1, max_length=100),
        current=Depends(actor_dependency),
        profit=Depends(profit),
    ):
        return profit.save_mapping(current, book_id, payload)

    @router.get("/profit/variance")
    def profit_variance(
        book_id: str,
        baseline_book_id: str,
        current=Depends(actor_dependency),
        profit=Depends(profit),
        line_code: str = "",
    ):
        return profit.variance(current, book_id, baseline_book_id, line_code)

    @router.get("/profit/impacts")
    def profit_impacts(
        book_id: str = Query(min_length=1, max_length=100),
        voucher_id: str = Query(min_length=1, max_length=100),
        current=Depends(actor_dependency),
        profit=Depends(profit),
    ):
        return profit.impacts(current, book_id, voucher_id)

    @router.get("/profit")
    def profit_overview(
        book_id: str = Query(min_length=1, max_length=100),
        period: str = Query(min_length=7, max_length=7),
        line_code: str = Query(default="", max_length=40),
        report_run_id: str = Query(default="", max_length=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
        limit: int = Query(default=200, ge=1, le=500),
        current=Depends(actor_dependency),
        profit=Depends(profit),
    ):
        return profit.overview(
            current, book_id, period, line_code, report_run_id, offset=offset, limit=limit
        )

    @router.get("/briefing")
    def briefing(
        book_id: str = Query(min_length=1, max_length=100),
        company_id: str = Query(min_length=1, max_length=100),
        period: str = Query(min_length=7, max_length=7),
        report_id: str = Query(min_length=1, max_length=100),
        version: int = Query(ge=1),
        metric: str = Query(min_length=1, max_length=32),
        group_by: str = Query(default="account", max_length=16),
        group_key: str = Query(default="", max_length=512),
        offset: int = Query(default=0, ge=0, le=10_000_000),
        current=Depends(actor_dependency),
        reports=Depends(service),
    ):
        return reports.briefing(
            current,
            company_id=company_id,
            book_id=book_id,
            period=period,
            report_id=report_id,
            version=version,
            metric=metric,
            group_by=group_by,
            group_key=group_key,
            offset=offset,
        )

    @router.get("/fleet")
    def fleet_overview(
        book_id: str = Query(min_length=1, max_length=100),
        period: str = Query(min_length=7, max_length=7),
        current=Depends(actor_dependency),
        fleet=Depends(fleet),
        evidence_offset: int = Query(default=0, ge=0),
        evidence_version: str | None = Query(default=None, min_length=64, max_length=64),
    ):
        return fleet.overview(
            current,
            book_id,
            period,
            evidence_offset=evidence_offset,
            evidence_version=evidence_version,
        )

    @router.post("", status_code=201)
    def create(
        payload: ReportGenerate, current=Depends(actor_dependency), reports=Depends(service)
    ):
        return reports.create(current, payload.book_id, payload.period)

    @router.get("")
    def list_reports(
        book_id: str = Query(min_length=1, max_length=100),
        current=Depends(actor_dependency),
        reports=Depends(service),
    ):
        return {"reports": reports.list(current, book_id)}

    @router.post("/{report_id}/validate")
    def validate(report_id: str, current=Depends(actor_dependency), reports=Depends(service)):
        return reports.validate(current, report_id)

    @router.post("/{report_id}/review")
    def review(
        report_id: str,
        payload: ReportCommand,
        current=Depends(actor_dependency),
        reports=Depends(service),
    ):
        return reports.review(current, report_id, payload)

    @router.post("/{report_id}/publish")
    def publish(
        report_id: str,
        payload: ReportCommand,
        current=Depends(actor_dependency),
        reports=Depends(service),
    ):
        return reports.publish(current, report_id, payload)

    @router.get("/{report_id}/export.xlsx")
    def export_xlsx(
        report_id: str,
        current=Depends(actor_dependency),
        reports=Depends(service),
    ):
        content, filename = reports.export_xlsx(current, report_id)
        return Response(
            content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @router.post("/{report_id}/notes", status_code=201)
    def note(
        report_id: str,
        payload: ReportNote,
        current=Depends(actor_dependency),
        reports=Depends(service),
    ):
        return reports.add_note(current, report_id, payload)

    @router.post("/{report_id}/reconcile")
    def reconcile(
        report_id: str,
        payload: ReportReconcile,
        current=Depends(actor_dependency),
        reports=Depends(service),
    ):
        return reports.reconcile(current, report_id, payload)

    @router.post("/{report_id}/reconciliation-notes", status_code=201)
    def reconciliation_note(
        report_id: str,
        payload: ReportDifferenceNote,
        current=Depends(actor_dependency),
        reports=Depends(service),
    ):
        return reports.explain_difference(current, report_id, payload)

    @router.get("/{report_id}/reconciliation-notes")
    def reconciliation_notes(
        report_id: str,
        reference_sha256: str = Query(pattern=r"^[0-9a-f]{64}$"),
        current=Depends(actor_dependency),
        reports=Depends(service),
    ):
        return reports.reconciliation_notes(current, report_id, reference_sha256)

    return router
