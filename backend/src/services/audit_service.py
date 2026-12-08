from datetime import date, datetime, time, timezone
import json
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Request
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..models.audit_log import AuditLog
from ..models.user import User


def extract_client_ip(request: Optional[Request]) -> Optional[str]:
    """Safely extract client IP address from FastAPI Request."""
    if request is None:
        return None
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    if request.client is not None and request.client.host:
        return str(request.client.host)[:64]
    return None


def _safe_json_dump(payload: Optional[Dict[str, Any]]) -> Optional[str]:
    if not payload:
        return None
    return json.dumps(payload, default=str)


def record_audit_event(
    db: Session,
    *,
    user_id: Optional[int],
    action_type: str,
    asset_id: Optional[int] = None,
    substation_id: Optional[int] = None,
    work_order_id: Optional[int] = None,
    ip_address: Optional[str] = None,
    before_values: Optional[Dict[str, Any]] = None,
    after_values: Optional[Dict[str, Any]] = None,
    details: Optional[str] = None,
) -> Optional[AuditLog]:
    """Append an immutable audit log entry safely without breaking primary requests."""
    try:
        entry = AuditLog(
            user_id=user_id,
            action_type=action_type.strip().upper()[:80],
            asset_id=asset_id,
            substation_id=substation_id,
            work_order_id=work_order_id,
            ip_address=ip_address[:64] if ip_address else None,
            before_values_json=_safe_json_dump(before_values),
            after_values_json=_safe_json_dump(after_values),
            details=details[:500] if details else None,
        )
        db.add(entry)
        db.commit()
        db.refresh(entry)
        return entry
    except Exception:
        db.rollback()
        return None


def list_audit_logs(
    db: Session,
    *,
    search: Optional[str] = None,
    user_id: Optional[int] = None,
    action_type: Optional[str] = None,
    substation_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    limit: int = 100,
    offset: int = 0,
) -> Tuple[List[AuditLog], int]:
    """Query immutable audit logs with search and structured filters."""
    query = db.query(AuditLog)

    if user_id is not None:
        query = query.filter(AuditLog.user_id == user_id)
    if action_type:
        query = query.filter(AuditLog.action_type == action_type.strip().upper())
    if substation_id is not None:
        query = query.filter(AuditLog.substation_id == substation_id)
    if date_from is not None:
        start_dt = datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        query = query.filter(AuditLog.timestamp >= start_dt)
    if date_to is not None:
        end_dt = datetime.combine(date_to, time.max, tzinfo=timezone.utc)
        query = query.filter(AuditLog.timestamp <= end_dt)

    if search and search.strip():
        term = f"%{search.strip()}%"
        matching_user_ids = [
            uid
            for (uid,) in db.query(User.id)
            .filter(or_(User.email.ilike(term), User.full_name.ilike(term)))
            .all()
        ]
        conds = [
            AuditLog.action_type.ilike(term),
            AuditLog.details.ilike(term),
            AuditLog.ip_address.ilike(term),
            AuditLog.before_values_json.ilike(term),
            AuditLog.after_values_json.ilike(term),
        ]
        if matching_user_ids:
            conds.append(AuditLog.user_id.in_(matching_user_ids))
        if search.strip().isdigit():
            num = int(search.strip())
            conds.extend(
                [
                    AuditLog.asset_id == num,
                    AuditLog.user_id == num,
                    AuditLog.work_order_id == num,
                ]
            )
        query = query.filter(or_(*conds))

    total = query.count()
    items = (
        query.order_by(AuditLog.timestamp.desc(), AuditLog.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return items, total
