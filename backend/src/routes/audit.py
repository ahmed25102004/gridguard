"""Admin-only API to read the audit log.

Read-only by design: this router exposes GET endpoints only. No route creates,
edits or deletes audit entries, and the database triggers block those
operations even if a route were added by mistake.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..middleware.audit_logger import get_default_writer
from ..models.audit_log import AuditLog
from ..models.user import User
from ..services.audit_service import verify_chain

# Same roles that already have global visibility in routes/assets.py
ADMIN_ROLES = frozenset({"Admin", "SuperAdmin"})

router = APIRouter(prefix="/audit", tags=["Audit Log"])


class ActionType(str, Enum):
    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    user_id: Optional[int]
    user_email: Optional[str]
    ip_address: str
    method: str
    path: str
    action_type: str
    resource_type: Optional[str]
    resource_id: Optional[str]
    status_code: int
    before_data: Optional[Any]
    after_data: Optional[Any]
    prev_hash: str
    entry_hash: str


class AuditLogListResponse(BaseModel):
    total: int
    page: int
    limit: int
    items: List[AuditLogResponse]


class ChainVerificationResponse(BaseModel):
    valid: bool
    checked: int
    first_broken_id: Optional[int] = None
    reason: Optional[str] = None
    dropped_entries: int = 0  # entries lost because the write queue was full
    failed_entries: int = 0   # entries the writer could not save


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    role = getattr(current_user, "role", None)
    if role is None or role.name not in ADMIN_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required",
        )
    return current_user


def _to_utc(value: datetime) -> datetime:
    """Naive datetimes are treated as UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@router.get("/logs", response_model=AuditLogListResponse, summary="Search the audit log")
def list_audit_logs(
    date_from: Optional[datetime] = Query(None, description="Entries at or after this time (UTC)"),
    date_to: Optional[datetime] = Query(None, description="Entries at or before this time (UTC)"),
    user_id: Optional[int] = Query(None, ge=1, description="Only this user's actions"),
    action_type: Optional[ActionType] = Query(None, description="CREATE, UPDATE or DELETE"),
    resource_type: Optional[str] = Query(None, max_length=50, description="For example: assets"),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    if date_from is not None and date_to is not None:
        if _to_utc(date_from) > _to_utc(date_to):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="date_from must not be later than date_to",
            )

    filters = []
    if date_from is not None:
        filters.append(AuditLog.created_at >= _to_utc(date_from))
    if date_to is not None:
        filters.append(AuditLog.created_at <= _to_utc(date_to))
    if user_id is not None:
        filters.append(AuditLog.user_id == user_id)
    if action_type is not None:
        filters.append(AuditLog.action_type == action_type.value)
    if resource_type is not None:
        filters.append(AuditLog.resource_type == resource_type)

    count_stmt = select(func.count(AuditLog.id))
    items_stmt = (
        select(AuditLog)
        .order_by(AuditLog.id.desc())  # newest first
        .offset((page - 1) * limit)
        .limit(limit)
    )
    if filters:
        count_stmt = count_stmt.where(*filters)
        items_stmt = items_stmt.where(*filters)

    total = db.execute(count_stmt).scalar() or 0
    items = list(db.execute(items_stmt).scalars().all())
    return AuditLogListResponse(total=total, page=page, limit=limit, items=items)


@router.get("/logs/{log_id}", response_model=AuditLogResponse, summary="Get one audit entry")
def get_audit_log(
    log_id: int,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    entry = db.get(AuditLog, log_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Audit entry not found")
    return entry


@router.get(
    "/verify",
    response_model=ChainVerificationResponse,
    summary="Check the hash chain for tampering",
)
def verify_audit_chain(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    report = verify_chain(db)
    writer = get_default_writer()
    return ChainVerificationResponse(
        valid=report.valid,
        checked=report.checked,
        first_broken_id=report.first_broken_id,
        reason=report.reason,
        dropped_entries=writer.dropped,
        failed_entries=writer.failed,
    )