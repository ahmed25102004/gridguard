"""Audit service: append-only hash chain, integrity validator, and structured event queries.

Every entry stores prev_hash (the hash of the entry before it) and entry_hash
(SHA-256 over its own fields plus prev_hash). Changing, removing or reordering
any entry breaks the chain, and verify_chain() reports where.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Request
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from ..models.audit_log import GENESIS_HASH, AuditLog
from ..models.user import User

# Fields covered by the hash, in a fixed order.
HASHED_FIELDS = (
    "created_at",
    "user_id",
    "user_email",
    "ip_address",
    "method",
    "path",
    "action_type",
    "resource_type",
    "resource_id",
    "status_code",
    "before_data",
    "after_data",
)

# Serializes writers on PostgreSQL so two writers can never fork the chain.
_ADVISORY_LOCK_KEY = 7_420_001


@dataclass(frozen=True)
class ChainReport:
    valid: bool
    checked: int
    first_broken_id: Optional[int] = None
    reason: Optional[str] = None


def _canonical_timestamp(value: datetime) -> str:
    """Same text whether the database returns an aware or a naive datetime."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def compute_entry_hash(entry: dict[str, Any], prev_hash: str) -> str:
    payload = {name: entry.get(name) for name in HASHED_FIELDS}
    payload["created_at"] = _canonical_timestamp(payload["created_at"])
    payload["prev_hash"] = prev_hash
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _fields_of(row: AuditLog) -> dict[str, Any]:
    return {name: getattr(row, name) for name in HASHED_FIELDS}


def append_entry(
    db: Session,
    *,
    ip_address: str,
    method: str,
    path: str,
    action_type: str,
    status_code: int,
    user_id: Optional[int] = None,
    user_email: Optional[str] = None,
    resource_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    before_data: Optional[Any] = None,
    created_at: Optional[datetime] = None,
    after_data: Optional[Any] = None,
    asset_id: Optional[int] = None,
    substation_id: Optional[int] = None,
    work_order_id: Optional[int] = None,
    before_values_json: Optional[str] = None,
    after_values_json: Optional[str] = None,
    details: Optional[str] = None,
) -> AuditLog:
    """Add one entry to the end of the chain. Call from a single writer."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": _ADVISORY_LOCK_KEY}
        )

    prev_hash = (
        db.execute(
            select(AuditLog.entry_hash).order_by(AuditLog.id.desc()).limit(1)
        ).scalar_one_or_none()
        or GENESIS_HASH
    )

    fields = {
        "created_at": created_at or datetime.now(timezone.utc),
        "user_id": user_id,
        "user_email": user_email,
        "ip_address": ip_address,
        "method": method,
        "path": path,
        "action_type": action_type,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "status_code": status_code,
        "before_data": before_data,
        "after_data": after_data,
    }
    entry = AuditLog(
        **fields,
        asset_id=asset_id,
        substation_id=substation_id,
        work_order_id=work_order_id,
        before_values_json=before_values_json,
        after_values_json=after_values_json,
        details=details,
        prev_hash=prev_hash,
        entry_hash=compute_entry_hash(fields, prev_hash),
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def verify_chain(db: Session, batch_size: int = 1000) -> ChainReport:
    """Walk the whole log and report the first entry that does not fit."""
    expected_prev = GENESIS_HASH
    last_id = 0
    checked = 0

    while True:
        rows = (
            db.execute(
                select(AuditLog)
                .where(AuditLog.id > last_id)
                .order_by(AuditLog.id)
                .limit(batch_size)
                .execution_options(populate_existing=True)
            )
            .scalars()
            .all()
        )
        if not rows:
            break
        for row in rows:
            if row.prev_hash != expected_prev:
                return ChainReport(
                    False,
                    checked,
                    row.id,
                    "prev_hash does not match the previous entry "
                    "(entry removed, inserted or reordered)",
                )
            if compute_entry_hash(_fields_of(row), row.prev_hash) != row.entry_hash:
                return ChainReport(False, checked, row.id, "entry content was modified")
            expected_prev = row.entry_hash
            last_id = row.id
            checked += 1

    return ChainReport(True, checked)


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
    """Append a hash-chained immutable audit log entry safely without breaking primary requests."""
    try:
        clean_action = action_type.strip().upper()[:80]
        resource_type: Optional[str] = None
        resource_id: Optional[str] = None
        if work_order_id is not None:
            resource_type = "work_orders"
            resource_id = str(work_order_id)
        elif asset_id is not None:
            resource_type = "assets"
            resource_id = str(asset_id)
        elif substation_id is not None:
            resource_type = "substations"
            resource_id = str(substation_id)

        user_email: Optional[str] = None
        if user_id is not None:
            user_email = db.execute(
                select(User.email).where(User.id == user_id)
            ).scalar_one_or_none()

        return append_entry(
            db,
            user_id=user_id,
            user_email=user_email,
            ip_address=(ip_address[:64] if ip_address else "127.0.0.1"),
            method="INTERNAL",
            path=f"/audit-events/{clean_action.lower()}",
            action_type=clean_action,
            resource_type=resource_type,
            resource_id=resource_id,
            status_code=200,
            before_data=before_values,
            after_data=after_values,
            asset_id=asset_id,
            substation_id=substation_id,
            work_order_id=work_order_id,
            before_values_json=_safe_json_dump(before_values),
            after_values_json=_safe_json_dump(after_values),
            details=(details[:500] if details else None),
        )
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
