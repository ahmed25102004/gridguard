"""
GridGuard Backend - Historical Data & Concept Drift Persistence Models (Sprint 7, Student 3)

Stores every drift evaluation run (`drift_runs`) and its per-feature / per-asset-type
statistical metrics (`drift_feature_metrics`) in PostgreSQL for longitudinal trend analysis,
auditability, and encrypted backup inclusion.
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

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
    from .substation import Substation
    from .user import User


class DriftRun(Base):
    """Summary row for a single Fleet-wide or per-Substation drift evaluation window."""

    __tablename__ = "drift_runs"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    report_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)

    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, default="fleet", index=True)
    substation_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("substations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    scope_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)

    trigger_source: Mapped[str] = mapped_column(String(32), nullable=False, default="scheduled")
    triggered_by_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    window_start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    window_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    n_readings: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    status: Mapped[str] = mapped_column(String(24), nullable=False, default="INSUFFICIENT_DATA", index=True)
    drifted_features_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_ks_statistic: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    max_psi: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    prediction_drift_status: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    prediction_ks_statistic: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    prediction_p_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    concept_drift_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="INSUFFICIENT_LABELS"
    )
    concept_n_labels: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    concept_live_brier: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    concept_reference_brier: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    concept_brier_delta: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    evaluation_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    thresholds_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    raw_report_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    substation: Mapped[Optional["Substation"]] = relationship("Substation", lazy="selectin")
    triggered_by: Mapped[Optional["User"]] = relationship("User", lazy="selectin")
    feature_metrics: Mapped[List["DriftFeatureMetric"]] = relationship(
        "DriftFeatureMetric",
        back_populates="run",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class DriftFeatureMetric(Base):
    """Per-feature (and optional per-Asset_Type) statistical drift measurement."""

    __tablename__ = "drift_feature_metrics"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    drift_run_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("drift_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    feature: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    feature_type: Mapped[str] = mapped_column(String(24), nullable=False)
    asset_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, index=True)
    test: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    drift_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    n_reference: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    n_current: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ks_statistic: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    p_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    psi: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    reference_mean: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    current_mean: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    baseline_source: Mapped[str] = mapped_column(String(32), nullable=False, default="benchmark_csv")
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    run: Mapped["DriftRun"] = relationship("DriftRun", back_populates="feature_metrics")
