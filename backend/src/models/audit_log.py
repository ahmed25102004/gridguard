"""Immutable audit log (write-once, read-many).

Rows can only be inserted. ORM listeners and database triggers block UPDATE,
DELETE and (on PostgreSQL) TRUNCATE, so even code with direct database access
cannot rewrite history without first dropping the trigger.
"""
from datetime import datetime, timezone
import json
from typing import Any, Dict, Optional

from sqlalchemy import BigInteger, DDL, DateTime, Integer, JSON, String, Text, event
from sqlalchemy.orm import Mapped, mapped_column, synonym

from ..database import Base

# First entry in the hash chain has no previous entry.
GENESIS_HASH = "0" * 64

# BIGINT on PostgreSQL; INTEGER on SQLite (SQLite only auto-increments INTEGER keys).
_PK = BigInteger().with_variant(Integer, "sqlite")


class AuditLog(Base):
    """Immutable platform and API audit entry backed by a SHA-256 hash chain."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(_PK, primary_key=True, autoincrement=True, index=True)

    # Set in Python (not by the database) because the timestamp is part of the hash.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
        default=lambda: datetime.now(timezone.utc),
    )
    # ORM synonym so Sprint 4 `AuditLog.timestamp` filters and ordering use `created_at`.
    timestamp = synonym("created_at")

    # No foreign key on purpose: a FK with ON DELETE would try to modify audit
    # rows when a referenced row is deleted, and triggers would (rightly) block it.
    user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    user_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    ip_address: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    method: Mapped[str] = mapped_column(String(10), nullable=False, default="INTERNAL")
    path: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    action_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    resource_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    resource_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False, default=200)

    before_data: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    after_data: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)

    # Sprint 4 structured domain context columns
    asset_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    substation_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    work_order_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    before_values_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    after_values_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    details: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    # Hash chain: entry_hash = SHA-256 of this entry's fields plus prev_hash.
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_hash: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )

    def parsed_before(self) -> Optional[Dict[str, Any]]:
        if self.before_values_json:
            try:
                data = json.loads(self.before_values_json)
                if isinstance(data, dict):
                    return data
            except (TypeError, ValueError):
                pass
        return self.before_data if isinstance(self.before_data, dict) else None

    def parsed_after(self) -> Optional[Dict[str, Any]]:
        if self.after_values_json:
            try:
                data = json.loads(self.after_values_json)
                if isinstance(data, dict):
                    return data
            except (TypeError, ValueError):
                pass
        return self.after_data if isinstance(self.after_data, dict) else None

    def __repr__(self) -> str:
        return (
            f"<AuditLog(id={self.id}, action='{self.action_type}', "
            f"user_id={self.user_id}, path='{self.path}')>"
        )


# ---------------------------------------------------------------------------
# Write-once-read-many enforcement (database level)
# ---------------------------------------------------------------------------
_PG_FUNCTION = DDL(
    """
CREATE OR REPLACE FUNCTION audit_logs_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only: UPDATE, DELETE and TRUNCATE are not allowed';
END;
$$ LANGUAGE plpgsql
"""
)
_PG_ROW_TRIGGER = DDL(
    """
CREATE TRIGGER audit_logs_no_update_delete
BEFORE UPDATE OR DELETE ON audit_logs
FOR EACH ROW EXECUTE FUNCTION audit_logs_block_mutation()
"""
)
_PG_TRUNCATE_TRIGGER = DDL(
    """
CREATE TRIGGER audit_logs_no_truncate
BEFORE TRUNCATE ON audit_logs
FOR EACH STATEMENT EXECUTE FUNCTION audit_logs_block_mutation()
"""
)

_SQLITE_NO_UPDATE = DDL(
    """
CREATE TRIGGER IF NOT EXISTS audit_logs_no_update
BEFORE UPDATE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'audit_logs is append-only: UPDATE is not allowed');
END
"""
)
_SQLITE_NO_DELETE = DDL(
    """
CREATE TRIGGER IF NOT EXISTS audit_logs_no_delete
BEFORE DELETE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'audit_logs is append-only: DELETE is not allowed');
END
"""
)

# The triggers are created right after the table, in this order.
for _ddl in (_PG_FUNCTION, _PG_ROW_TRIGGER, _PG_TRUNCATE_TRIGGER):
    event.listen(
        AuditLog.__table__, "after_create", _ddl.execute_if(dialect="postgresql")
    )
for _ddl in (_SQLITE_NO_UPDATE, _SQLITE_NO_DELETE):
    event.listen(AuditLog.__table__, "after_create", _ddl.execute_if(dialect="sqlite"))
