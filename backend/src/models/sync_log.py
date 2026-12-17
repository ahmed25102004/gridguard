from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


class ConflictStrategy(str, Enum):
    """Supported bidirectional timestamp conflict resolution policies."""

    HYBRID = "HYBRID"
    LWW = "LWW"
    SERVER_TIMESTAMP_WINS = "SERVER_TIMESTAMP_WINS"


class SyncDirection(str, Enum):
    PULL = "pull"
    PUSH = "push"


class SyncLog(Base):
    """
    Audit and telemetry table tracking every offline-first mobile delta sync session.
    Records exact required columns: device_id, user_id, sync_timestamp,
    records_pulled, records_pushed, and conflicts (+ detailed JSON conflict log).
    """

    __tablename__ = "sync_logs"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    device_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    direction: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SyncDirection.PULL.value, index=True
    )
    sync_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
        index=True,
    )
    records_pulled: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_pushed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    conflicts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    conflict_details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    strategy_used: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ConflictStrategy.HYBRID.value
    )
    payload_compressed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    __table_args__ = (
        Index("ix_sync_logs_device_time", "device_id", "sync_timestamp"),
        Index("ix_sync_logs_user_time", "user_id", "sync_timestamp"),
    )


class SyncMutationLedger(Base):
    """
    Authoritative idempotency ledger guaranteeing that duplicate mobile offline push
    retries (same `idempotency_key`) never create duplicate work orders, work logs,
    or re-apply stale state transitions.
    """

    __tablename__ = "sync_mutation_ledger"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )
    device_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    operation: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_ref: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )


class FieldWorkLog(Base):
    """
    Persisted field technician repair log synced from offline Android `WorkLog` entries.
    """

    __tablename__ = "field_work_logs"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    client_log_id: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )
    work_order_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("work_orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    technician_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    labor_hours: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    repair_actions: Mapped[str] = mapped_column(Text, nullable=False)
    replaced_components: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    client_created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
