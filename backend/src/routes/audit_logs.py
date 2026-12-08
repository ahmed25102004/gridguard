from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..models.audit_log import AuditLog
from ..models.user import User
from ..schemas.audit_log import AuditLogListResponse, AuditLogResponse
from ..services.audit_service import list_audit_logs

router = APIRouter(
    prefix="/audit-logs",
    tags=["Audit Logs"],
)


def require_admin_audit_access(
    current_user: User = Depends(get_current_user),
) -> User:
    """Strictly restrict platform audit log access to active Admin users."""
    role_name = getattr(current_user.role, "name", None)
    if not current_user.is_active or role_name not in {"Admin", "SuperAdmin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: Audit logs are restricted to Administrators.",
        )
    return current_user


def _serialize_audit_log(
    entry: AuditLog,
    user_obj: Optional[User] = None,
) -> AuditLogResponse:
    return AuditLogResponse(
        id=entry.id,
        user_id=entry.user_id,
        user_email=user_obj.email if user_obj else entry.user_email,
        user_name=user_obj.full_name if user_obj else None,
        action_type=entry.action_type,
        asset_id=entry.asset_id,
        substation_id=entry.substation_id,
        work_order_id=entry.work_order_id,
        ip_address=entry.ip_address,
        timestamp=entry.timestamp,
        before_values=entry.parsed_before(),
        after_values=entry.parsed_after(),
        details=entry.details,
    )


@router.get(
    "",
    response_model=AuditLogListResponse,
    status_code=status.HTTP_200_OK,
    summary="List Immutable Platform Audit Logs (Admin Only)",
)
def get_audit_logs(
    search: Optional[str] = Query(default=None, max_length=120),
    user_id: Optional[int] = Query(default=None, ge=1),
    action_type: Optional[str] = Query(default=None, max_length=80),
    substation_id: Optional[int] = Query(default=None, ge=1),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin_audit_access),
) -> AuditLogListResponse:
    items, total = list_audit_logs(
        db,
        search=search,
        user_id=user_id,
        action_type=action_type,
        substation_id=substation_id,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
    user_ids = {item.user_id for item in items if item.user_id is not None}
    users_by_id = (
        {
            u.id: u
            for u in db.query(User).filter(User.id.in_(user_ids)).all()
        }
        if user_ids
        else {}
    )
    return AuditLogListResponse(
        total=total,
        items=[_serialize_audit_log(item, users_by_id.get(item.user_id)) for item in items],
    )


@router.get(
    "/{log_id}",
    response_model=AuditLogResponse,
    status_code=status.HTTP_200_OK,
    summary="Get Single Audit Log Entry (Admin Only)",
)
def get_audit_log_detail(
    log_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin_audit_access),
) -> AuditLogResponse:
    entry = db.query(AuditLog).filter(AuditLog.id == log_id).first()
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Audit log with ID {log_id} not found.",
        )
    user_obj = (
        db.query(User).filter(User.id == entry.user_id).first()
        if entry.user_id is not None
        else None
    )
    return _serialize_audit_log(entry, user_obj)
