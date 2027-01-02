"""
GridGuard AI - Data & Concept Drift Report Schemas (Sprint 7, Student 3)

Pydantic contracts exchanged between the backend Drift Monitor (window producer)
and the AI-service Drift Detector (stateless statistics engine).
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Dict, List, Optional
import uuid

from pydantic import BaseModel, Field


class DriftStatus(str, Enum):
    STABLE = "STABLE"
    DRIFT = "DRIFT"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


class ConceptDriftStatus(str, Enum):
    STABLE = "STABLE"
    DRIFT = "DRIFT"
    INSUFFICIENT_LABELS = "INSUFFICIENT_LABELS"


class FeatureType(str, Enum):
    CONTINUOUS = "continuous"
    CATEGORICAL = "categorical"
    PREDICTION = "prediction"


class DriftTest(str, Enum):
    KS = "ks"
    PSI = "psi"


class BaselineSource(str, Enum):
    BENCHMARK_CSV = "benchmark_csv"
    SYNTHETIC_REFERENCE = "synthetic_reference"


class DriftReading(BaseModel):
    """Single live telemetry observation inside an evaluation window."""

    asset_type: Optional[str] = Field(default=None, max_length=50)
    temperature_c: Optional[float] = None
    load_percent: Optional[float] = None
    sf6_pressure_bar: Optional[float] = None
    weather_condition: Optional[str] = Field(default=None, max_length=30)
    failure_probability: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class LabeledOutcome(BaseModel):
    """Model prediction paired with the ground-truth outcome from closed Work Orders."""

    predicted_probability: float = Field(..., ge=0.0, le=1.0)
    actual_fault: bool


class DriftThresholds(BaseModel):
    ks_pvalue_threshold: float = Field(default=0.01, gt=0.0, lt=1.0)
    psi_threshold: float = Field(default=0.20, gt=0.0)
    min_samples: int = Field(default=100, ge=10)
    min_labels: int = Field(default=30, ge=5)
    concept_brier_delta: float = Field(default=0.10, gt=0.0)


class DriftWindowRequest(BaseModel):
    scope_type: str = Field(default="fleet", pattern="^(fleet|substation)$")
    scope_id: Optional[int] = None
    scope_label: Optional[str] = Field(default=None, max_length=120)
    window_start: Optional[datetime] = None
    window_end: Optional[datetime] = None
    readings: List[DriftReading] = Field(default_factory=list, max_length=20000)
    labeled_outcomes: List[LabeledOutcome] = Field(default_factory=list, max_length=20000)
    thresholds: Optional[DriftThresholds] = None


class FeatureDriftResult(BaseModel):
    feature: str
    feature_type: FeatureType
    asset_type: Optional[str] = None  # None => global (all asset types)
    test: DriftTest
    status: DriftStatus
    drift_detected: bool = False
    n_reference: int = 0
    n_current: int = 0
    ks_statistic: Optional[float] = None
    p_value: Optional[float] = None
    psi: Optional[float] = None
    reference_mean: Optional[float] = None
    current_mean: Optional[float] = None
    reference_distribution: Optional[Dict[str, float]] = None
    current_distribution: Optional[Dict[str, float]] = None
    baseline_source: BaselineSource = BaselineSource.BENCHMARK_CSV
    message: str = ""


class ConceptDriftResult(BaseModel):
    status: ConceptDriftStatus
    n_labels: int = 0
    n_positive: int = 0
    live_brier: Optional[float] = None
    reference_brier: Optional[float] = None
    brier_delta: Optional[float] = None
    threshold_delta: float = 0.10
    message: str = ""


class DriftWarning(BaseModel):
    """Raised whenever a feature p-value < threshold (KS) or PSI > threshold."""

    feature: str
    asset_type: Optional[str] = None
    test: DriftTest
    severity: str = "WARNING"
    ks_statistic: Optional[float] = None
    p_value: Optional[float] = None
    psi: Optional[float] = None
    message: str


class DriftReport(BaseModel):
    report_id: str = Field(default_factory=lambda: f"DRIFT-{uuid.uuid4().hex[:12].upper()}")
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    scope_type: str = "fleet"
    scope_id: Optional[int] = None
    scope_label: Optional[str] = None
    window_start: Optional[datetime] = None
    window_end: Optional[datetime] = None
    status: DriftStatus
    n_readings: int
    thresholds: DriftThresholds
    features: List[FeatureDriftResult] = Field(default_factory=list)
    prediction_drift: Optional[FeatureDriftResult] = None
    concept_drift: ConceptDriftResult
    drift_warnings: List[DriftWarning] = Field(default_factory=list)
    drifted_features_count: int = 0
    max_ks_statistic: Optional[float] = None
    max_psi: Optional[float] = None
    evaluation_ms: float = 0.0
    notes: List[str] = Field(default_factory=list)


class DriftHistoryPoint(BaseModel):
    generated_at: datetime
    status: DriftStatus
    max_ks_statistic: Optional[float] = None
    max_psi: Optional[float] = None
    drifted_features_count: int = 0


class DriftRenderRequest(BaseModel):
    report: DriftReport
    history: List[DriftHistoryPoint] = Field(default_factory=list, max_length=500)
