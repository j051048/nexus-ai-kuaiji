"""HTTP routes for the connector foundation and template channels (C1)."""

from fastapi import APIRouter, Depends, Query, Request

from ..accounting.domain import AccountingError
from .adapters import adapter_contract
from .income import Income, PrepareIncome
from .models import (
    ERROR_STATES,
    IMPORT_STATES,
    BankWriteoffConfirm,
    Channel,
    ChannelUpdate,
    ErrorResolve,
    ErrorRetry,
    ErrorTakeover,
    ImportCreate,
    TemplateCreate,
)

CHANNEL_NAMES = tuple(Channel.__args__)
IMPORT_STATE_NAMES = tuple(IMPORT_STATES)
ERROR_STATE_NAMES = tuple(ERROR_STATES)


def build_connectors_router(actor_dependency):
    router = APIRouter(prefix="/api/connectors", tags=["连接器底座"])

    def service(request: Request):
        return request.app.state.connectors

    @router.get("/adapters")
    def adapters(actor=Depends(actor_dependency)):
        return {"adapters": adapter_contract(), "connectivity": "template_registration_only"}

    @router.get("/overview")
    def overview(
        company_id: str,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.overview(actor, company_id)

    @router.get("/channels")
    def channels(
        company_id: str,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.list_channels(actor, company_id)

    @router.put("/channels/{channel}")
    def update_channel(
        channel: Channel,
        payload: ChannelUpdate,
        company_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.update_channel(actor, company_id, channel, payload)

    @router.get("/templates")
    def templates(
        company_id: str,
        channel: Channel | None = None,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.list_templates(actor, company_id, channel)

    @router.post("/templates", status_code=201)
    def create_template(
        payload: TemplateCreate,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.create_template(actor, payload)

    @router.get("/income")
    def income_rows(book_id: str, actor=Depends(actor_dependency), connectors=Depends(service)):
        return Income(connectors.db).pending(actor, book_id)

    @router.post("/income/{record_id}")
    def income_draft(
        record_id: str,
        payload: PrepareIncome,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return Income(connectors.db).prepare(actor, payload.book_id, record_id, payload.fingerprint)

    @router.get("/import-options")
    def import_options(book_id: str, actor=Depends(actor_dependency), connectors=Depends(service)):
        return connectors.import_options(actor, book_id)

    @router.post("/imports/preview")
    def preview_import(
        payload: ImportCreate, actor=Depends(actor_dependency), connectors=Depends(service)
    ):
        return connectors.preview_import(actor, payload)

    @router.post("/imports", status_code=201)
    def create_import(
        payload: ImportCreate,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.create_import(actor, payload)

    @router.get("/imports")
    def imports(
        company_id: str,
        channel: Channel | None = None,
        state: str | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1000000),
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        if state is not None and state not in IMPORT_STATE_NAMES:
            raise AccountingError("导入任务状态筛选无效", 422)
        return connectors.list_imports(actor, company_id, channel, state, limit, offset)

    @router.post("/imports/run-due")
    def run_due(
        company_id: str = Query(min_length=1, max_length=100),
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.run_due(actor, company_id)

    @router.get("/imports/{import_id}")
    def import_detail(
        import_id: str,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.get_import(actor, import_id)

    @router.post("/imports/{import_id}/run")
    def run_import(
        import_id: str,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.run_import(actor, import_id)

    @router.get("/errors")
    def errors(
        company_id: str,
        channel: Channel | None = None,
        state: str | None = Query(default=None),
        import_id: str | None = Query(default=None, max_length=100),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1000000),
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        if state is not None and state not in ERROR_STATE_NAMES:
            raise AccountingError("错误状态筛选无效", 422)
        return connectors.list_errors(actor, company_id, channel, state, import_id, limit, offset)

    @router.get("/errors/{error_id}")
    def error_detail(
        error_id: str,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.get_error(actor, error_id)

    @router.post("/errors/{error_id}/takeover")
    def takeover(
        error_id: str,
        payload: ErrorTakeover,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.takeover_error(actor, error_id, payload)

    @router.post("/errors/{error_id}/retry")
    def retry(
        error_id: str,
        payload: ErrorRetry,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.retry_error(actor, error_id, payload)

    @router.post("/errors/{error_id}/resolve")
    def resolve(
        error_id: str,
        payload: ErrorResolve,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.resolve_error(actor, error_id, payload)

    @router.get("/records")
    def records(
        company_id: str,
        channel: Channel | None = None,
        book_id: str | None = Query(default=None, max_length=100),
        search: str | None = Query(default=None, max_length=100),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1000000),
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.list_records(actor, company_id, channel, book_id, search, limit, offset)

    @router.get("/bank-matches")
    def bank_matches(
        company_id: str,
        book_id: str | None = Query(default=None, max_length=100),
        status: str | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1000000),
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        if status is not None and status not in ("matched", "manual"):
            raise AccountingError("银行匹配状态筛选无效", 422)
        return connectors.list_bank_matches(actor, company_id, book_id, status, limit, offset)

    @router.post("/bank-matches/{match_id}/confirm-writeoff")
    def confirm_bank_writeoff(
        match_id: str,
        payload: BankWriteoffConfirm,
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.confirm_bank_writeoff(actor, match_id, payload)

    @router.get("/audit")
    def audit(
        company_id: str,
        channel: Channel | None = None,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1000000),
        actor=Depends(actor_dependency),
        connectors=Depends(service),
    ):
        return connectors.list_audit(actor, company_id, channel, limit, offset)

    return router
