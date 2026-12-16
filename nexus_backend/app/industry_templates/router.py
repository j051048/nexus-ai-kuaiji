from fastapi import APIRouter, Depends, Query, Request

from .models import (
    ApplicationAuthoritySwitch,
    ApplicationConfirm,
    ApplicationCreate,
    ApplicationPilotCheck,
    ApplicationPrepare,
    TemplatePackCreate,
    TemplatePackReview,
    TemplatePackSubmit,
)


def build_industry_template_router(actor_dependency):
    router = APIRouter(prefix="/api/industry-templates", tags=["G1行业模板包"])

    def service(request: Request):
        return request.app.state.industry_templates

    # ------------------------------------------------------------- packs
    @router.post("/packs", status_code=201)
    def create_pack(
        payload: TemplatePackCreate,
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.create_pack(current, payload)

    @router.post("/packs/{pack_id}/submit")
    def submit_pack(
        pack_id: str,
        payload: TemplatePackSubmit,
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.submit_pack(current, pack_id, payload)

    @router.post("/packs/{pack_id}/review")
    def review_pack(
        pack_id: str,
        payload: TemplatePackReview,
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.review_pack(current, pack_id, payload)

    @router.get("/packs")
    def list_packs(
        template_key: str | None = Query(None, max_length=60),
        status: str | None = Query(None, max_length=20),
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.list_packs(current, template_key=template_key, status=status)

    @router.get("/packs/{pack_id}")
    def get_pack(
        pack_id: str,
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.get_pack(current, pack_id)

    # -------------------------------------------------------- applications
    @router.post("/applications", status_code=201)
    def create_application(
        payload: ApplicationCreate,
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.create_application(current, payload)

    @router.get("/applications")
    def list_applications(
        book_id: str | None = Query(None, max_length=100),
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.list_applications(current, book_id=book_id)

    @router.get("/applications/{application_id}")
    def get_application(
        application_id: str,
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.get_application(current, application_id)

    @router.post("/applications/{application_id}/prepare")
    def prepare_application(
        application_id: str,
        payload: ApplicationPrepare,
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.prepare_application(current, application_id, payload)

    @router.post("/applications/{application_id}/confirm")
    def confirm_application(
        application_id: str,
        payload: ApplicationConfirm,
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.confirm_application(current, application_id, payload)

    @router.get("/applications/{application_id}/pilot-plan")
    def pilot_plan(
        application_id: str,
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.pilot_plan(current, application_id)

    @router.post("/applications/{application_id}/verify-pilot")
    def verify_pilot(
        application_id: str,
        payload: ApplicationPilotCheck,
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.verify_pilot(current, application_id, payload)

    @router.post("/applications/{application_id}/switch-authority")
    def switch_authority(
        application_id: str,
        payload: ApplicationAuthoritySwitch,
        current=Depends(actor_dependency),
        templates=Depends(service),
    ):
        return templates.switch_authority(current, application_id, payload)

    return router
