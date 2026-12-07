"""Audit service: append-only hash chain and integrity validator.

Every entry stores prev_hash (the hash of the entry before it) and entry_hash
(SHA-256 over its own fields plus prev_hash). Changing, removing or reordering
any entry breaks the chain, and verify_chain() reports where.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..models.audit_log import GENESIS_HASH, AuditLog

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