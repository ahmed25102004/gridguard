"""
GridGuard Backend - Data & Concept Drift Monitoring API Router (Sprint 7, Student 3)

Endpoints (Admin & Engineer only, tenant-scoped by substation):
  GET  /api/v1/drift/config          - Active thresholds & live buffer size
  GET  /api/v1/drift/runs            - Paginated historical drift runs
  GET  /api/v1/drift/runs/latest     - Latest drift run with per-feature metrics
  GET  /api/v1/drift/trend           - Longitudinal trend points for dashboard chart
  POST /api/v1/drift/run-now         - Trigger immediate evaluation (logged to AuditLog)
  GET  /api/v1/drift/report.png      - Download Matplotlib executive report (PNG)
  GET  /api/v1/drift/report.pdf      - Download Matplotlib executive report (PDF)
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
import httpx
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..models.drift_run import DriftRun
from ..models.user import User
from ..schemas.drift import (
    DriftConfigResponse,
    DriftFeatureMetricResponse,
    DriftRunDetailResponse,
    DriftRunNowRequest,
    DriftRunSummaryResponse,
    DriftTrendPointResponse,
)
from ..services.audit_service import extract_client_ip, record_audit_event
from ..services.drift_monitor_service import (
    DriftMonitorService,
    drift_monitor,
    load_drift_config,
)
from .assets import _get_user_substation_scope

ALLOWED_DRIFT_ROLES = {"Admin", "SuperAdmin", "Engineer"}

router = APIRouter(
    prefix="/api/v1/drift",
    tags=["Data & Concept Drift Monitoring"],
)


def get_drift_monitor() -> DriftMonitorService:
    return drift_monitor


def require_drift_access(current_user: User = Depends(get_current_user)) -> User:
    role_name = getattr(current_user.role, "name", None)
    if not current_user.is_active or role_name not in ALLOWED_DRIFT_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Access forbidden: Data Drift Monitoring requires Admin or Engineer role. "
                f"Current role: '{role_name}'."
            ),
        )
    return current_user


def _resolve_scope(
    current_user: User,
    scope_type: Optional[str],
    substation_id: Optional[int],
) -> tuple[Optional[str], Optional[int]]:
    """
    Enforce tenant isolation:
      * Admin / SuperAdmin can query 'fleet' or any 'substation'.
      * Substation-scoped Engineer can ONLY query their assigned substation.
    """
    user_sub_scope = _get_user_substation_scope(current_user)
    if user_sub_scope is not None:
        if scope_type == "fleet":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tenant violation: Fleet-wide drift reports require Admin role.",
            )
        if substation_id is not None and substation_id != user_sub_scope:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tenant violation: Cannot access drift data outside assigned substation.",
            )
        return "substation", user_sub_scope
    return scope_type, substation_id


def _to_detail_response(run: DriftRun) -> DriftRunDetailResponse:
    raw: Dict[str, Any] = {}
    if run.raw_report_json:
        try:
            raw = json.loads(run.raw_report_json)
        except Exception:
            raw = {}
    thresholds = None
    if run.thresholds_json:
        try:
            thresholds = json.loads(run.thresholds_json)
        except Exception:
            thresholds = None

    summary = DriftRunSummaryResponse.model_validate(run)
    return DriftRunDetailResponse(
        **summary.model_dump(),
        feature_metrics=[DriftFeatureMetricResponse.model_validate(m) for m in run.feature_metrics],
        thresholds=thresholds or raw.get("thresholds"),
        notes=list(raw.get("notes") or []),
        warnings=list(raw.get("drift_warnings") or []),
    )


def _apply_scope_filter(query, scope_type: Optional[str], substation_id: Optional[int]):
    if scope_type:
        query = query.filter(DriftRun.scope_type == scope_type)
    if substation_id is not None:
        query = query.filter(DriftRun.substation_id == substation_id)
    return query


@router.get("/config", response_model=DriftConfigResponse)
def get_drift_configuration(
    current_user: User = Depends(require_drift_access),
    monitor: DriftMonitorService = Depends(get_drift_monitor),
) -> DriftConfigResponse:
    cfg = load_drift_config()
    return DriftConfigResponse(
        enabled=cfg.enabled,
        window_size=cfg.window_size,
        window_minutes=cfg.window_minutes,
        min_samples=cfg.min_samples,
        ks_pvalue_threshold=cfg.ks_pvalue_threshold,
        psi_threshold=cfg.psi_threshold,
        min_labels=cfg.min_labels,
        concept_brier_delta=cfg.concept_brier_delta,
        buffered_readings=monitor.buffered_readings,
    )


@router.get("/runs", response_model=List[DriftRunSummaryResponse])
def list_drift_runs(
    scope_type: Optional[str] = Query(default=None, pattern="^(fleet|substation)$"),
    substation_id: Optional[int] = Query(default=None, ge=1),
    limit: int = Query(default=30, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_drift_access),
) -> List[DriftRunSummaryResponse]:
    eff_scope, eff_sub = _resolve_scope(current_user, scope_type, substation_id)
    q = _apply_scope_filter(db.query(DriftRun), eff_scope, eff_sub)
    rows = q.order_by(DriftRun.created_at.desc(), DriftRun.id.desc()).limit(limit).all()
    return [DriftRunSummaryResponse.model_validate(r) for r in rows]


@router.get("/runs/latest", response_model=Optional[DriftRunDetailResponse])
def get_latest_drift_run(
    scope_type: Optional[str] = Query(default=None, pattern="^(fleet|substation)$"),
    substation_id: Optional[int] = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_drift_access),
) -> Optional[DriftRunDetailResponse]:
    eff_scope, eff_sub = _resolve_scope(current_user, scope_type, substation_id)
    q = _apply_scope_filter(db.query(DriftRun), eff_scope, eff_sub)
    row = q.order_by(DriftRun.created_at.desc(), DriftRun.id.desc()).first()
    if row is None:
        return None
    return _to_detail_response(row)


@router.get("/trend", response_model=List[DriftTrendPointResponse])
def get_drift_trend(
    scope_type: Optional[str] = Query(default=None, pattern="^(fleet|substation)$"),
    substation_id: Optional[int] = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_drift_access),
) -> List[DriftTrendPointResponse]:
    eff_scope, eff_sub = _resolve_scope(current_user, scope_type, substation_id)
    q = _apply_scope_filter(db.query(DriftRun), eff_scope, eff_sub)
    rows = q.order_by(DriftRun.created_at.desc(), DriftRun.id.desc()).limit(limit).all()
    rows.reverse()
    return [
        DriftTrendPointResponse(
            id=r.id,
            report_id=r.report_id,
            created_at=r.created_at,
            status=r.status,
            n_readings=r.n_readings,
            drifted_features_count=r.drifted_features_count,
            max_ks_statistic=r.max_ks_statistic,
            max_psi=r.max_psi,
            concept_drift_status=r.concept_drift_status,
            concept_brier_delta=r.concept_brier_delta,
        )
        for r in rows
    ]


@router.post("/run-now", response_model=DriftRunDetailResponse, status_code=status.HTTP_201_CREATED)
def trigger_drift_evaluation_now(
    payload: DriftRunNowRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_drift_access),
    monitor: DriftMonitorService = Depends(get_drift_monitor),
) -> DriftRunDetailResponse:
    eff_scope, eff_sub = _resolve_scope(current_user, payload.scope_type, payload.substation_id)
    scope_type = eff_scope or ("substation" if eff_sub is not None else "fleet")
    if scope_type == "substation" and eff_sub is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="substation_id is required when scope_type='substation'.",
        )

    try:
        run = monitor.evaluate_scope(
            db,
            scope_type=scope_type,
            substation_id=eff_sub,
            window_size=payload.window_size,
            trigger_source="manual",
            triggered_by_id=current_user.id,
        )
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"AI drift service returned error ({exc.response.status_code}).",
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI drift monitoring service is unreachable.",
        ) from exc

    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="DRIFT_EVALUATION_RUN",
        substation_id=run.substation_id,
        ip_address=extract_client_ip(request),
        after_values={
            "report_id": run.report_id,
            "scope_type": run.scope_type,
            "substation_id": run.substation_id,
            "status": run.status,
            "n_readings": run.n_readings,
            "drifted_features_count": run.drifted_features_count,
        },
        details=(
            f"Manual drift evaluation ({run.scope_label}): status={run.status}, "
            f"readings={run.n_readings}, warnings={run.drifted_features_count}"
        ),
    )
    return _to_detail_response(run)


def _render_report_download(
    *,
    fmt: str,
    scope_type: Optional[str],
    substation_id: Optional[int],
    run_id: Optional[int],
    db: Session,
    current_user: User,
    monitor: DriftMonitorService,
) -> Response:
    eff_scope, eff_sub = _resolve_scope(current_user, scope_type, substation_id)
    if run_id is not None:
        run = db.query(DriftRun).filter(DriftRun.id == run_id).first()
        if run is None:
            raise HTTPException(status_code=404, detail=f"Drift run #{run_id} not found.")
        if eff_sub is not None and run.substation_id != eff_sub:
            raise HTTPException(status_code=403, detail="Tenant violation: Drift run belongs to another substation.")
    else:
        q = _apply_scope_filter(db.query(DriftRun), eff_scope, eff_sub)
        run = q.order_by(DriftRun.created_at.desc(), DriftRun.id.desc()).first()
        if run is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No drift evaluation run exists yet. Click 'Run Now' to generate one.",
            )

    if not run.raw_report_json:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Stored drift run does not contain full report metadata for rendering.",
        )

    report_payload = json.loads(run.raw_report_json)
    hist_q = _apply_scope_filter(db.query(DriftRun), run.scope_type, run.substation_id)
    hist_rows = hist_q.order_by(DriftRun.created_at.desc(), DriftRun.id.desc()).limit(30).all()
    hist_rows.reverse()
    history_points = [
        {
            "generated_at": r.created_at.isoformat(),
            "status": r.status,
            "max_ks_statistic": r.max_ks_statistic,
            "max_psi": r.max_psi,
            "drifted_features_count": r.drifted_features_count,
        }
        for r in hist_rows
    ]

    try:
        rendered = monitor.render_executive_report(report_payload, history_points, fmt=fmt)
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI service is unreachable for executive report rendering.",
        ) from exc

    media = "application/pdf" if fmt == "pdf" else "image/png"
    return Response(
        content=rendered,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="gridguard_drift_{run.report_id}.{fmt}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/report.png", summary="Download Executive Drift Report (Matplotlib PNG)")
def download_drift_report_png(
    scope_type: Optional[str] = Query(default=None, pattern="^(fleet|substation)$"),
    substation_id: Optional[int] = Query(default=None, ge=1),
    run_id: Optional[int] = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_drift_access),
    monitor: DriftMonitorService = Depends(get_drift_monitor),
) -> Response:
    return _render_report_download(
        fmt="png",
        scope_type=scope_type,
        substation_id=substation_id,
        run_id=run_id,
        db=db,
        current_user=current_user,
        monitor=monitor,
    )


@router.get("/report.pdf", summary="Download Executive Drift Report (Matplotlib PDF)")
def download_drift_report_pdf(
    scope_type: Optional[str] = Query(default=None, pattern="^(fleet|substation)$"),
    substation_id: Optional[int] = Query(default=None, ge=1),
    run_id: Optional[int] = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_drift_access),
    monitor: DriftMonitorService = Depends(get_drift_monitor),
) -> Response:
    return _render_report_download(
        fmt="pdf",
        scope_type=scope_type,
        substation_id=substation_id,
        run_id=run_id,
        db=db,
        current_user=current_user,
        monitor=monitor,
    )
