"""
GridGuard Backend - Drift Monitoring API Schemas (Sprint 7, Student 3)
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class DriftFeatureMetricResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    feature: str
    feature_type: str
    asset_type: Optional[str] = None
    test: str
    status: str
    drift_detected: bool
    n_reference: int
    n_current: int
    ks_statistic: Optional[float] = None
    p_value: Optional[float] = None
    psi: Optional[float] = None
    reference_mean: Optional[float] = None
    current_mean: Optional[float] = None
    baseline_source: str = "benchmark_csv"
    message: Optional[str] = None


class DriftRunSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    report_id: str
    scope_type: str
    substation_id: Optional[int] = None
    scope_label: Optional[str] = None
    trigger_source: str
    triggered_by_id: Optional[int] = None
    window_start: Optional[datetime] = None
    window_end: Optional[datetime] = None
    n_readings: int
    status: str
    drifted_features_count: int
    max_ks_statistic: Optional[float] = None
    max_psi: Optional[float] = None
    prediction_drift_status: Optional[str] = None
    prediction_ks_statistic: Optional[float] = None
    prediction_p_value: Optional[float] = None
    concept_drift_status: str
    concept_n_labels: int
    concept_live_brier: Optional[float] = None
    concept_reference_brier: Optional[float] = None
    concept_brier_delta: Optional[float] = None
    evaluation_ms: float
    created_at: datetime


class DriftRunDetailResponse(DriftRunSummaryResponse):
    feature_metrics: List[DriftFeatureMetricResponse] = Field(default_factory=list)
    thresholds: Optional[Dict[str, Any]] = None
    notes: List[str] = Field(default_factory=list)
    warnings: List[Dict[str, Any]] = Field(default_factory=list)


class DriftTrendPointResponse(BaseModel):
    id: int
    report_id: str
    created_at: datetime
    status: str
    n_readings: int
    drifted_features_count: int
    max_ks_statistic: Optional[float] = None
    max_psi: Optional[float] = None
    concept_drift_status: str
    concept_brier_delta: Optional[float] = None


class DriftRunNowRequest(BaseModel):
    scope_type: str = Field(default="fleet", pattern="^(fleet|substation)$")
    substation_id: Optional[int] = Field(default=None, ge=1)
    window_size: Optional[int] = Field(default=None, ge=10, le=20000)


class DriftConfigResponse(BaseModel):
    enabled: bool
    window_size: int
    window_minutes: int
    min_samples: int
    ks_pvalue_threshold: float
    psi_threshold: float
    min_labels: int
    concept_brier_delta: float
    buffered_readings: int
