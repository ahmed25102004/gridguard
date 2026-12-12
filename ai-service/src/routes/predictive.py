"""
GridGuard AI - Predictive Maintenance Anomaly Detection & Synergy Bridge Router (Sprint 5)
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)

Exposes REST endpoints for:
  1. POST /predictive/detect       — Sub-20ms multivariate Isolation Forest burst inference
  2. POST /predictive/synergy      — Full Synergy Bridge loop (<1.5s): Telemetry Spike ->
                                     Anomaly Alert -> Verified OEM RAG Manual Citations
  3. GET  /predictive/model/status — Isolation Forest calibration metrics (F1, precision, recall)
  4. GET  /predictive/audit        — Audit & observability log of anomaly events + RAG citations
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from ..bridge.synergy_bridge import (
    SynergyAuditRecord,
    SynergyBridgeResult,
    get_synergy_bridge,
)
from ..models.anomaly_detector import (
    ANOMALY_FEATURES,
    AnomalyDetectionResult,
    CalibrationReport,
    DEFAULT_MODEL_ARTIFACT_PATH,
    TelemetryPoint,
    get_anomaly_detector,
)

router = APIRouter(
    prefix="/predictive",
    tags=["Predictive Anomaly Detection & Synergy Bridge"],
)
predictive_router = router


class DetectBurstRequest(BaseModel):
    readings: List[TelemetryPoint] = Field(..., min_length=1, max_length=500)


class DetectBurstResponse(BaseModel):
    total_evaluated: int
    anomalies_detected: int
    burst_inference_ms: float
    results: List[AnomalyDetectionResult]


class SynergyRequest(BaseModel):
    telemetry: TelemetryPoint
    top_k: int = Field(default=3, ge=1, le=6)
    language: str = Field(default="en", pattern="^(en|ar)$")
    use_llm_synthesis: bool = Field(default=False)


class ModelStatusResponse(BaseModel):
    model_type: str = "IsolationForest"
    features: List[str]
    is_trained: bool
    decision_threshold: float
    n_estimators: int
    artifact_path: str
    calibration: Optional[CalibrationReport] = None


class SynergyAuditListResponse(BaseModel):
    total: int
    events: List[SynergyAuditRecord]


class PredictiveEngineManager:
    """Lifecycle warm-up helper ensuring sub-20ms inference and sub-1.5s Synergy Bridge."""

    @classmethod
    def warm_up(cls) -> None:
        detector = get_anomaly_detector()
        # Run one tiny warm-up inference to prime scikit-learn/numpy code paths
        detector.detect(
            {
                "asset_id": "WARMUP-ASSET",
                "temperature_c": 52.0,
                "load_percent": 60.0,
                "sf6_pressure_bar": 6.0,
            }
        )
        get_synergy_bridge()


@router.post(
    "/detect",
    response_model=DetectBurstResponse,
    status_code=status.HTTP_200_OK,
    summary="Detect Multivariate Telemetry Anomalies via Isolation Forest (<20ms)",
)
def detect_telemetry_anomalies(request: DetectBurstRequest) -> DetectBurstResponse:
    detector = get_anomaly_detector()
    results, burst_ms = detector.detect_burst(request.readings)
    anomalies_count = sum(1 for r in results if r.is_anomaly)
    return DetectBurstResponse(
        total_evaluated=len(results),
        anomalies_detected=anomalies_count,
        burst_inference_ms=burst_ms,
        results=results,
    )


@router.post(
    "/synergy",
    response_model=SynergyBridgeResult,
    status_code=status.HTTP_200_OK,
    summary="Execute THE SYNERGY BRIDGE (Telemetry Spike -> Anomaly Alert -> Verified RAG Citations)",
)
def run_synergy_bridge(request: SynergyRequest) -> SynergyBridgeResult:
    bridge = get_synergy_bridge()
    result = bridge.process_telemetry(
        request.telemetry,
        top_k=request.top_k,
        output_language=request.language,
        use_llm_synthesis=request.use_llm_synthesis,
    )
    return result


@router.get(
    "/model/status",
    response_model=ModelStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Get Isolation Forest Anomaly Detector Calibration & Status",
)
def get_predictive_model_status() -> ModelStatusResponse:
    detector = get_anomaly_detector()
    return ModelStatusResponse(
        features=list(ANOMALY_FEATURES),
        is_trained=detector.is_trained,
        decision_threshold=detector.decision_threshold,
        n_estimators=detector.n_estimators,
        artifact_path=str(DEFAULT_MODEL_ARTIFACT_PATH),
        calibration=detector.calibration_report,
    )


@router.get(
    "/audit",
    response_model=SynergyAuditListResponse,
    status_code=status.HTTP_200_OK,
    summary="Query Synergy Bridge Anomaly & Citation Audit Log",
)
def get_synergy_audit_events(
    asset_id: Optional[str] = Query(default=None, max_length=100),
    anomaly_type: Optional[str] = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
) -> SynergyAuditListResponse:
    bridge = get_synergy_bridge()
    events = bridge.get_audit_logs(
        asset_id=asset_id,
        anomaly_type=anomaly_type,
        limit=limit,
    )
    return SynergyAuditListResponse(total=len(events), events=events)
