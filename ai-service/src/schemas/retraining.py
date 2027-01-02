"""Pydantic v2 request and response schemas for Sprint 8 ML Retraining endpoints."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ManualRetrainingRequest(BaseModel):
    """Payload for POST /retraining/trigger-manual."""

    reason: str = Field(
        default="Manual operator retraining trigger",
        min_length=3,
        max_length=400,
    )
    actor: str = Field(default="operator", min_length=2, max_length=120)
    dataset_path: Optional[str] = Field(
        default=None,
        description="Optional explicit dataset path; falls back to configured benchmark CSV.",
    )
    max_rows: Optional[int] = Field(
        default=None,
        ge=200,
        le=500000,
        description="Optional row cap for rapid staging/test retraining runs.",
    )
    n_estimators: int = Field(default=80, ge=10, le=500)
    random_state: int = Field(default=42, ge=0)
    export_onnx: bool = Field(default=True)


class DriftEvaluationRequest(BaseModel):
    """Payload for POST /retraining/evaluate-drift."""

    drifted_features: Optional[List[str]] = Field(
        default=None,
        description="Explicit list of features flagged by upstream KS drift detector.",
    )
    current_samples: Optional[Dict[str, List[float]]] = Field(
        default=None,
        description="Raw streaming continuous telemetry feature samples for KS 2-sample test.",
    )
    reference_samples: Optional[Dict[str, List[float]]] = Field(
        default=None,
        description="Optional reference samples; falls back to 50k benchmark distribution.",
    )
    evaluated_at: Optional[datetime] = Field(
        default=None,
        description="Optional UTC timestamp of evaluation (defaults to current UTC time).",
    )
    auto_trigger: bool = Field(
        default=True,
        description="When true, automatically enqueues isolated retraining upon 48h breach.",
    )
    max_rows: Optional[int] = Field(default=None, ge=200, le=500000)


class RollbackRequest(BaseModel):
    """Payload for POST /retraining/rollback."""

    target_version_id: Optional[str] = Field(
        default=None,
        description="Optional retained production version ID; defaults to immediately previous version.",
    )
    actor: str = Field(default="operator", min_length=2, max_length=120)
    reason: str = Field(
        default="Manual instant rollback via retraining API",
        min_length=3,
        max_length=400,
    )


class RetrainingTriggerResponse(BaseModel):
    """Response returned by POST /retraining/trigger-manual."""

    accepted: bool
    job_id: str
    status: str
    trigger_source: str
    reason: str
    started_at: Optional[str] = None
    message: str


class RetrainingStatusResponse(BaseModel):
    """Observable snapshot returned by GET /retraining/status."""

    job: Dict[str, Any]
    is_running: bool
    active_production_version: Optional[Dict[str, Any]] = None
    retained_production_versions: List[str] = Field(default_factory=list)
    retained_production_count: int = 0
    max_production_versions_retained: int = 3
    rollback_guard_max_f1_drop: float = 0.02
    drift_trigger_config: Dict[str, Any]
    drift_breach_state: Dict[str, Any]
    audit_chain: Dict[str, Any]


class DriftEvaluationResponse(BaseModel):
    """Response returned by POST /retraining/evaluate-drift."""

    evaluated_at: str
    drifted_feature_count: int
    drifted_features: List[str]
    consecutive_hours: float
    min_features_required: int
    hours_required: float
    breach_active: bool
    triggered_retraining: bool
    job_id: Optional[str] = None
    ks_details: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    message: str


class RollbackResponse(BaseModel):
    """Response returned by POST /retraining/rollback."""

    rolled_back: bool
    from_version_id: str
    to_version_id: str
    reason: str
    hot_reloaded: bool
    retained_versions_on_disk: List[str] = Field(default_factory=list)


class ModelVersionsListResponse(BaseModel):
    total: int
    active_production_version_id: Optional[str] = None
    retained_on_disk_ids: List[str] = Field(default_factory=list)
    items: List[Dict[str, Any]]


class ModelAuditListResponse(BaseModel):
    total: int
    audit_chain: Dict[str, Any]
    items: List[Dict[str, Any]]
