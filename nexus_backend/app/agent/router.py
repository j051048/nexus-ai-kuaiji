"""HTTP routes for the F1/F2 agent orchestrator."""

from fastapi import APIRouter, Depends, Query, Request

from .models import (
    ActionConfirm,
    ActionPreview,
    AgentRunCreate,
    FindingReviewRequest,
    RunTakeoverRequest,
)


def build_agent_router(actor_dependency):
    router = APIRouter(prefix="/api/agent", tags=["Agent 编排与工具"])

    def service(request: Request):
        return request.app.state.agent

    @router.get("/tools")
    def tools(
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.list_tools()

    @router.get("/overview")
    def overview(
        book_id: str,
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.overview(actor, book_id)

    @router.post("/runs")
    def create_run(
        payload: AgentRunCreate,
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.run(actor, payload)

    @router.get("/runs")
    def list_runs(
        book_id: str,
        request_key: str | None = Query(default=None, min_length=8, max_length=120),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100000),
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.list_runs(actor, book_id, limit=limit, offset=offset, request_key=request_key)

    @router.get("/runs/{run_id}")
    def get_run(
        run_id: str,
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.get_run(actor, run_id)

    @router.post("/runs/{run_id}/takeover")
    def takeover_run(
        run_id: str,
        payload: RunTakeoverRequest,
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.takeover_run(actor, run_id, payload)

    @router.get("/findings")
    def list_findings(
        book_id: str,
        status: str | None = None,
        task_type: str | None = None,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100000),
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.list_findings(
            actor,
            book_id,
            status=status,
            task_type=task_type,
            limit=limit,
            offset=offset,
        )

    @router.get("/findings/{finding_id}")
    def get_finding(
        finding_id: str,
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.get_finding(actor, finding_id)

    @router.post("/findings/{finding_id}/actions/preview")
    def preview_action(
        finding_id: str,
        payload: ActionPreview | None = None,
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.preview_action(actor, finding_id, payload)

    @router.post("/findings/{finding_id}/review")
    def review_finding(
        finding_id: str,
        payload: FindingReviewRequest,
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.review_finding(actor, finding_id, payload)

    @router.get("/actions/{action_id}")
    def get_action(
        action_id: str,
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.get_action(actor, action_id)

    @router.post("/actions/{action_id}/confirm")
    def confirm_action(
        action_id: str,
        payload: ActionConfirm,
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.confirm_action(actor, action_id, payload)

    @router.get("/evaluation")
    def evaluation(
        book_id: str,
        actor=Depends(actor_dependency),
        agent=Depends(service),
    ):
        return agent.evaluation(actor, book_id)

    return router
