"""HTTP routes for book duty roles and the segregation-of-duties matrix."""

from fastapi import APIRouter, Depends, Request

from .duty_roles import DutyRoleGrant, DutyRoleRevoke, DutyRoleService


def build_duty_roles_router(actor_dependency):
    router = APIRouter(prefix="/api/books/{book_id}", tags=["岗位职责与权限矩阵"])

    def service(request: Request):
        return DutyRoleService(request.app.state.service.db)

    @router.get("/duty-roles")
    def list_duty_roles(
        book_id: str,
        current=Depends(actor_dependency),
        roles: DutyRoleService = Depends(service),
    ):
        return roles.list(current, book_id)

    @router.put("/duty-roles/{user_id}")
    def grant_duty_role(
        book_id: str,
        user_id: str,
        payload: DutyRoleGrant,
        current=Depends(actor_dependency),
        roles: DutyRoleService = Depends(service),
    ):
        return roles.grant(
            current, book_id, user_id, role=payload.role, reason=payload.reason
        )

    @router.post("/duty-roles/{role_id}/revoke")
    def revoke_duty_role(
        book_id: str,
        role_id: str,
        payload: DutyRoleRevoke,
        current=Depends(actor_dependency),
        roles: DutyRoleService = Depends(service),
    ):
        return roles.revoke(current, book_id, role_id, reason=payload.reason)

    @router.get("/permission-matrix")
    def get_permission_matrix(
        book_id: str,
        current=Depends(actor_dependency),
        roles: DutyRoleService = Depends(service),
    ):
        return roles.permission_matrix(current, book_id)

    return router
