"""HTTP routes for the L2 automation tasks (C7/C8)."""

from fastapi import APIRouter, Depends, Query, Request

from .models import (
    SUGGESTION_STATUS_LITERAL,
    TASK_TYPE_LITERAL,
    BankMatchRequest,
    DocumentClassificationRequest,
    InvoiceVoucherRequest,
    SettingsUpdate,
    SuggestionConfirm,
    SuggestionReject,
)


def build_automation_router(actor_dependency):
    router = APIRouter(prefix="/api/automation", tags=["L2 自动化任务"])

    def service(request: Request):
        return request.app.state.automation

    @router.get("/followups")
    def followups(
        book_id: str,
        source_id: str | None = None,
        group: str | None = None,
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.followups(actor, book_id, source_id=source_id, group=group)

    @router.get("/overview")
    def overview(
        book_id: str,
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return {
            "book_id": book_id,
            "settings": automation.settings(actor, book_id),
            "evaluation": automation.evaluation(actor, book_id),
        }

    @router.get("/settings")
    def get_settings(
        book_id: str,
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.settings(actor, book_id)

    @router.put("/settings")
    def put_settings(
        payload: SettingsUpdate,
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.update_settings(actor, payload)

    @router.post("/tasks/document-classification/runs")
    def run_document_classification(
        payload: DocumentClassificationRequest,
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.run_document_classification(actor, payload)

    @router.post("/tasks/bank-match/runs")
    def run_bank_match(
        payload: BankMatchRequest,
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.run_bank_match(actor, payload)

    @router.post("/tasks/invoice-voucher/runs")
    def run_invoice_voucher(
        payload: InvoiceVoucherRequest,
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.run_invoice_voucher(actor, payload)

    @router.get("/runs")
    def list_runs(
        book_id: str,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100000),
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.list_runs(actor, book_id, limit=limit, offset=offset)

    @router.get("/suggestions")
    def list_suggestions(
        book_id: str,
        task_type: TASK_TYPE_LITERAL | None = None,
        status: SUGGESTION_STATUS_LITERAL | None = None,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100000),
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.list_suggestions(
            actor,
            book_id,
            task_type=task_type,
            status=status,
            limit=limit,
            offset=offset,
        )

    @router.get("/suggestions/{suggestion_id}")
    def get_suggestion(
        suggestion_id: str,
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.get_suggestion(actor, suggestion_id)

    @router.post("/suggestions/{suggestion_id}/confirm")
    def confirm_suggestion(
        suggestion_id: str,
        payload: SuggestionConfirm,
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.confirm(actor, suggestion_id, payload)

    @router.post("/suggestions/{suggestion_id}/reject")
    def reject_suggestion(
        suggestion_id: str,
        payload: SuggestionReject,
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.reject(actor, suggestion_id, payload)

    @router.get("/evaluation")
    def evaluation(
        book_id: str,
        actor=Depends(actor_dependency),
        automation=Depends(service),
    ):
        return automation.evaluation(actor, book_id)

    return router
