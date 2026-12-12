"""Object-level authorization (ABAC) and IDOR defense.

RBAC (middleware/rbac.py) answers "may this ROLE do this kind of action?".
This module answers "may THIS USER touch THIS object?", using attributes:

  * the user's substation (tenant),
  * the object's substation,
  * for Technicians, whether the work order is assigned to them.

Rules
  * Admin and SuperAdmin may access every substation (same as routes/assets.py).
  * Any other user must belong to a substation, and the object must be in it.
    A user without a substation is refused (fail closed).
  * A Technician without a substation may only open work orders assigned to
    them, and the assets those work orders point at (the current app behavior).
  * IDOR: for non-admin users an id that does not exist gets the same 403 as an
    id that belongs to someone else, so ids cannot be probed. Admins get 404.

Every refusal is written to the audit trail as ACCESS_DENIED.

The *_denial functions are pure (no database); the authorize_* functions load
the object, apply them, and raise HTTP 403.
"""
from typing import NoReturn, Optional

from fastapi import HTTPException, Request, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..middleware.rbac import log_access_denied
from ..models.asset import Asset
from ..models.user import User
from ..models.work_order import WorkOrder

# Same roles that already have global visibility in routes/assets.py
GLOBAL_ROLES = frozenset({"Admin", "SuperAdmin"})

FORBIDDEN_DETAIL = "Access forbidden: you are not authorized to access this resource."


def role_name(user: User) -> Optional[str]:
    return getattr(getattr(user, "role", None), "name", None)


def is_global_user(user: User) -> bool:
    return role_name(user) in GLOBAL_ROLES


def _show(substation_id: Optional[int]) -> str:
    return "none" if substation_id is None else "#%s" % substation_id


# ---------------------------------------------------------------------------
# Pure decisions: return the reason for refusing, or None when access is allowed
# ---------------------------------------------------------------------------
def substation_denial(user: User, substation_id: Optional[int]) -> Optional[str]:
    if not getattr(user, "is_active", False):
        return "the account is inactive"
    if is_global_user(user):
        return None
    user_substation = getattr(user, "substation_id", None)
    if user_substation is None:
        return "the account has no substation assigned"
    if substation_id != user_substation:
        return "the request names substation %s but the user is assigned to substation %s" % (
            _show(substation_id),
            _show(user_substation),
        )
    return None


def asset_denial(
    user: User, asset: Asset, technician_has_work_order: bool = False
) -> Optional[str]:
    if not getattr(user, "is_active", False):
        return "the account is inactive"
    if is_global_user(user):
        return None
    user_substation = getattr(user, "substation_id", None)
    if user_substation is not None:
        if asset.substation_id != user_substation:
            return "asset belongs to substation %s but the user is assigned to substation %s" % (
                _show(asset.substation_id),
                _show(user_substation),
            )
        return None
    # No substation: only a Technician with a work order on this asset gets in.
    if role_name(user) == "Technician" and technician_has_work_order:
        return None
    return "the account has no substation assigned"


def work_order_denial(user: User, work_order: WorkOrder) -> Optional[str]:
    if not getattr(user, "is_active", False):
        return "the account is inactive"
    if is_global_user(user):
        return None
    user_substation = getattr(user, "substation_id", None)
    if user_substation is not None and work_order.substation_id != user_substation:
        return "work order belongs to substation %s but the user is assigned to substation %s" % (
            _show(work_order.substation_id),
            _show(user_substation),
        )
    if role_name(user) == "Technician":
        if work_order.assigned_to_id != getattr(user, "id", None):
            return "the work order is not assigned to this technician"
        return None
    if user_substation is None:
        return "the account has no substation assigned"
    return None


# ---------------------------------------------------------------------------
# Enforcement (loads the object, logs the refusal, raises 403)
# ---------------------------------------------------------------------------
def _forbid(
    db: Session,
    user: User,
    request: Optional[Request],
    reason: str,
    **audit_ids: Optional[int],
) -> NoReturn:
    log_access_denied(db, user, request, "ABAC: " + reason, **audit_ids)
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN_DETAIL)


def _unknown_id(
    db: Session, user: User, request: Optional[Request], kind: str, object_id: int
) -> NoReturn:
    if is_global_user(user):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="%s with ID %s not found." % (kind, object_id),
        )
    # The unknown id goes in the text only: audit columns may have foreign keys.
    _forbid(db, user, request, "unknown %s id %s" % (kind.lower(), object_id))


def _technician_has_work_order_for(db: Session, user: User, asset: Asset) -> bool:
    stmt = (
        select(WorkOrder.id)
        .where(
            WorkOrder.assigned_to_id == user.id,
            or_(
                WorkOrder.asset_id == asset.id,
                WorkOrder.equipment_id == asset.asset_id,
            ),
        )
        .limit(1)
    )
    return db.execute(stmt).first() is not None


def authorize_asset(
    db: Session, user: User, asset_id: int, request: Optional[Request] = None
) -> Asset:
    """Return the asset if this user may access it, otherwise raise 403 (or 404 for admins)."""
    asset = db.get(Asset, asset_id)
    if asset is None:
        _unknown_id(db, user, request, "Asset", asset_id)

    assignment_lookup_needed = (
        not is_global_user(user)
        and getattr(user, "substation_id", None) is None
        and role_name(user) == "Technician"
    )
    has_work_order = (
        _technician_has_work_order_for(db, user, asset)
        if assignment_lookup_needed
        else False
    )
    reason = asset_denial(user, asset, has_work_order)
    if reason:
        _forbid(
            db,
            user,
            request,
            reason,
            asset_id=asset.id,
            substation_id=asset.substation_id,
        )
    return asset


def authorize_work_order(
    db: Session, user: User, work_order_id: int, request: Optional[Request] = None
) -> WorkOrder:
    """Return the work order if this user may access it, otherwise raise 403 (or 404 for admins)."""
    work_order = db.get(WorkOrder, work_order_id)
    if work_order is None:
        _unknown_id(db, user, request, "Work Order", work_order_id)
    reason = work_order_denial(user, work_order)
    if reason:
        _forbid(
            db,
            user,
            request,
            reason,
            work_order_id=work_order.id,
            substation_id=work_order.substation_id,
        )
    return work_order


def authorize_references(
    db: Session,
    user: User,
    request: Optional[Request] = None,
    *,
    asset_id: Optional[int] = None,
    work_order_id: Optional[int] = None,
    substation_id: Optional[int] = None,
) -> None:
    """Check ids that arrive in a request body (create/update payloads)."""
    if substation_id is not None:
        reason = substation_denial(user, substation_id)
        if reason:
            _forbid(db, user, request, reason)
    if asset_id is not None:
        authorize_asset(db, user, asset_id, request)
    if work_order_id is not None:
        authorize_work_order(db, user, work_order_id, request)