"""HTTP routes for the E6 stamp duty closed loop.

Read-only queries and explicit human write actions only. Nothing here contacts
an e-tax bureau, files a return, pays tax, fabricates a receipt, approves or
posts a voucher; all amounts come from the deterministic tax engine.
"""

from fastapi import APIRouter, Depends, Query, Request

from .models import (
    ContractCreate,
    ContractVoid,
    MappingCreate,
    ReconciliationCreate,
    RecordRegister,
    RunGenerate,
    RunReview,
    VoucherLinkCreate,
)

BOOK_QUERY = Query(min_length=1, max_length=100)
PERIOD_QUERY = Query(default=None, max_length=7)


def build_stamp_duty_router(actor_dependency):
    router = APIRouter(prefix="/api/stamp-duty", tags=["E6 印花税闭环"])

    def service(request: Request):
        return request.app.state.stamp_duty

    # ---- catalog / overview --------------------------------------------
    @router.get("/catalog")
    def get_catalog(
        book_id: str = BOOK_QUERY,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.catalog(actor, book_id)

    @router.get("/overview")
    def get_overview(
        book_id: str = BOOK_QUERY,
        period: str | None = PERIOD_QUERY,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.overview(actor, book_id, period_value=period)

    # ---- contract type / tax item mappings ------------------------------
    @router.get("/mappings")
    def list_mappings(
        book_id: str = BOOK_QUERY,
        contract_type: str | None = Query(default=None, max_length=40),
        status: str | None = Query(default=None, max_length=20),
        period: str | None = PERIOD_QUERY,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.list_mappings(
            actor,
            book_id,
            contract_type=contract_type,
            status=status,
            period_value=period,
        )

    @router.get("/mappings/options")
    def mapping_options(
        book_id: str = BOOK_QUERY,
        period: str | None = PERIOD_QUERY,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.mapping_options(actor, book_id, period_value=period)

    @router.post("/mappings", status_code=201)
    def create_mapping(
        payload: MappingCreate,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.create_mapping(actor, payload)

    # ---- contract ledger ------------------------------------------------
    @router.get("/contracts")
    def list_contracts(
        book_id: str = BOOK_QUERY,
        status: str | None = Query(default=None, max_length=20),
        contract_type: str | None = Query(default=None, max_length=40),
        period: str | None = PERIOD_QUERY,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.list_contracts(
            actor,
            book_id,
            period_value=period,
            status=status,
            contract_type=contract_type,
        )

    @router.post("/contracts", status_code=201)
    def create_contract(
        payload: ContractCreate,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.create_contract(actor, payload)

    @router.post("/contracts/{contract_id}/void")
    def void_contract(
        contract_id: str,
        payload: ContractVoid,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.void_contract(actor, contract_id, payload)

    # ---- accrual runs ---------------------------------------------------
    @router.get("/runs")
    def list_runs(
        book_id: str = BOOK_QUERY,
        period: str | None = PERIOD_QUERY,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.list_runs(actor, book_id, period_value=period)

    @router.post("/runs", status_code=201)
    def generate_run(
        payload: RunGenerate,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.generate_run(actor, payload)

    @router.get("/runs/{run_id}")
    def get_run(
        run_id: str,
        book_id: str = BOOK_QUERY,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.get_run(actor, book_id, run_id)

    @router.post("/runs/{run_id}/review")
    def review_run(
        run_id: str,
        payload: RunReview,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.review_run(actor, run_id, payload)

    @router.post("/runs/{run_id}/records", status_code=201)
    def register_record(
        run_id: str,
        payload: RecordRegister,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.register_record(actor, run_id, payload)

    @router.get("/records")
    def list_records(
        book_id: str = BOOK_QUERY,
        period: str | None = PERIOD_QUERY,
        run_id: str | None = Query(default=None, max_length=100),
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.list_records(
            actor, book_id, period_value=period, run_id=run_id
        )

    # ---- reconciliation -------------------------------------------------
    @router.get("/reconciliations")
    def list_reconciliations(
        book_id: str = BOOK_QUERY,
        period: str | None = PERIOD_QUERY,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.list_reconciliations(actor, book_id, period_value=period)

    @router.post("/reconciliations", status_code=201)
    def create_reconciliation(
        payload: ReconciliationCreate,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.create_reconciliation(actor, payload)

    # ---- accrual voucher (manual review request only) -------------------
    @router.post("/runs/{run_id}/voucher-link", status_code=201)
    def create_voucher_link(
        run_id: str,
        payload: VoucherLinkCreate,
        actor=Depends(actor_dependency),
        stamp=Depends(service),
    ):
        return stamp.create_voucher_link(actor, run_id, payload)

    return router
