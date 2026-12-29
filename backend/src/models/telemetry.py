from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base

if TYPE_CHECKING:
    from .asset import Asset
    from .substation import Substation
    from .user import User
    from .work_order import WorkOrder


class TelemetryReading(Base):
    """
    Stores live electrical sensor telemetry packets from ESP32 hardware,
    uploaded JSON files, the IoT simulator, or EMQX MQTT subscriptions.
    """

    __tablename__ = "telemetry_readings"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    asset_code: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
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

    asset_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    region: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    weather_condition: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)

    # Core electrical measurements (PZEM-004T v3.0 + DS18B20)
    voltage_rms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    current_a: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    power_w: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    temperature_c: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    load_percent: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    frequency_hz: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    power_factor: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sf6_pressure_bar: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    # Health & diagnostics
    health_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    failure_probability: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    synthetic_fault: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)

    # Provenance
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="http_json")
    topic: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    raw_payload_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    asset: Mapped[Optional["Asset"]] = relationship("Asset", lazy="selectin")
    substation: Mapped[Optional["Substation"]] = relationship(
        "Substation", lazy="selectin"
    )


class TelemetryAlert(Base):
    """
    Threshold and fault alerts automatically raised when incoming hardware
    or JSON telemetry violates safe operating limits.
    """

    __tablename__ = "telemetry_alerts"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    asset_code: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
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

    rule_code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(
        String(20), nullable=False, default="WARNING", index=True
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    metric_name: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    metric_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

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
    work_order_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("work_orders.id", ondelete="SET NULL"),
        nullable=True,
    )

    triggered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    acknowledged_by: Mapped[Optional["User"]] = relationship("User", lazy="selectin")
    work_order: Mapped[Optional["WorkOrder"]] = relationship(
        "WorkOrder", lazy="selectin"
    )
