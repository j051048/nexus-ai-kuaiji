"""HTTP routes for the F3 agent evaluation, QA sampling and operations module."""

from fastapi import APIRouter, Depends, Query, Request

from .models import (
    EvalRunCreate,
    EvalSetCreate,
    EvalVersionCreate,
    QualityBatchCreate,
    QualityReportCreate,
    SampleReviewRequest,
)


def build_agent_eval_router(actor_dependency):
    router = APIRouter(prefix="/api/agent-eval", tags=["Agent 评测、质检与运营"])

    def service(request: Request):
        return request.app.state.agent_eval

    # Evaluation sets and versions -------------------------------------------
    @router.get("/sets")
    def list_sets(
        book_id: str,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100000),
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.list_eval_sets(
            actor, book_id, limit=limit, offset=offset
        )

    @router.post("/sets")
    def create_set(
        payload: EvalSetCreate,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.create_eval_set(actor, payload)

    @router.get("/sets/{set_id}")
    def get_set(
        set_id: str,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.get_eval_set(actor, set_id)

    @router.post("/sets/{set_id}/versions")
    def create_version(
        set_id: str,
        payload: EvalVersionCreate,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.create_eval_version(actor, set_id, payload)

    # Deterministic evaluation runs ------------------------------------------
    @router.post("/runs")
    def create_run(
        payload: EvalRunCreate,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.create_eval_run(actor, payload)

    @router.get("/runs")
    def list_runs(
        book_id: str,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100000),
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.list_eval_runs(
            actor, book_id, limit=limit, offset=offset
        )

    @router.get("/runs/{run_id}")
    def get_run(
        run_id: str,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.get_eval_run(actor, run_id)

    @router.get("/runs/{run_id}/replay")
    def replay_run(
        run_id: str,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.replay_run(actor, run_id)

    # Sampling QA ------------------------------------------------------------
    @router.post("/quality/batches")
    def create_batch(
        payload: QualityBatchCreate,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.create_quality_batch(actor, payload)

    @router.get("/quality/batches")
    def list_batches(
        book_id: str,
        period: str | None = Query(default=None, pattern=r"^20\d{2}-(?:0[1-9]|1[0-2])$"),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100000),
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.list_quality_batches(
            actor, book_id, period=period, limit=limit, offset=offset
        )

    @router.get("/quality/batches/{batch_id}")
    def get_batch(
        batch_id: str,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.get_quality_batch(actor, batch_id)

    @router.post("/quality/samples/{sample_id}/review")
    def review_sample(
        sample_id: str,
        payload: SampleReviewRequest,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.review_quality_sample(actor, sample_id, payload)

    # Monthly quality reports ------------------------------------------------
    @router.post("/quality/reports")
    def generate_report(
        payload: QualityReportCreate,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.generate_quality_report(actor, payload)

    @router.get("/quality/reports")
    def list_reports(
        book_id: str,
        period: str | None = Query(default=None, pattern=r"^20\d{2}-(?:0[1-9]|1[0-2])$"),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100000),
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.list_quality_reports(
            actor, book_id, period=period, limit=limit, offset=offset
        )

    @router.get("/quality/reports/{report_id}")
    def get_report(
        report_id: str,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.get_quality_report(actor, report_id)

    # Fact-only operations dashboard -----------------------------------------
    @router.get("/operations")
    def operations(
        book_id: str,
        actor=Depends(actor_dependency),
        agent_eval=Depends(service),
    ):
        return agent_eval.ops_dashboard(actor, book_id)

    return router
