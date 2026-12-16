"""HTTP routes for document voucher duty roles."""

from fastapi import APIRouter, Depends, Request

from .models import DocumentVoucherRoleGrant, DocumentVoucherRoleRevoke
from .roles import DocumentVoucherRoleService


def build_document_roles_router(actor_dependency):
    router = APIRouter(prefix="/api/books/{book_id}/document-voucher-roles", tags=["单据凭证岗位"])

    def service(request: Request):
        return DocumentVoucherRoleService(request.app.state.service.db)

    @router.get("")
    def list_document_voucher_roles(
        book_id: str,
        current=Depends(actor_dependency),
        roles: DocumentVoucherRoleService = Depends(service),
    ):
        return roles.list(current, book_id)

    @router.put("/{user_id}")
    def grant_document_voucher_role(
        book_id: str,
        user_id: str,
        payload: DocumentVoucherRoleGrant,
        current=Depends(actor_dependency),
        roles: DocumentVoucherRoleService = Depends(service),
    ):
        return roles.grant(
            current, book_id, user_id, role=payload.role, reason=payload.reason
        )

    @router.post("/{role_id}/revoke")
    def revoke_document_voucher_role(
        book_id: str,
        role_id: str,
        payload: DocumentVoucherRoleRevoke,
        current=Depends(actor_dependency),
        roles: DocumentVoucherRoleService = Depends(service),
    ):
        return roles.revoke(current, book_id, role_id, reason=payload.reason)

    return router
