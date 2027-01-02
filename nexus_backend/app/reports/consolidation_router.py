"""HTTP surface for the group management consolidation worksheet (Batch 10-1.2)."""

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field, StrictBool, StrictInt

from ..accounting.models import InputModel


class PartyWrite(InputModel):
    company_id: str = Field(min_length=1, max_length=100)
    party_key: str = Field(min_length=2, max_length=120)
    party_name: str = Field(min_length=1, max_length=120)
    counterparty_company_id: str = Field(min_length=1, max_length=100)
    status: Literal["active", "inactive"] = "active"


class EliminationWrite(InputModel):
    company_id: str = Field(min_length=1, max_length=100)
    counterparty_company_id: str = Field(min_length=1, max_length=100)
    period: str = Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")
    kind: Literal[
        "internal_receivable",
        "internal_payable",
        "internal_revenue",
        "internal_cost",
        "internal_funding",
    ]
    amount_cents: StrictInt = Field(gt=0, le=10**15)
    note: str = Field(default="", max_length=500)


class EliminationReview(InputModel):
    approve: StrictBool
    note: str = Field(default="", max_length=500)


class CounterpartyLink(InputModel):
    company_id: str = Field(min_length=1, max_length=100)
    counterparty_company_id: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=64)


class MatchedElimination(InputModel):
    period: str = Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")
    company_id: str = Field(min_length=1, max_length=100)
    counterparty_company_id: str = Field(min_length=1, max_length=100)
    match_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class AllocationItem(InputModel):
    company_id: str = Field(min_length=1, max_length=100)
    weight: StrictInt = Field(gt=0, le=10**9)


class AllocationPreview(InputModel):
    source_company_id: str = Field(min_length=1, max_length=100)
    period: str = Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")
    amount_cents: StrictInt = Field(gt=0, le=10**15)
    items: list[AllocationItem] = Field(min_length=1, max_length=50)


class AllocationSend(AllocationPreview):
    envelope_id: str = Field(min_length=1, max_length=100)
    previous: str = Field(default="", pattern="^(?:[a-f0-9]{64})?$")


class AllocationAnswer(InputModel):
    envelope_id: str = Field(min_length=1, max_length=100)
    source_company_id: str = Field(min_length=1, max_length=100)
    period: str = Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")
    target: str = Field(min_length=1, max_length=100)
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")
    agree: StrictBool
    note: str = Field(min_length=3, max_length=150)


def _company_ids(value: str):
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def build_consolidation_router(actor_dependency):
    router = APIRouter(prefix="/api/consolidation", tags=["集团管理合并试算"])

    def service(request: Request):
        return request.app.state.consolidation

    @router.get("/parties")
    def parties(
        company_id: str = Query(min_length=1, max_length=100),
        current=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.parties(current, company_id)

    @router.put("/parties")
    def save_party(
        payload: PartyWrite,
        current=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.save_party(
            current,
            payload.company_id,
            payload.party_key,
            payload.party_name,
            payload.counterparty_company_id,
            payload.status,
        )

    @router.get("/worksheet")
    def worksheet(
        period: str = Query(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$"),
        company_ids: str = Query(min_length=1, max_length=4000),
        current=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.worksheet(current, period, _company_ids(company_ids))

    @router.get("/eliminations")
    def eliminations(
        period: str = Query(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$"),
        company_ids: str = Query(min_length=1, max_length=4000),
        current=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.eliminations(current, period, _company_ids(company_ids))

    @router.post("/map-counterparty")
    def link(
        payload: CounterpartyLink, current=Depends(actor_dependency), consolidation=Depends(service)
    ):
        return consolidation.map_counterparty(
            current, payload.company_id, payload.counterparty_company_id, payload.code
        )

    @router.post("/allocation-preview")
    def preview(
        payload: AllocationPreview,
        current=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.allocation_preview(
            current,
            payload.period,
            payload.source_company_id,
            payload.amount_cents,
            [(row.company_id, row.weight) for row in payload.items],
        )

    @router.get("/expense-shares")
    def shares(
        period: str,
        source_company_id: str,
        current=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return {"items": consolidation.allocation_sheets(current, period, source_company_id)}

    @router.post("/expense-shares")
    def send(
        payload: AllocationSend, current=Depends(actor_dependency), consolidation=Depends(service)
    ):
        return consolidation.send_allocation(
            current,
            payload.period,
            payload.source_company_id,
            payload.envelope_id,
            [(r.company_id, r.weight) for r in payload.items],
            payload.amount_cents,
            payload.previous,
        )

    @router.post("/expense-shares/answer")
    def answer(
        payload: AllocationAnswer, current=Depends(actor_dependency), consolidation=Depends(service)
    ):
        return consolidation.answer_allocation(
            current,
            payload.period,
            payload.source_company_id,
            payload.envelope_id,
            payload.target,
            payload.fingerprint,
            payload.agree,
            payload.note,
        )

    @router.post("/matched-eliminations")
    def propose(
        payload: MatchedElimination,
        current=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.propose_match(
            current,
            payload.period,
            payload.company_id,
            payload.counterparty_company_id,
            payload.match_id,
        )

    @router.post("/eliminations")
    def create_elimination(
        payload: EliminationWrite,
        current=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.create_elimination(
            current,
            payload.company_id,
            payload.counterparty_company_id,
            payload.period,
            payload.kind,
            payload.amount_cents,
            payload.note,
        )

    @router.post("/eliminations/{elimination_id}/review")
    def review_elimination(
        elimination_id: str,
        payload: EliminationReview,
        current=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.review_elimination(
            current, elimination_id, payload.approve, payload.note
        )

    return router
