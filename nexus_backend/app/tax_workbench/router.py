"""HTTP routes for the E1 tax workbench.

Nothing in this module contacts an e-tax bureau, calls a model or fabricates
receipts: templates, basis versions and return drafts are versioned local
records; receipts are only registered/imported from human-supplied evidence.
"""

from fastapi import APIRouter, Depends, Query, Request

from .models import (
    BasisClose,
    BasisCreate,
    FundVerify,
    ReceiptImport,
    ReceiptRegister,
    ReceiptVerify,
    ReturnConfirm,
    ReturnGenerate,
    TemplateCreate,
    VarianceRecompute,
)


def build_tax_workbench_router(actor_dependency):
    router = APIRouter(prefix="/api/tax-workbench", tags=["E1 税务工作台"])

    def workbench(request: Request):
        return request.app.state.tax_workbench

    # ---- catalog / overview --------------------------------------------
    @router.get("/catalog")
    def get_catalog(
        book_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.catalog(actor, book_id)

    @router.get("/overview")
    def get_overview(
        book_id: str = Query(min_length=1, max_length=100),
        period: str | None = Query(default=None, max_length=7),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.overview(actor, book_id, period_value=period)

    # ---- templates ------------------------------------------------------
    @router.get("/templates")
    def list_templates(
        book_id: str = Query(min_length=1, max_length=100),
        tax_kind: str | None = Query(default=None, max_length=20),
        template_key: str | None = Query(default=None, max_length=60),
        period: str | None = Query(default=None, max_length=7),
        effective_only: bool = Query(default=False),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.list_templates(
            actor,
            book_id,
            tax_kind=tax_kind,
            template_key=template_key,
            period_value=period,
            effective_only=effective_only,
        )

    @router.post("/templates", status_code=201)
    def create_template(
        payload: TemplateCreate,
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.create_template(actor, payload.model_dump())

    @router.get("/templates/{template_id}")
    def get_template(
        template_id: str,
        book_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.get_template(actor, book_id, template_id)

    # ---- filing basis ---------------------------------------------------
    @router.get("/bases")
    def list_bases(
        book_id: str = Query(min_length=1, max_length=100),
        tax_kind: str | None = Query(default=None, max_length=20),
        status: str | None = Query(default=None, max_length=20),
        period: str | None = Query(default=None, max_length=7),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.list_bases(
            actor,
            book_id,
            tax_kind=tax_kind,
            status=status,
            period_value=period,
        )

    @router.post("/bases", status_code=201)
    def create_basis(
        payload: BasisCreate,
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.create_basis(actor, payload.model_dump())

    @router.get("/bases/{basis_id}")
    def get_basis(
        basis_id: str,
        book_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.get_basis(actor, book_id, basis_id)

    @router.post("/bases/{basis_id}/close")
    def close_basis(
        basis_id: str,
        payload: BasisClose,
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.close_basis(actor, basis_id, payload.model_dump())

    # ---- return drafts --------------------------------------------------
    @router.get("/returns")
    def list_returns(
        book_id: str = Query(min_length=1, max_length=100),
        period: str | None = Query(default=None, max_length=7),
        tax_kind: str | None = Query(default=None, max_length=20),
        status: str | None = Query(default=None, max_length=20),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.list_returns(
            actor, book_id, period_value=period, tax_kind=tax_kind, status=status
        )

    @router.post("/returns", status_code=201)
    def generate_return(
        payload: ReturnGenerate,
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.generate_return(actor, payload.model_dump())

    @router.get("/returns/{return_id}")
    def get_return(
        return_id: str,
        book_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.get_return(actor, book_id, return_id)

    @router.post("/returns/{return_id}/confirm")
    def confirm_return(
        return_id: str,
        payload: ReturnConfirm,
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.confirm_return(actor, return_id, payload.model_dump())

    # ---- receipts -------------------------------------------------------
    @router.post("/receipts", status_code=201)
    def register_receipt(
        payload: ReceiptRegister,
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.register_receipt(actor, payload.model_dump())

    @router.post("/receipts/import")
    def import_receipts(
        payload: ReceiptImport,
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.import_receipts(actor, payload.model_dump())

    @router.get("/receipts")
    def list_receipts(
        book_id: str = Query(min_length=1, max_length=100),
        return_id: str | None = Query(default=None, max_length=100),
        period: str | None = Query(default=None, max_length=7),
        tax_kind: str | None = Query(default=None, max_length=20),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.list_receipts(
            actor, book_id, return_id=return_id, period_value=period, tax_kind=tax_kind
        )

    @router.get("/receipt-batches")
    def list_import_batches(
        book_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.list_import_batches(actor, book_id)

    # ---- variance recompute ---------------------------------------------
    @router.post("/variances", status_code=201)
    def recompute_variance(
        payload: VarianceRecompute,
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.recompute_variance(actor, payload.model_dump())

    @router.get("/variances")
    def list_variances(
        book_id: str = Query(min_length=1, max_length=100),
        period: str | None = Query(default=None, max_length=7),
        tax_kind: str | None = Query(default=None, max_length=20),
        return_id: str | None = Query(default=None, max_length=100),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.list_variances(
            actor, book_id, period_value=period, tax_kind=tax_kind, return_id=return_id
        )

    @router.get("/variances/{variance_id}")
    def get_variance(
        variance_id: str,
        book_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.get_variance(actor, book_id, variance_id)

    # ---- OPT08: external tax facts & verification ------------------------
    @router.get("/facts")
    def get_tax_facts(
        book_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.get_facts(actor, book_id)

    @router.post("/receipts/verify")
    def verify_receipt(
        payload: ReceiptVerify,
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.verify_receipt(actor, payload.model_dump())

    @router.post("/receipts/verify-fund")
    def verify_fund(
        payload: FundVerify,
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.verify_fund(actor, payload.model_dump())

    @router.get("/fund-source-lines")
    def fund_source_lines(
        book_id: str = Query(min_length=1, max_length=100),
        receipt_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        service=Depends(workbench),
    ):
        return service.fund_source_lines(actor, book_id, receipt_id)

    return router
