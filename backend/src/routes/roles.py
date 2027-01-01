"""Role & Permission Management REST API endpoints.

Endpoints:
- GET  /roles               : List all RBAC roles with assigned permissions & user counts
- GET  /roles/permissions   : List canonical platform permission catalog
- POST /roles               : Create a custom RBAC role with validated permissions
- PUT  /users/{id}/role     : Reassign a user's role (and optionally substation scope)

Pre-handler middleware (`TenantScopingMiddleware`) enforces `roles:manage` / `users:manage`
before any handler executes, supplemented by defense-in-depth RBAC checks here.
"""
from typing import Annotated, List

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..middleware.rbac import log_access_denied
from ..models.user import User
from ..schemas.roles import (
    PermissionOut,
    RoleCreateRequest,
    RoleResponse,
    UserRoleAssignmentResponse,
    UserRoleUpdateRequest,
)
from ..services.audit_service import extract_client_ip, record_audit_event
from ..services.permission_service import PermissionService

router = APIRouter(tags=["Role & Permission Management"])


def _require_role_admin(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> User:
    """Defense-in-depth check ensuring caller holds roles:manage or users:manage."""
    if not PermissionService.user_has_any_permission(
        db, current_user, ("roles:manage", "users:manage")
    ):
        role_name = getattr(getattr(current_user, "role", None), "name", None)
        log_access_denied(
            db,
            current_user,
            request,
            f"RBAC: role '{role_name}' lacks roles:manage/users:manage permission",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: Role and permission management requires Administrator privileges.",
        )
    return current_user


@router.get(
    "/roles",
    response_model=List[RoleResponse],
    status_code=status.HTTP_200_OK,
    summary="List all RBAC roles and their assigned permissions",
)
def list_roles(
    db: Session = Depends(get_db),
    current_user: User = Depends(_require_role_admin),
) -> List[RoleResponse]:
    """Return every configured role with its permission set and active user count."""
    return [RoleResponse(**item) for item in PermissionService.list_roles(db)]


@router.get(
    "/roles/permissions",
    response_model=List[PermissionOut],
    status_code=status.HTTP_200_OK,
    summary="List canonical platform permissions catalog",
)
def list_permissions(
    db: Session = Depends(get_db),
    current_user: User = Depends(_require_role_admin),
) -> List[PermissionOut]:
    """Return all available granular permissions that can be assigned to roles."""
    return [
        PermissionOut(**item)
        for item in PermissionService.list_catalog_permissions(db)
    ]


@router.post(
    "/roles",
    response_model=RoleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new RBAC role with granular permissions",
)
def create_role(
    payload: RoleCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(_require_role_admin),
) -> RoleResponse:
    """Create a custom role validated against the canonical permission catalog."""
    created = PermissionService.create_role(
        db,
        name=payload.name,
        description=payload.description,
        permission_names=payload.permissions,
    )
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="ROLE_CREATE",
        ip_address=extract_client_ip(request),
        after_values={
            "role_id": created["id"],
            "name": created["name"],
            "permissions": created["permissions"],
        },
        details=(
            f"Created role '{created['name']}' with "
            f"{len(created['permissions'])} permission(s)"
        ),
    )
    return RoleResponse(**created)


@router.put(
    "/users/{id}/role",
    response_model=UserRoleAssignmentResponse,
    status_code=status.HTTP_200_OK,
    summary="Reassign a user's RBAC role and optional substation tenant scope",
)
def update_user_role(
    id: Annotated[int, Path(ge=1, le=2147483647)],
    payload: UserRoleUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(_require_role_admin),
) -> UserRoleAssignmentResponse:
    """
    Reassign a user's role (and optionally substation scope).
    Enforces last-active-Admin protection and records an immutable audit event.
    """
    updated_user, before_snap, after_snap = PermissionService.assign_user_role(
        db,
        target_user_id=id,
        actor=current_user,
        role_id=payload.role_id,
        role_name=payload.role_name,
        substation_id=payload.substation_id,
        update_substation=payload.update_substation,
    )
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="USER_ROLE_UPDATE",
        substation_id=updated_user.substation_id,
        ip_address=extract_client_ip(request),
        before_values=before_snap,
        after_values=after_snap,
        details=(
            f"Updated user #{updated_user.id} ({updated_user.email}) role "
            f"from '{before_snap['role']}' to '{after_snap['role']}'"
        ),
    )
    effective_perms = sorted(
        PermissionService.get_effective_permissions(db, updated_user)
    )
    return UserRoleAssignmentResponse(
        id=updated_user.id,
        email=updated_user.email,
        full_name=updated_user.full_name,
        is_active=updated_user.is_active,
        role_id=updated_user.role_id,
        role=updated_user.role.name if updated_user.role else "",
        substation_id=updated_user.substation_id,
        permissions=effective_perms,
    )
