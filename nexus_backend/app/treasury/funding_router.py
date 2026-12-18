"""OPT02 资金策略、显式资金授权与付款来源 HTTP 入口。"""

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from .funding import FundingService


class FundingPolicySet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str = Field(pattern="^(legacy|explicit)$")
    reason: str = Field(min_length=3, max_length=1000)


class FundingAuthorizationGrant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auth_role: str = Field(pattern="^(payment_maker|payment_approver)$")
    reason: str = Field(min_length=3, max_length=1000)


class FundingAuthorizationRevoke(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=1000)


class FundingSourceReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str = Field(pattern="^(payable|closed)$")
    reason: str = Field(min_length=3, max_length=1000)


class FundingSettlement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(pattern="^(paid|refund)$")
    amount_cents: StrictInt
    request_key: str = Field(min_length=1, max_length=200)
    receipt_key: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=500)


def build_funding_router(actor_dependency):
    router = APIRouter(prefix="/api/treasury/funding", tags=["OPT02付款来源与资金授权"])

    def service(request: Request) -> FundingService:
        return request.app.state.funding

    @router.get("/policy")
    def get_policy(
        book_id: str = Query(min_length=1, max_length=100),
        current=Depends(actor_dependency),
        funding: FundingService = Depends(service),
    ):
        return funding.get_policy(current, book_id)

    @router.put("/policy/{book_id}")
    def set_policy(
        book_id: str,
        body: FundingPolicySet,
        current=Depends(actor_dependency),
        funding: FundingService = Depends(service),
    ):
        return funding.set_policy(current, book_id, mode=body.mode, reason=body.reason)

    @router.get("/authorizations")
    def list_authorizations(
        book_id: str = Query(min_length=1, max_length=100),
        current=Depends(actor_dependency),
        funding: FundingService = Depends(service),
    ):
        return funding.list_authorizations(current, book_id)

    @router.put("/authorizations/{user_id}")
    def grant_authorization(
        user_id: str,
        body: FundingAuthorizationGrant,
        book_id: str = Query(min_length=1, max_length=100),
        current=Depends(actor_dependency),
        funding: FundingService = Depends(service),
    ):
        return funding.grant_authorization(
            current, book_id, user_id, auth_role=body.auth_role, reason=body.reason
        )

    @router.post("/authorizations/{auth_id}/revoke")
    def revoke_authorization(
        auth_id: str,
        body: FundingAuthorizationRevoke,
        book_id: str = Query(min_length=1, max_length=100),
        current=Depends(actor_dependency),
        funding: FundingService = Depends(service),
    ):
        return funding.revoke_authorization(current, book_id, auth_id, reason=body.reason)

    @router.get("/sources")
    def list_sources(
        book_id: str = Query(min_length=1, max_length=100),
        source_status: str | None = Query(default=None, max_length=32),
        settlement_status: str | None = Query(default=None, max_length=32),
        limit: int = Query(default=100, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        current=Depends(actor_dependency),
        funding: FundingService = Depends(service),
    ):
        return funding.list_sources(
            current,
            book_id,
            source_status=source_status,
            settlement_status=settlement_status,
            limit=limit,
            offset=offset,
        )

    @router.post("/sources/{source_id}/review")
    def review_source(
        source_id: str,
        body: FundingSourceReview,
        book_id: str = Query(min_length=1, max_length=100),
        current=Depends(actor_dependency),
        funding: FundingService = Depends(service),
    ):
        return funding.review_source(
            current, book_id, source_id, action=body.action, reason=body.reason
        )

    @router.post("/sources/{source_id}/settlement")
    def record_settlement(
        source_id: str,
        body: FundingSettlement,
        book_id: str = Query(min_length=1, max_length=100),
        current=Depends(actor_dependency),
        funding: FundingService = Depends(service),
    ):
        return funding.record_settlement(
            current,
            book_id,
            source_id,
            kind=body.kind,
            amount_cents=body.amount_cents,
            request_key=body.request_key,
            receipt_key=body.receipt_key,
            note=body.note,
        )

    @router.get("/impact")
    def impact(
        company_id: str | None = Query(default=None, max_length=100),
        book_id: str | None = Query(default=None, max_length=100),
        current=Depends(actor_dependency),
        funding: FundingService = Depends(service),
    ):
        return funding.impact(current, company_id=company_id, book_id=book_id)

    return router
