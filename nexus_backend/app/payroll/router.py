"""HTTP routes for the H1 payroll and social-insurance engine.

Synthetic employee data only. Nothing here connects to a bank for
disbursement, files an individual-income-tax return, contacts an e-tax bureau
or approves/posts a voucher: write actions are explicit human registrations,
and voucher creation only yields a manual-voucher review request that follows
the existing independent-review path.
"""

from fastapi import APIRouter, Depends, Query, Request

from .models import (
    EmployeeCreate,
    ItemCreate,
    PaymentRegister,
    PolicyConfirm,
    PolicyCreate,
    RunGenerate,
    RunReview,
    VoucherLinkCreate,
)

BOOK_QUERY = Query(min_length=1, max_length=100)
PERIOD_QUERY = Query(default=None, max_length=7)


def build_payroll_router(actor_dependency):
    router = APIRouter(prefix="/api/payroll", tags=["H1 工资与社保"])

    def service(request: Request):
        return request.app.state.payroll

    # ---- catalog / overview --------------------------------------------
    @router.get("/catalog")
    def get_catalog(
        book_id: str = BOOK_QUERY,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.catalog(actor, book_id)

    @router.get("/overview")
    def get_overview(
        book_id: str = BOOK_QUERY,
        period: str | None = PERIOD_QUERY,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.overview(actor, book_id, period_value=period)

    @router.get("/inventory")
    def get_inventory(
        book_id: str = BOOK_QUERY,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        # 只读盘点：历史已入账合成工资记录只盘点、不改写；纠错走人工凭证路径。
        return payroll.inventory(actor, book_id)

    # ---- policies -------------------------------------------------------
    @router.get("/policies")
    def list_policies(
        book_id: str = BOOK_QUERY,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.list_policies(actor, book_id)

    @router.post("/policies", status_code=201)
    def create_policy(
        payload: PolicyCreate,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.create_policy(actor, payload)

    @router.post("/policies/{policy_id}/confirm")
    def confirm_policy(
        policy_id: str,
        payload: PolicyConfirm,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.confirm_policy(actor, policy_id, payload)

    # ---- wage item rules -------------------------------------------------
    @router.get("/items")
    def list_items(
        book_id: str = BOOK_QUERY,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.list_items(actor, book_id)

    @router.post("/items", status_code=201)
    def create_item(
        payload: ItemCreate,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.create_item(actor, payload)

    # ---- synthetic employees --------------------------------------------
    @router.get("/employees")
    def list_employees(
        book_id: str = BOOK_QUERY,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.list_employees(actor, book_id)

    @router.post("/employees", status_code=201)
    def create_employee(
        payload: EmployeeCreate,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.create_employee(actor, payload)

    # ---- runs -----------------------------------------------------------
    @router.get("/runs")
    def list_runs(
        book_id: str = BOOK_QUERY,
        period: str | None = PERIOD_QUERY,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.list_runs(actor, book_id, period_value=period)

    @router.post("/runs", status_code=201)
    def generate_run(
        payload: RunGenerate,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.generate_run(actor, payload)

    @router.get("/runs/{run_id}")
    def get_run(
        run_id: str,
        book_id: str = BOOK_QUERY,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.get_run(actor, run_id, book_id)

    @router.post("/runs/{run_id}/review")
    def review_run(
        run_id: str,
        payload: RunReview,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.review_run(actor, run_id, payload)

    @router.post("/runs/{run_id}/voucher-links", status_code=201)
    def create_voucher_link(
        run_id: str,
        payload: VoucherLinkCreate,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.create_voucher_link(actor, run_id, payload)

    # ---- manual payment registration ------------------------------------
    @router.get("/payments")
    def list_payments(
        book_id: str = BOOK_QUERY,
        period: str | None = PERIOD_QUERY,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.list_payments(actor, book_id, period_value=period)

    @router.post("/payments", status_code=201)
    def register_payment(
        payload: PaymentRegister,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.register_payment(actor, payload)

    # ---- voucher links / events (read only) ------------------------------
    @router.get("/voucher-links")
    def list_voucher_links(
        book_id: str = BOOK_QUERY,
        period: str | None = PERIOD_QUERY,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.list_voucher_links(actor, book_id, period_value=period)

    @router.get("/events")
    def list_events(
        book_id: str = BOOK_QUERY,
        actor=Depends(actor_dependency),
        payroll=Depends(service),
    ):
        return payroll.list_events(actor, book_id)

    return router
