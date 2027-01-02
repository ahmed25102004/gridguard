"""
GridGuard AI - Automated ML Retraining & Model Registry REST Routes
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

Exposes:
  - GET  /retraining/status          : Live job state, active production version, 48h drift window & audit chain
  - POST /retraining/trigger-manual  : Trigger isolated background retraining job (202 Accepted)
  - POST /retraining/evaluate-drift  : Evaluate KS drift snapshot against 48h consecutive rule
  - POST /retraining/rollback        : Instant rollback to previous/specified retained production version
  - GET  /retraining/versions        : List versioned model artifacts, validation metrics & dataset hashes
  - GET  /retraining/audit           : List immutable hash-chained transition audit log + integrity check
"""
from __future__ import annotations

import hmac
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status

from ..config import settings
from ..pipeline.retraining_trigger import get_retraining_manager
from ..schemas.retraining import (
    DriftEvaluationRequest,
    DriftEvaluationResponse,
    ManualRetrainingRequest,
    ModelAuditListResponse,
    ModelVersionsListResponse,
    RetrainingStatusResponse,
    RetrainingTriggerResponse,
    RollbackRequest,
    RollbackResponse,
)

router = APIRouter(prefix="/retraining", tags=["ML Retraining Pipeline & Model Registry"])
retraining_router = router


def _verify_retraining_key(
    x_retraining_key: Optional[str] = Header(default=None, alias="X-Retraining-Key"),
) -> None:
    """Enforce optional shared secret `RETRAINING_API_KEY` on mutating endpoints when configured."""
    configured = (settings.RETRAINING_API_KEY or "").strip()
    if not configured:
        return
    if not x_retraining_key or not hmac.compare_digest(x_retraining_key.strip(), configured):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Retraining-Key header.",
        )


@router.get(
    "/status",
    response_model=RetrainingStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="Get Automated ML Retraining Pipeline Status",
)
def get_retraining_status() -> RetrainingStatusResponse:
    """Return isolated worker job progress, active production version, 48h drift state, and audit chain."""
    manager = get_retraining_manager()
    return RetrainingStatusResponse(**manager.get_status())


@router.post(
    "/trigger-manual",
    response_model=RetrainingTriggerResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Manually Trigger Isolated ML Model Retraining",
)
def trigger_manual_retraining(
    payload: Optional[ManualRetrainingRequest] = None,
    _auth: None = Depends(_verify_retraining_key),
) -> RetrainingTriggerResponse:
    """
    Launch an asynchronous ML retraining run inside the isolated worker thread
    without degrading live ONNX inference latency.
    """
    req = payload or ManualRetrainingRequest()
    manager = get_retraining_manager()
    try:
        job = manager.trigger_retraining_async(
            trigger_source="manual",
            actor=req.actor,
            reason=req.reason,
            dataset_path=req.dataset_path,
            max_rows=req.max_rows,
            n_estimators=req.n_estimators,
            random_state=req.random_state,
            export_onnx=req.export_onnx,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    return RetrainingTriggerResponse(
        accepted=True,
        job_id=job.job_id or "",
        status=job.status,
        trigger_source="manual",
        reason=req.reason,
        started_at=job.started_at,
        message="Retraining job accepted and dispatched to isolated worker thread.",
    )


@router.post(
    "/evaluate-drift",
    response_model=DriftEvaluationResponse,
    status_code=status.HTTP_200_OK,
    summary="Evaluate KS Drift Window Against 48-Hour Retraining Trigger Rule",
)
def evaluate_drift_window(
    payload: DriftEvaluationRequest,
    _auth: None = Depends(_verify_retraining_key),
) -> DriftEvaluationResponse:
    """
    Evaluate drifted feature counts or raw telemetry samples using KS two-sample testing.
    Automatically triggers retraining when >= 3 features drift for 48 consecutive hours.
    """
    manager = get_retraining_manager()
    outcome = manager.evaluate_drift_and_maybe_trigger(
        drifted_features=payload.drifted_features,
        current_samples=payload.current_samples,
        reference_samples=payload.reference_samples,
        evaluated_at=payload.evaluated_at,
        auto_trigger=payload.auto_trigger,
        max_rows=payload.max_rows,
    )
    return DriftEvaluationResponse(**outcome.to_dict())


@router.post(
    "/rollback",
    response_model=RollbackResponse,
    status_code=status.HTTP_200_OK,
    summary="Instant Rollback to Retained Production Model Version",
)
def rollback_production_model(
    payload: Optional[RollbackRequest] = None,
    _auth: None = Depends(_verify_retraining_key),
) -> RollbackResponse:
    """Instantly restore a previous retained production model version and hot-reload ONNX Runtime."""
    req = payload or RollbackRequest()
    manager = get_retraining_manager()
    try:
        result = manager.version_manager.rollback(
            target_version_id=req.target_version_id,
            actor=req.actor,
            reason=req.reason,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return RollbackResponse(**result.to_dict())


@router.get(
    "/versions",
    response_model=ModelVersionsListResponse,
    status_code=status.HTTP_200_OK,
    summary="List Registered ML Model Versions & Retention Status",
)
def list_model_versions(
    model_status: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
) -> ModelVersionsListResponse:
    manager = get_retraining_manager()
    versions = manager.registry.list_versions(status=model_status, limit=limit)
    prod = manager.registry.get_production_version()
    retained = manager.version_manager.get_retained_production_versions()
    return ModelVersionsListResponse(
        total=len(versions),
        active_production_version_id=prod.version_id if prod else None,
        retained_on_disk_ids=[r.version_id for r in retained],
        items=[v.to_dict() for v in versions],
    )


@router.get(
    "/audit",
    response_model=ModelAuditListResponse,
    status_code=status.HTTP_200_OK,
    summary="List Immutable Hash-Chained Model Transition Audit Log",
)
def list_model_audit_log(
    limit: int = Query(default=100, ge=1, le=500),
) -> ModelAuditListResponse:
    manager = get_retraining_manager()
    events = manager.registry.list_audit_events(limit=limit)
    chain = manager.registry.verify_audit_chain()
    return ModelAuditListResponse(
        total=len(events),
        audit_chain=chain.to_dict(),
        items=[e.to_dict() for e in events],
    )
