"""HTTP routes for H4 management group consolidation workpapers."""

from fastapi import APIRouter, Depends, Query, Request

from .models import (
    AdjustmentCreate,
    GroupCreate,
    MappingCreate,
    PublishRequest,
    ReviewRequest,
    ScopeCreate,
    WorkpaperCreate,
)


def build_group_consolidation_router(actor_dependency):
    router = APIRouter(prefix="/api/group-consolidation", tags=["集团合并底稿"])

    def service(request: Request):
        return request.app.state.group_consolidation

    @router.get("/overview")
    def overview(
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.overview(actor)

    @router.post("/groups", status_code=201)
    def create_group(
        payload: GroupCreate,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.create_group(actor, payload)

    @router.get("/groups/{group_id}")
    def group_detail(
        group_id: str,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.get_group(actor, group_id)

    @router.post("/groups/{group_id}/scopes", status_code=201)
    def create_scope(
        group_id: str,
        payload: ScopeCreate,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.create_scope(actor, group_id, payload)

    @router.get("/groups/{group_id}/scopes")
    def list_scopes(
        group_id: str,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.list_scopes(actor, group_id)

    @router.post("/groups/{group_id}/adjustments", status_code=201)
    def create_adjustment(
        group_id: str,
        payload: AdjustmentCreate,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.create_adjustment(actor, group_id, payload)

    @router.get("/groups/{group_id}/adjustments")
    def list_adjustments(
        group_id: str,
        period: str | None = Query(default=None, min_length=7, max_length=7),
        status: str | None = Query(default=None),
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.list_adjustments(actor, group_id, period, status)

    @router.get("/adjustments/{adjustment_id}")
    def adjustment_detail(
        adjustment_id: str,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.get_adjustment(actor, adjustment_id)

    @router.post("/adjustments/{adjustment_id}/review")
    def review_adjustment(
        adjustment_id: str,
        payload: ReviewRequest,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.review_adjustment(actor, adjustment_id, payload)

    @router.post("/groups/{group_id}/workpapers", status_code=201)
    def create_workpaper(
        group_id: str,
        payload: WorkpaperCreate,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.create_workpaper(actor, group_id, payload)

    @router.get("/groups/{group_id}/workpapers")
    def list_workpapers(
        group_id: str,
        period: str | None = Query(default=None, min_length=7, max_length=7),
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.list_workpapers(actor, group_id, period)

    @router.get("/workpapers/{workpaper_id}")
    def workpaper_detail(
        workpaper_id: str,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.get_workpaper(actor, workpaper_id)

    @router.post("/workpapers/{workpaper_id}/review")
    def review_workpaper(
        workpaper_id: str,
        payload: ReviewRequest,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.review_workpaper(actor, workpaper_id, payload)

    @router.post("/workpapers/{workpaper_id}/publish")
    def publish_workpaper(
        workpaper_id: str,
        payload: PublishRequest,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.publish_workpaper(actor, workpaper_id, payload)

    @router.post("/workpapers/{workpaper_id}/export")
    def export_workpaper(
        workpaper_id: str,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.export_workpaper(actor, workpaper_id)

    @router.get("/workpapers/{workpaper_id}/summary")
    def workpaper_summary(
        workpaper_id: str,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.get_workpaper_summary(actor, workpaper_id)

    @router.get("/workpapers/{workpaper_id}/entities/{company_id}")
    def workpaper_entity_detail(
        workpaper_id: str,
        company_id: str,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.get_workpaper_entity(actor, workpaper_id, company_id)

    @router.get("/workpapers/{workpaper_id}/reports/{report_id}/original")
    def workpaper_report_original(
        workpaper_id: str,
        report_id: str,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.get_workpaper_report_original(actor, workpaper_id, report_id)

    @router.get("/workpapers/{workpaper_id}/vouchers/{voucher_id}/original")
    def workpaper_voucher_original(
        workpaper_id: str,
        voucher_id: str,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.get_workpaper_voucher_original(actor, workpaper_id, voucher_id)

    @router.get("/groups/{group_id}/events")
    def list_events(
        group_id: str,
        limit: int = Query(default=100, ge=1, le=500),
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.list_events(actor, group_id, limit)

    @router.post("/mappings", status_code=201)
    def create_mapping(
        payload: MappingCreate,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.create_mapping(actor, payload)

    @router.get("/mappings")
    def list_mappings(
        target_standard: str | None = Query(default=None),
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.list_mappings(actor, target_standard)

    @router.get("/mappings/{mapping_id}")
    def mapping_detail(
        mapping_id: str,
        actor=Depends(actor_dependency),
        consolidation=Depends(service),
    ):
        return consolidation.get_mapping(actor, mapping_id)

    return router
