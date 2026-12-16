"""HTTP routes for the E4 versioned tax policy library and deterministic Q&A.

Nothing in this module contacts an e-tax bureau, calls a model or computes any
tax amount: the routes only read/write the approved policy library and return
cited, deterministic answers or explicit refusals.
"""

from fastapi import APIRouter, Depends, Query, Request

from .models import (
    QA_BOUNDARY_NOTE,
    PolicyEntryCreate,
    PolicyEntryRetire,
    PolicyQaRequest,
)


def build_tax_policy_router(actor_dependency):
    router = APIRouter(prefix="/api/tax-policy", tags=["E4 税务政策库与确定性问答"])

    def library(request: Request):
        return request.app.state.tax_policy

    def qa(request: Request):
        return request.app.state.tax_policy_qa

    @router.get("/entries")
    def list_entries(
        book_id: str = Query(min_length=1, max_length=100),
        kind: str | None = Query(default=None, max_length=40),
        code: str | None = Query(default=None, max_length=40),
        status: str | None = Query(default=None, max_length=20),
        period: str | None = Query(default=None, max_length=7),
        actor=Depends(actor_dependency),
        policy=Depends(library),
    ):
        return policy.list_entries(
            actor, book_id, kind=kind, code=code, status=status, period_value=period
        )

    @router.post("/entries", status_code=201)
    def create_entry(
        payload: PolicyEntryCreate,
        actor=Depends(actor_dependency),
        policy=Depends(library),
    ):
        return policy.create_entry(actor, payload.model_dump())

    @router.get("/entries/{entry_id}")
    def entry_detail(
        entry_id: str,
        book_id: str = Query(min_length=1, max_length=100),
        period: str | None = Query(default=None, max_length=7),
        actor=Depends(actor_dependency),
        policy=Depends(library),
    ):
        detail = policy.get_entry(actor, book_id, entry_id)
        if period is not None:
            from .library import period as validated_period
            from .library import status_at

            # Recompute the as-of status for the requested period without changing
            # the stored lifecycle labels.
            as_of = validated_period(period)
            detail["effective_as_of"] = status_at(detail, as_of)
            detail["as_of"] = as_of
        return detail

    @router.get("/entries/{entry_id}/references")
    def entry_references(
        entry_id: str,
        book_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        policy=Depends(library),
    ):
        return policy.references(actor, book_id, entry_id)

    @router.post("/entries/{entry_id}/retire")
    def retire_entry(
        entry_id: str,
        payload: PolicyEntryRetire,
        actor=Depends(actor_dependency),
        policy=Depends(library),
    ):
        return policy.retire_entry(actor, payload.model_dump(), entry_id)

    @router.post("/qa")
    def answer_question(
        payload: PolicyQaRequest,
        actor=Depends(actor_dependency),
        service=Depends(qa),
    ):
        result = service.answer(actor, payload.model_dump())
        result["boundary"] = QA_BOUNDARY_NOTE
        return result

    return router
