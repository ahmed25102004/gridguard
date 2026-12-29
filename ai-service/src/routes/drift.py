"""
GridGuard AI - Data & Concept Drift Monitoring Router (Sprint 7, Student 3)

  POST /drift/evaluate       - Evaluate a live telemetry window (KS + PSI + concept drift)
  GET  /drift/baseline       - Benchmark reference distribution summary
  GET  /drift/thresholds     - Active alert thresholds (from .env)
  POST /drift/report/render  - Executive Matplotlib report (PNG or PDF)
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Response, status

from ..monitoring.drift_detector import get_drift_detector
from ..monitoring.drift_report_generator import render_executive_report
from ..schemas.drift_report import (
    DriftRenderRequest,
    DriftReport,
    DriftThresholds,
    DriftWindowRequest,
)

router = APIRouter(prefix="/drift", tags=["Data & Concept Drift Monitoring"])
drift_router = router


@router.post(
    "/evaluate",
    response_model=DriftReport,
    summary="Evaluate a streaming telemetry window against the 50,000-record benchmark",
)
def evaluate_drift_window(request: DriftWindowRequest) -> DriftReport:
    try:
        return get_drift_detector().evaluate(request)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


@router.get("/baseline", summary="Benchmark reference distribution summary")
def drift_baseline_summary():
    try:
        return get_drift_detector().baseline.summary()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


@router.get("/thresholds", response_model=DriftThresholds, summary="Active drift alert thresholds")
def drift_thresholds() -> DriftThresholds:
    return get_drift_detector().thresholds


@router.post(
    "/report/render",
    summary="Render the executive Data Drift Report (Matplotlib PNG/PDF)",
    response_class=Response,
)
def render_drift_report(
    request: DriftRenderRequest,
    fmt: str = Query(default="png", pattern="^(png|pdf)$"),
) -> Response:
    content = render_executive_report(request.report, request.history, fmt=fmt)
    media = "application/pdf" if fmt == "pdf" else "image/png"
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f'inline; filename="drift_report_{request.report.report_id}.{fmt}"'},
    )
