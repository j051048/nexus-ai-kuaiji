from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile

from ..import_wizard.parser import MAX_BYTES
from .advertising import AdvertisingDraftWrite
from .caliber import (
    CaliberBindRequest,
    CaliberDecision,
    CaliberEvaluateRequest,
    CaliberRuleWrite,
    CaliberTrialRequest,
)
from .contracts import ContractConfirm, ContractWrite
from .evidence import EvidenceEvaluate, EvidencePolicyWrite, EvidenceRequest, PolicyConfirm
from .imports import ImportConfirm, ImportEnvelopeWrite
from .industry import IndustryDraftWrite
from .profiles import ProfileConfirm, ProfileWrite
from .sheet_vouchers import AuxiliaryRecheck, SheetCommand, SheetVouchers


def build_fsc_router(actor_dependency):
    router = APIRouter(prefix="/api/fsc", tags=["fsc"])

    def service(request: Request):
        return request.app.state.fsc_profiles

    def organization(request: Request):
        return request.app.state.fsc_organization

    def contracts(request: Request):
        return request.app.state.fsc_contracts

    def imports(request: Request):
        return request.app.state.fsc_imports

    def summaries(request: Request):
        return SheetVouchers(imports(request), request.app.state.service)

    def advertising(request: Request):
        return request.app.state.fsc_advertising

    def evidence(request: Request):
        return request.app.state.fsc_evidence

    def caliber(request: Request):
        return request.app.state.fsc_caliber

    @router.get("/evidence/active")
    def active_evidence_policies(request: Request, actor=Depends(actor_dependency)):
        return evidence(request).active_matrix(actor)

    @router.get("/evidence/policies")
    def evidence_policies(request: Request, company_id: str, actor=Depends(actor_dependency)):
        return evidence(request).list(actor, company_id)

    @router.post("/evidence/policies")
    def create_evidence_policy(
        request: Request,
        company_id: str,
        payload: EvidencePolicyWrite,
        actor=Depends(actor_dependency),
    ):
        return evidence(request).create_draft(actor, company_id, payload)

    @router.post("/evidence/policies/{policy_id}/confirm")
    def confirm_evidence_policy(
        request: Request, policy_id: str, payload: PolicyConfirm, actor=Depends(actor_dependency)
    ):
        return evidence(request).confirm(actor, policy_id, payload.expected_version)

    @router.post("/evidence/policies/{policy_id}/activate")
    def activate_evidence_policy(
        request: Request, policy_id: str, payload: PolicyConfirm, actor=Depends(actor_dependency)
    ):
        return evidence(request).activate(actor, policy_id, payload.expected_version)

    @router.post("/evidence/policies/{policy_id}/deactivate")
    def deactivate_evidence_policy(
        request: Request, policy_id: str, actor=Depends(actor_dependency)
    ):
        return evidence(request).deactivate(actor, policy_id)

    @router.post("/books/{book_id}/evidence/evaluate")
    def evaluate_evidence(
        request: Request, book_id: str, payload: EvidenceEvaluate, actor=Depends(actor_dependency)
    ):
        return evidence(request).evaluate(actor, book_id, payload)

    @router.post("/books/{book_id}/evidence/request-missing")
    def request_missing_evidence(
        request: Request, book_id: str, payload: EvidenceRequest, actor=Depends(actor_dependency)
    ):
        return evidence(request).request_missing(actor, book_id, payload)

    @router.get("/organization")
    def organization_matrix(request: Request, actor=Depends(actor_dependency)):
        return organization(request).matrix(actor)

    @router.get("/profiles/matrix")
    def matrix(request: Request, actor=Depends(actor_dependency)):
        return service(request).matrix(actor)

    @router.get("/profiles/active")
    def active(request: Request, company_id: str, actor=Depends(actor_dependency)):
        return {"profile": service(request).active(actor, company_id)}

    @router.get("/profiles")
    def list_profiles(request: Request, company_id: str, actor=Depends(actor_dependency)):
        return service(request).list_profiles(actor, company_id)

    @router.post("/profiles")
    def create(
        request: Request, company_id: str, payload: ProfileWrite, actor=Depends(actor_dependency)
    ):
        return service(request).create_draft(actor, company_id, payload)

    @router.post("/profiles/{profile_id}/confirm")
    def confirm(
        request: Request, profile_id: str, payload: ProfileConfirm, actor=Depends(actor_dependency)
    ):
        return service(request).confirm(actor, profile_id, payload)

    @router.get("/contracts/active")
    def active_contracts(request: Request, actor=Depends(actor_dependency)):
        return contracts(request).active_matrix(actor)

    @router.get("/contracts/matrix")
    def capability_matrix(request: Request, actor=Depends(actor_dependency)):
        return contracts(request).capability_matrix(actor)

    @router.get("/contracts")
    def list_contracts(request: Request, company_id: str, actor=Depends(actor_dependency)):
        return contracts(request).list(actor, company_id)

    @router.post("/contracts")
    def create_contract(
        request: Request, company_id: str, payload: ContractWrite, actor=Depends(actor_dependency)
    ):
        return contracts(request).create_draft(actor, company_id, payload)

    @router.post("/contracts/{contract_id}/confirm")
    def confirm_contract(
        request: Request,
        contract_id: str,
        payload: ContractConfirm,
        actor=Depends(actor_dependency),
    ):
        return contracts(request).confirm(actor, contract_id, payload.expected_version)

    @router.post("/contracts/{contract_id}/activate")
    def activate_contract(
        request: Request,
        contract_id: str,
        payload: ContractConfirm,
        actor=Depends(actor_dependency),
    ):
        return contracts(request).activate(actor, contract_id, payload.expected_version)

    @router.post("/contracts/{contract_id}/deactivate")
    def deactivate_contract(request: Request, contract_id: str, actor=Depends(actor_dependency)):
        return contracts(request).deactivate(actor, contract_id)

    @router.get("/imports")
    def list_imports(
        request: Request, book_id: str, period: str | None = None, actor=Depends(actor_dependency)
    ):
        return imports(request).list(actor, book_id, period)

    @router.get("/books/{book_id}/industry-ledger")
    def industry_ledger(
        request: Request, book_id: str, recipe: str, actor=Depends(actor_dependency)
    ):
        return imports(request).industry_ledger(actor, book_id, recipe)

    @router.get("/books/{book_id}/original-sheet/queue")
    def sheet_intake(request: Request, book_id: str, actor=Depends(actor_dependency)):
        return {"book_id": book_id, "items": imports(request).intake_queue(actor, book_id)}

    @router.post("/books/{book_id}/original-sheet/{envelope_id}/continue")
    def sheet_continue(
        request: Request,
        book_id: str,
        envelope_id: str,
        payload: AuxiliaryRecheck,
        actor=Depends(actor_dependency),
    ):
        return summaries(request).continue_authorized(
            actor, book_id, envelope_id, payload.confirm_fingerprint
        )

    @router.get("/books/{book_id}/original-sheet")
    def registered_sheet(
        request: Request,
        book_id: str,
        recipe: str,
        actor=Depends(actor_dependency),
        envelope_id: str = "",
    ):
        return imports(request).registered_sheet(actor, book_id, recipe, envelope_id)

    @router.post("/books/{book_id}/original-sheet")
    def original_sheet(
        request: Request,
        book_id: str,
        file: UploadFile = File(...),
        recipe: str = Form(..., max_length=32),
        append: bool = Form(False),
        replace_id: str = Form("", max_length=64),
        reason: str = Form("", max_length=200),
        confirm_fingerprint: str = Form("", max_length=64),
        actor=Depends(actor_dependency),
    ):
        return imports(request).original_sheet(
            actor,
            book_id,
            recipe,
            file.filename,
            file.content_type,
            file.file.read(MAX_BYTES + 1),
            confirm_fingerprint,
            append=append,
            replace_id=replace_id,
            reason=reason,
        )

    @router.get("/books/{book_id}/original-sheet/{envelope_id}/file")
    def download_sheet(
        request: Request, book_id: str, envelope_id: str, actor=Depends(actor_dependency)
    ):
        record, data = summaries(request).original(actor, book_id, envelope_id)
        return Response(
            data,
            media_type=record["media_type"],
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(record["filename"], safe=""),
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @router.get("/books/{book_id}/original-sheet/evidence/{draft_id}")
    def sheet_evidence(
        request: Request, book_id: str, draft_id: str, actor=Depends(actor_dependency)
    ):
        return summaries(request).evidence(actor, book_id, draft_id)

    @router.post("/books/{book_id}/original-sheet/{envelope_id}/drafts")
    def sheet_drafts(
        request: Request,
        book_id: str,
        envelope_id: str,
        payload: SheetCommand,
        actor=Depends(actor_dependency),
    ):
        return summaries(request).prepare(
            actor, book_id, envelope_id, payload.accounts, payload.confirm_fingerprint
        )

    @router.post("/books/{book_id}/original-sheet/{envelope_id}/drafts/{draft_id}/recheck-aux")
    def recheck_auxiliary(
        request: Request,
        book_id: str,
        envelope_id: str,
        draft_id: str,
        payload: AuxiliaryRecheck,
        actor=Depends(actor_dependency),
    ):
        return summaries(request).recheck_aux(
            actor, book_id, envelope_id, draft_id, payload.confirm_fingerprint
        )

    @router.post("/books/{book_id}/imports")
    def import_envelope(
        request: Request,
        book_id: str,
        payload: ImportEnvelopeWrite,
        actor=Depends(actor_dependency),
    ):
        return imports(request).import_envelope(actor, book_id, payload)

    @router.get("/imports/recent")
    def recent_imports(request: Request, limit: int = 20, actor=Depends(actor_dependency)):
        return imports(request).recent(actor, limit)

    @router.get("/imports/{envelope_id}")
    def import_detail(request: Request, envelope_id: str, actor=Depends(actor_dependency)):
        return imports(request).detail(actor, envelope_id)

    @router.get("/imports/{envelope_id}/rows/{row_number}/receipt")
    def import_row_receipt(
        request: Request, envelope_id: str, row_number: int, actor=Depends(actor_dependency)
    ):
        return imports(request).row_receipt(actor, envelope_id, row_number)

    @router.post("/imports/{envelope_id}/confirm")
    def confirm_import(
        request: Request, envelope_id: str, payload: ImportConfirm, actor=Depends(actor_dependency)
    ):
        return imports(request).confirm(
            actor,
            envelope_id,
            payload.expected_version,
            expected_fingerprint=payload.expected_fingerprint,
        )

    @router.post("/books/{book_id}/advertising/drafts")
    def advertising_draft(
        request: Request,
        book_id: str,
        payload: AdvertisingDraftWrite,
        actor=Depends(actor_dependency),
    ):
        return advertising(request).generate(actor, book_id, payload)

    @router.get("/books/{book_id}/advertising/drafts")
    def advertising_drafts(request: Request, book_id: str, actor=Depends(actor_dependency)):
        return advertising(request).list(actor, book_id)

    def property_service(request: Request):
        return request.app.state.fsc_property

    def trade_inventory(request: Request):
        return request.app.state.fsc_trade

    def hospital_summary(request: Request):
        return request.app.state.fsc_hospital

    @router.post("/books/{book_id}/property/drafts")
    def property_drafts(
        request: Request,
        book_id: str,
        payload: IndustryDraftWrite,
        kind: str = "property_amortization",
        actor=Depends(actor_dependency),
    ):
        return property_service(request).generate(actor, book_id, payload, kind=kind)

    @router.get("/books/{book_id}/property/drafts")
    def list_property_drafts(request: Request, book_id: str, actor=Depends(actor_dependency)):
        return property_service(request).list(actor, book_id)

    @router.post("/books/{book_id}/trade/drafts")
    def trade_drafts(
        request: Request,
        book_id: str,
        payload: IndustryDraftWrite,
        kind: str = "trade_purchase_match",
        actor=Depends(actor_dependency),
    ):
        return trade_inventory(request).generate(actor, book_id, payload, kind=kind)

    @router.get("/books/{book_id}/trade/drafts")
    def list_trade_drafts(request: Request, book_id: str, actor=Depends(actor_dependency)):
        return trade_inventory(request).list(actor, book_id)

    @router.post("/books/{book_id}/hospital/drafts")
    def hospital_drafts(
        request: Request,
        book_id: str,
        payload: IndustryDraftWrite,
        actor=Depends(actor_dependency),
    ):
        return hospital_summary(request).generate(actor, book_id, payload)

    @router.get("/books/{book_id}/hospital/drafts")
    def list_hospital_drafts(request: Request, book_id: str, actor=Depends(actor_dependency)):
        return hospital_summary(request).list(actor, book_id)

    @router.get("/caliber/rules")
    def list_caliber_rules(
        request: Request,
        company_id: str,
        subject: str | None = None,
        status: str | None = None,
        period: str | None = None,
        actor=Depends(actor_dependency),
    ):
        return caliber(request).list(actor, company_id, subject, status, period)

    @router.post("/caliber/rules", status_code=201)
    def create_caliber_rule(
        request: Request,
        company_id: str,
        payload: CaliberRuleWrite,
        actor=Depends(actor_dependency),
    ):
        return caliber(request).create_draft(actor, company_id, payload)

    @router.get("/caliber/rules/{rule_id}")
    def get_caliber_rule(request: Request, rule_id: str, actor=Depends(actor_dependency)):
        return caliber(request).get(actor, rule_id)

    @router.post("/caliber/rules/{rule_id}/preview")
    def preview_caliber_rule(request: Request, rule_id: str, actor=Depends(actor_dependency)):
        return caliber(request).preview(actor, rule_id)

    @router.post("/caliber/rules/{rule_id}/trial")
    def trial_caliber_rule(
        request: Request,
        rule_id: str,
        payload: CaliberTrialRequest,
        actor=Depends(actor_dependency),
    ):
        return caliber(request).trial(actor, rule_id, payload)

    @router.post("/caliber/rules/{rule_id}/confirm")
    def confirm_caliber_rule(
        request: Request,
        rule_id: str,
        payload: CaliberDecision | None = None,
        actor=Depends(actor_dependency),
    ):
        return caliber(request).confirm(actor, rule_id, payload)

    @router.post("/caliber/rules/{rule_id}/activate")
    def activate_caliber_rule(
        request: Request,
        rule_id: str,
        payload: CaliberDecision | None = None,
        actor=Depends(actor_dependency),
    ):
        return caliber(request).activate(actor, rule_id, payload)

    @router.post("/caliber/rules/{rule_id}/deactivate")
    def deactivate_caliber_rule(
        request: Request,
        rule_id: str,
        payload: CaliberDecision | None = None,
        actor=Depends(actor_dependency),
    ):
        return caliber(request).deactivate(actor, rule_id, payload)

    @router.post("/caliber/books/{book_id}/documents/{document_id}/bind")
    def bind_caliber_document(
        request: Request,
        book_id: str,
        document_id: str,
        payload: CaliberBindRequest,
        actor=Depends(actor_dependency),
    ):
        return caliber(request).bind_document(actor, book_id, document_id, payload)

    @router.get("/caliber/books/{book_id}/documents/{document_id}/binding")
    def caliber_binding(
        request: Request, book_id: str, document_id: str, actor=Depends(actor_dependency)
    ):
        return caliber(request).binding(actor, book_id, document_id)

    @router.post("/caliber/books/{book_id}/evaluate")
    def evaluate_caliber(
        request: Request,
        book_id: str,
        payload: CaliberEvaluateRequest,
        actor=Depends(actor_dependency),
    ):
        return caliber(request).evaluate_book(actor, book_id, payload)

    return router
