from datetime import datetime, timezone
from enum import Enum
from typing import Literal, Optional, Tuple
import uuid

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


class AlertSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    WARNING = "WARNING"
    INFO = "INFO"


class AlertStatus(str, Enum):
    ACTIVE = "ACTIVE"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"


class AlertRuleLimit(BaseModel):
    """Configurable electrical metric threshold rule evaluated by AlertEngine."""

    rule_code: str = Field(..., min_length=2, max_length=64)
    metric_name: str = Field(..., min_length=2, max_length=64)
    operator: Literal[">", ">=", "<", "<="]
    threshold: float
    severity: AlertSeverity
    title: str = Field(..., min_length=2, max_length=160)
    unit: str = Field(default="", max_length=16)
    cooldown_seconds: int = Field(default=300, ge=1, le=86400)
    asset_types: Optional[Tuple[str, ...]] = None
    max_applicable_value: Optional[float] = None
    min_applicable_value: Optional[float] = None


class AlertPayload(BaseModel):
    """Standardized real-time alert payload published to Redis Pub/Sub and WebSockets."""

    model_config = ConfigDict(from_attributes=True)

    event_type: str = Field(default="ALERT_TRIGGERED")
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    alert_uid: Optional[str] = None
    alert_id: Optional[int] = None
    asset_id: str = Field(..., min_length=1, max_length=100)
    asset_type: Optional[str] = Field(default=None, max_length=50)
    substation_id: Optional[int] = None
    reading_id: Optional[int] = None
    rule_code: str = Field(..., min_length=2, max_length=64)
    severity: AlertSeverity
    status: AlertStatus = Field(default=AlertStatus.ACTIVE)
    acknowledged: bool = False
    acknowledged_at: Optional[datetime] = None
    metric_name: str = Field(..., min_length=1, max_length=64)
    metric_value: float
    threshold: float
    unit: str = Field(default="", max_length=16)
    title: str
    message: str
    dedup_key: str
    cooldown_seconds: int = Field(default=300, ge=0)
    triggered_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def to_ws_json(self) -> str:
        """Serialize alert strictly as canonical JSON string for WebSocket/PubSub transport."""
        return self.model_dump_json()


class Alert(Base):
    """
    Persisted threshold-breach alert emitted by the real-time telemetry alert engine.
    Kept distinct from legacy `telemetry_alerts` to preserve existing SCADA routes
    while supporting high-throughput batch writes and standardized AlertPayload streams.
    """

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    alert_uid: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        nullable=False,
        index=True,
        default=lambda: str(uuid.uuid4()),
    )
    asset_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    asset_pk: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    substation_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("substations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    reading_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("telemetry_readings.id", ondelete="SET NULL"),
        nullable=True,
    )
    rule_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(
        String(20), nullable=False, default=AlertSeverity.CRITICAL.value, index=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=AlertStatus.ACTIVE.value, index=True
    )
    metric_name: Mapped[str] = mapped_column(String(64), nullable=False)
    metric_value: Mapped[float] = mapped_column(Float, nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=300)

    acknowledged: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )
    acknowledged_by_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    triggered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def to_payload(self) -> AlertPayload:
        """Convert persisted ORM row into the standardized AlertPayload contract."""
        return AlertPayload(
            event_id=self.alert_uid,
            alert_uid=self.alert_uid,
            alert_id=self.id,
            asset_id=self.asset_id,
            substation_id=self.substation_id,
            reading_id=self.reading_id,
            rule_code=self.rule_code,
            severity=AlertSeverity(self.severity),
            status=AlertStatus(self.status),
            acknowledged=bool(self.acknowledged),
            acknowledged_at=self.acknowledged_at,
            metric_name=self.metric_name,
            metric_value=self.metric_value,
            threshold=self.threshold,
            unit=self.unit,
            title=self.title,
            message=self.message,
            dedup_key=self.dedup_key,
            cooldown_seconds=self.cooldown_seconds,
            triggered_at=self.triggered_at,
        )


AlertRecord = Alert
