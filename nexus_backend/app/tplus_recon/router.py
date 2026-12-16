"""HTTP routes for D5 T+ vs our books dual-run reconciliation."""

from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from .models import (
    Frequency,
    ReconRunCreate,
    ReconSignoffRequest,
    ReconTaskCreate,
    SourceType,
    TaskStatus,
)


def build_tplus_recon_router(actor_dependency):
    router = APIRouter(prefix="/api/tplus-recon", tags=["T+ 双轨对账"])

    def service(request: Request):
        return request.app.state.tplus_recon

    @router.get("/overview")
    def overview(
        book_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        recon=Depends(service),
    ):
        return recon.overview(actor, book_id)

    @router.get("/tasks")
    def list_tasks(
        book_id: str = Query(min_length=1, max_length=100),
        frequency: Frequency | None = None,
        source_type: SourceType | None = None,
        status: TaskStatus | None = None,
        limit: int = 50,
        offset: int = 0,
        actor=Depends(actor_dependency),
        recon=Depends(service),
    ):
        return recon.list_tasks(
            actor, book_id, frequency, source_type, status, limit, offset
        )

    @router.post("/tasks", status_code=201)
    def create_task(
        payload: ReconTaskCreate,
        actor=Depends(actor_dependency),
        recon=Depends(service),
    ):
        return recon.create_task(actor, payload)

    @router.get("/tasks/{task_id}")
    def task_detail(
        task_id: str,
        actor=Depends(actor_dependency),
        recon=Depends(service),
    ):
        return recon.get_task(actor, task_id)

    @router.get("/tasks/{task_id}/runs")
    def list_runs(
        task_id: str,
        limit: int = 20,
        offset: int = 0,
        actor=Depends(actor_dependency),
        recon=Depends(service),
    ):
        return recon.list_runs(actor, task_id, limit, offset)

    @router.post("/tasks/{task_id}/runs", status_code=201)
    def create_run(
        task_id: str,
        payload: ReconRunCreate,
        actor=Depends(actor_dependency),
        recon=Depends(service),
    ):
        return recon.create_run(actor, task_id, payload)

    @router.get("/runs/{run_id}")
    def run_detail(
        run_id: str,
        actor=Depends(actor_dependency),
        recon=Depends(service),
    ):
        return recon.get_run(actor, run_id)

    @router.get("/runs/{run_id}/differences.csv")
    def run_differences_csv(
        run_id: str,
        actor=Depends(actor_dependency),
        recon=Depends(service),
    ):
        value = recon.differences_csv(actor, run_id)
        return Response(
            value["content"],
            media_type=value["media_type"],
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(value["filename"]),
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.post("/runs/{run_id}/signoff")
    def signoff_run(
        run_id: str,
        payload: ReconSignoffRequest,
        actor=Depends(actor_dependency),
        recon=Depends(service),
    ):
        return recon.signoff(actor, run_id, payload)

    return router
