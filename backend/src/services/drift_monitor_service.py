"""
GridGuard Backend - Asynchronous Data & Concept Drift Monitor Service (Sprint 7, Student 3)

Responsibilities:
  1. Non-blocking ingestion buffer: accumulates telemetry counts in memory and dispatches
     background drift evaluations every `DRIFT_WINDOW_SIZE` readings (default 500) OR every
     `DRIFT_WINDOW_MINUTES` minutes (default 15), whichever comes first — never blocking
     real-time SCADA ingestion.
  2. Window assembly: queries recent `telemetry_readings` (per substation with >= min_samples
     plus fleet-wide) and pairs closed `work_orders` with live `failure_probability` for
     label-based concept drift.
  3. AI-service execution: posts windows to `POST {AI_SERVICE_URL}/drift/evaluate` and
     delegates Matplotlib PNG/PDF rendering to `POST {AI_SERVICE_URL}/drift/report/render`.
  4. Persistence: records `DriftRun` and `DriftFeatureMetric` rows in PostgreSQL.
  5. DriftWarning alerts with cooldown: opens at most ONE active (`acknowledged=False`)
     `TelemetryAlert` per `(drift_asset_code, rule_code)` (and publishes an `AlertPayload`
     to WebSockets/Redis), updates in place while drift persists, and auto-closes when the
     feature returns to `STABLE`.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import uuid

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..models.alert import AlertPayload, AlertSeverity, AlertStatus
from ..models.drift_run import DriftFeatureMetric, DriftRun
from ..models.substation import Substation
from ..models.telemetry import TelemetryAlert, TelemetryReading
from ..models.work_order import WorkOrder, WorkOrderStatus
from .alert_engine import default_alert_engine

logger = logging.getLogger("gridguard.drift_monitor")

_ROUTINE_OUTAGE_WORDS = ("preventive", "routine", "scheduled", "inspection", "calibration")


@dataclass(frozen=True)
class DriftMonitorConfig:
    enabled: bool
    ai_service_url: str
    window_size: int
    window_minutes: int
    min_samples: int
    ks_pvalue_threshold: float
    psi_threshold: float
    min_labels: int
    concept_brier_delta: float


def load_drift_config() -> DriftMonitorConfig:
    def _bool(name: str, default: bool) -> bool:
        raw = os.getenv(name)
        if raw is None:
            return default
        return raw.strip().lower() in {"1", "true", "yes", "on"}

    return DriftMonitorConfig(
        enabled=_bool("DRIFT_ENABLED", True),
        ai_service_url=os.getenv("AI_SERVICE_URL", "http://127.0.0.1:8001").rstrip("/"),
        window_size=max(10, int(os.getenv("DRIFT_WINDOW_SIZE", "500"))),
        window_minutes=max(1, int(os.getenv("DRIFT_WINDOW_MINUTES", "15"))),
        min_samples=max(10, int(os.getenv("DRIFT_MIN_SAMPLES", "100"))),
        ks_pvalue_threshold=float(os.getenv("DRIFT_KS_PVALUE_THRESHOLD", "0.01")),
        psi_threshold=float(os.getenv("DRIFT_PSI_THRESHOLD", "0.20")),
        min_labels=max(5, int(os.getenv("DRIFT_MIN_LABELS", "30"))),
        concept_brier_delta=float(os.getenv("DRIFT_CONCEPT_BRIER_DELTA", "0.10")),
    )


def _rule_code_for_feature(feature: str) -> str:
    clean = feature.strip().upper().replace(" ", "_")
    if clean == "CONCEPT":
        return "CONCEPT_DRIFT"
    return f"DATA_DRIFT_{clean}"[:60]


def _is_fault_work_order(wo: WorkOrder) -> bool:
    cause = (wo.outage_cause or "").strip().lower()
    if cause and not any(word in cause for word in _ROUTINE_OUTAGE_WORDS):
        return True
    if int(wo.affected_customers_count or 0) > 0:
        return True
    return False


class DriftMonitorService:
    """Coordinates non-blocking background drift evaluation, persistence, and alerts."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session] = SessionLocal,
        http_client: Optional[httpx.Client] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._session_factory = session_factory
        self._injected_client = http_client
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._buffered_readings = 0
        self._last_run_monotonic = self._clock()
        self._in_flight = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gridguard-drift")

    @property
    def buffered_readings(self) -> int:
        with self._lock:
            return self._buffered_readings

    def reset_buffer(self) -> None:
        with self._lock:
            self._buffered_readings = 0
            self._last_run_monotonic = self._clock()
            self._in_flight = False

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------ #
    # Non-blocking ingestion hook
    # ------------------------------------------------------------------ #
    def record_ingested_readings(self, count: int) -> bool:
        """
        Called after TelemetryService commits new readings.
        O(1) lock update; schedules background evaluation if threshold reached.
        Returns True if a background evaluation was queued.
        """
        if count <= 0:
            return False
        cfg = load_drift_config()
        if not cfg.enabled:
            return False

        now = self._clock()
        should_trigger = False
        with self._lock:
            self._buffered_readings += count
            elapsed_min = (now - self._last_run_monotonic) / 60.0
            if not self._in_flight and (
                self._buffered_readings >= cfg.window_size
                or (self._buffered_readings > 0 and elapsed_min >= cfg.window_minutes)
            ):
                self._in_flight = True
                self._buffered_readings = 0
                self._last_run_monotonic = now
                should_trigger = True

        if should_trigger:
            try:
                self._executor.submit(self._run_background_cycle)
            except RuntimeError:
                with self._lock:
                    self._in_flight = False
                return False
        return should_trigger

    def _run_background_cycle(self) -> None:
        cfg = load_drift_config()
        db: Optional[Session] = None
        try:
            db = self._session_factory()
            # 1. Per-substation evaluations for substations meeting minimum sample size
            sub_counts = (
                db.query(TelemetryReading.substation_id, func.count(TelemetryReading.id))
                .filter(TelemetryReading.substation_id.isnot(None))
                .group_by(TelemetryReading.substation_id)
                .all()
            )
            for sub_id, total in sub_counts:
                if sub_id is not None and int(total or 0) >= cfg.min_samples:
                    try:
                        self.evaluate_scope(
                            db,
                            scope_type="substation",
                            substation_id=int(sub_id),
                            trigger_source="background_window",
                        )
                    except Exception as exc:
                        logger.warning(
                            "Background drift evaluation failed for substation %s: %s", sub_id, exc
                        )

            # 2. Fleet-wide evaluation
            self.evaluate_scope(
                db,
                scope_type="fleet",
                substation_id=None,
                trigger_source="background_window",
            )
        except Exception as exc:
            logger.warning("Background drift evaluation cycle failed: %s", exc)
        finally:
            if db is not None:
                db.close()
            with self._lock:
                self._in_flight = False

    # ------------------------------------------------------------------ #
    # Window assembly (telemetry + closed Work Order labels)
    # ------------------------------------------------------------------ #
    @staticmethod
    def collect_window(
        db: Session,
        *,
        scope_type: str,
        substation_id: Optional[int],
        window_size: int,
    ) -> Tuple[List[Dict[str, Any]], Optional[datetime], Optional[datetime], str, str]:
        query = db.query(TelemetryReading)
        scope_label = "Fleet-wide (All Substations)"
        drift_asset_code = "DRIFT-FLEET"

        if scope_type == "substation":
            if substation_id is None:
                raise ValueError("substation_id is required when scope_type='substation'")
            query = query.filter(TelemetryReading.substation_id == substation_id)
            sub = db.query(Substation).filter(Substation.id == substation_id).first()
            if sub is not None:
                scope_label = f"{sub.name} ({sub.code})"
                drift_asset_code = f"DRIFT-{sub.code}"[:100]
            else:
                scope_label = f"Substation #{substation_id}"
                drift_asset_code = f"DRIFT-SUB-{substation_id}"

        rows = (
            query.order_by(TelemetryReading.recorded_at.desc(), TelemetryReading.id.desc())
            .limit(window_size)
            .all()
        )
        readings = [
            {
                "asset_type": r.asset_type,
                "temperature_c": r.temperature_c,
                "load_percent": r.load_percent,
                "sf6_pressure_bar": r.sf6_pressure_bar,
                "weather_condition": r.weather_condition,
                "failure_probability": r.failure_probability,
            }
            for r in rows
        ]
        timestamps = [r.recorded_at for r in rows if r.recorded_at is not None]
        window_start = min(timestamps) if timestamps else None
        window_end = max(timestamps) if timestamps else None
        return readings, window_start, window_end, scope_label, drift_asset_code

    @staticmethod
    def collect_labeled_outcomes(
        db: Session,
        *,
        scope_type: str,
        substation_id: Optional[int],
        limit: int = 500,
    ) -> List[Dict[str, Any]]:
        wo_query = db.query(WorkOrder).filter(
            WorkOrder.status.in_([WorkOrderStatus.COMPLETED.value, WorkOrderStatus.VERIFIED.value])
        )
        if scope_type == "substation" and substation_id is not None:
            wo_query = wo_query.filter(WorkOrder.substation_id == substation_id)
        closed_orders = wo_query.order_by(WorkOrder.updated_at.desc()).limit(limit).all()
        if not closed_orders:
            return []

        outcomes: List[Dict[str, Any]] = []
        for wo in closed_orders:
            ref_time = wo.completed_at or wo.completed_date or wo.created_at
            r_query = db.query(TelemetryReading.failure_probability).filter(
                TelemetryReading.failure_probability.isnot(None)
            )
            if wo.asset_id is not None:
                r_query = r_query.filter(TelemetryReading.asset_pk == wo.asset_id)
            elif wo.equipment_id:
                r_query = r_query.filter(
                    func.lower(TelemetryReading.asset_code) == wo.equipment_id.strip().lower()
                )
            else:
                continue

            if ref_time is not None:
                r_query = r_query.filter(TelemetryReading.recorded_at <= ref_time)
            row = r_query.order_by(TelemetryReading.recorded_at.desc()).first()
            if row is None or row[0] is None:
                continue
            outcomes.append(
                {
                    "predicted_probability": float(row[0]),
                    "actual_fault": _is_fault_work_order(wo),
                }
            )
        return outcomes

    # ------------------------------------------------------------------ #
    # AI-service calls
    # ------------------------------------------------------------------ #
    def _post_ai_json(self, path: str, payload: Dict[str, Any], timeout: float = 25.0) -> Dict[str, Any]:
        cfg = load_drift_config()
        url = f"{cfg.ai_service_url}{path}"
        if self._injected_client is not None:
            resp = self._injected_client.post(url, json=payload, timeout=timeout)
        else:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                resp = client.post(url, json=payload)
        resp.raise_for_status()
        return resp.json()

    def render_executive_report(
        self,
        report_payload: Dict[str, Any],
        history_points: List[Dict[str, Any]],
        fmt: str = "png",
    ) -> bytes:
        cfg = load_drift_config()
        url = f"{cfg.ai_service_url}/drift/report/render?fmt={fmt}"
        body = {"report": report_payload, "history": history_points}
        if self._injected_client is not None:
            resp = self._injected_client.post(url, json=body, timeout=30.0)
        else:
            with httpx.Client(timeout=30.0, trust_env=False) as client:
                resp = client.post(url, json=body)
        resp.raise_for_status()
        return resp.content

    def fetch_baseline_summary(self) -> Optional[Dict[str, Any]]:
        cfg = load_drift_config()
        url = f"{cfg.ai_service_url}/drift/baseline"
        try:
            if self._injected_client is not None:
                resp = self._injected_client.get(url, timeout=10.0)
            else:
                with httpx.Client(timeout=10.0, trust_env=False) as client:
                    resp = client.get(url)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            logger.debug("Could not fetch drift baseline summary: %s", exc)
            return None

    # ------------------------------------------------------------------ #
    # Evaluate, persist, and manage DriftWarning alerts with cooldown
    # ------------------------------------------------------------------ #
    def evaluate_scope(
        self,
        db: Session,
        *,
        scope_type: str = "fleet",
        substation_id: Optional[int] = None,
        window_size: Optional[int] = None,
        trigger_source: str = "manual",
        triggered_by_id: Optional[int] = None,
    ) -> DriftRun:
        cfg = load_drift_config()
        effective_window = window_size or cfg.window_size

        readings, w_start, w_end, scope_label, drift_asset_code = self.collect_window(
            db,
            scope_type=scope_type,
            substation_id=substation_id,
            window_size=effective_window,
        )
        labeled = self.collect_labeled_outcomes(
            db,
            scope_type=scope_type,
            substation_id=substation_id,
        )

        request_payload: Dict[str, Any] = {
            "scope_type": scope_type,
            "scope_id": substation_id,
            "scope_label": scope_label,
            "window_start": w_start.isoformat() if w_start else None,
            "window_end": w_end.isoformat() if w_end else None,
            "readings": readings,
            "labeled_outcomes": labeled,
            "thresholds": {
                "ks_pvalue_threshold": cfg.ks_pvalue_threshold,
                "psi_threshold": cfg.psi_threshold,
                "min_samples": cfg.min_samples,
                "min_labels": cfg.min_labels,
                "concept_brier_delta": cfg.concept_brier_delta,
            },
        }
        report = self._post_ai_json("/drift/evaluate", request_payload)

        pred = report.get("prediction_drift") or {}
        concept = report.get("concept_drift") or {}

        run = DriftRun(
            report_id=str(report.get("report_id") or f"DRIFT-{uuid.uuid4().hex[:12].upper()}"),
            scope_type=scope_type,
            substation_id=substation_id,
            scope_label=scope_label,
            trigger_source=trigger_source,
            triggered_by_id=triggered_by_id,
            window_start=w_start,
            window_end=w_end,
            n_readings=int(report.get("n_readings", len(readings))),
            status=str(report.get("status", "INSUFFICIENT_DATA")),
            drifted_features_count=int(report.get("drifted_features_count", 0)),
            max_ks_statistic=report.get("max_ks_statistic"),
            max_psi=report.get("max_psi"),
            prediction_drift_status=pred.get("status"),
            prediction_ks_statistic=pred.get("ks_statistic"),
            prediction_p_value=pred.get("p_value"),
            concept_drift_status=str(concept.get("status", "INSUFFICIENT_LABELS")),
            concept_n_labels=int(concept.get("n_labels", 0)),
            concept_live_brier=concept.get("live_brier"),
            concept_reference_brier=concept.get("reference_brier"),
            concept_brier_delta=concept.get("brier_delta"),
            evaluation_ms=float(report.get("evaluation_ms", 0.0)),
            thresholds_json=json.dumps(report.get("thresholds") or {}),
            raw_report_json=json.dumps(report),
        )
        db.add(run)
        db.flush()

        all_feature_items = list(report.get("features") or [])
        if pred:
            all_feature_items.append(pred)

        for item in all_feature_items:
            db.add(
                DriftFeatureMetric(
                    drift_run_id=run.id,
                    feature=str(item.get("feature", "")),
                    feature_type=str(item.get("feature_type", "continuous")),
                    asset_type=item.get("asset_type"),
                    test=str(item.get("test", "ks")),
                    status=str(item.get("status", "INSUFFICIENT_DATA")),
                    drift_detected=bool(item.get("drift_detected", False)),
                    n_reference=int(item.get("n_reference", 0)),
                    n_current=int(item.get("n_current", 0)),
                    ks_statistic=item.get("ks_statistic"),
                    p_value=item.get("p_value"),
                    psi=item.get("psi"),
                    reference_mean=item.get("reference_mean"),
                    current_mean=item.get("current_mean"),
                    baseline_source=str(item.get("baseline_source", "benchmark_csv")),
                    message=item.get("message"),
                )
            )

        self._sync_drift_alerts(
            db,
            report=report,
            drift_asset_code=drift_asset_code,
            substation_id=substation_id,
            scope_label=scope_label,
            cfg=cfg,
        )

        db.commit()
        db.refresh(run)
        return run

    def _sync_drift_alerts(
        self,
        db: Session,
        *,
        report: Dict[str, Any],
        drift_asset_code: str,
        substation_id: Optional[int],
        scope_label: str,
        cfg: DriftMonitorConfig,
    ) -> List[TelemetryAlert]:
        """
        Cooldown-enforced DriftWarning management:
          * Group warnings by feature so at most ONE active TelemetryAlert exists per
            (drift_asset_code, rule_code).
          * Update existing open alert in place without re-spamming WebSockets.
          * Auto-acknowledge an open DriftWarning once that feature returns to STABLE.
        """
        warnings = list(report.get("drift_warnings") or [])
        grouped_warnings: Dict[str, List[Dict[str, Any]]] = {}
        for w in warnings:
            feat = str(w.get("feature", "unknown"))
            grouped_warnings.setdefault(feat, []).append(w)

        now_utc = datetime.now(timezone.utc)
        ws_payloads: List[AlertPayload] = []
        active_alerts: List[TelemetryAlert] = []

        for feat, items in grouped_warnings.items():
            rule_code = _rule_code_for_feature(feat)
            primary = items[0]
            test_kind = str(primary.get("test", "ks")).lower()
            is_psi = test_kind == "psi"
            metric_val = max(
                (float(w["psi"]) for w in items if w.get("psi") is not None),
                default=max(
                    (float(w["ks_statistic"]) for w in items if w.get("ks_statistic") is not None),
                    default=0.0,
                ),
            ) if is_psi else max(
                (float(w["ks_statistic"]) for w in items if w.get("ks_statistic") is not None),
                default=0.0,
            )
            threshold_val = cfg.psi_threshold if is_psi else cfg.ks_pvalue_threshold
            asset_scopes = [w["asset_type"] for w in items if w.get("asset_type")]
            scope_detail = f" (affected asset types: {', '.join(asset_scopes)})" if asset_scopes else ""
            title = (
                f"DriftWarning: Concept Drift ({scope_label})"
                if feat == "concept"
                else f"DriftWarning: {feat.replace('_', ' ').title()} Shift"
            )
            detail_msgs = " | ".join(str(w.get("message", "")) for w in items[:3])
            message = (
                f"Data/Model Drift Warning (not an immediate hardware fault) in {scope_label}{scope_detail}. "
                f"{detail_msgs}"
            )

            existing = (
                db.query(TelemetryAlert)
                .filter(
                    TelemetryAlert.asset_code == drift_asset_code,
                    TelemetryAlert.rule_code == rule_code,
                    TelemetryAlert.acknowledged.is_(False),
                )
                .first()
            )
            if existing is not None:
                # Cooldown active: refresh existing open warning without spawning duplicates
                existing.message = message
                existing.metric_value = metric_val
                existing.updated_at = now_utc
                active_alerts.append(existing)
            else:
                alert = TelemetryAlert(
                    asset_code=drift_asset_code,
                    asset_pk=None,
                    substation_id=substation_id,
                    reading_id=None,
                    rule_code=rule_code,
                    severity="WARNING",
                    title=title[:160],
                    message=message,
                    metric_name=feat[:60],
                    metric_value=metric_val,
                    acknowledged=False,
                )
                db.add(alert)
                db.flush()
                active_alerts.append(alert)

                eid = str(uuid.uuid4())
                ws_payloads.append(
                    AlertPayload(
                        event_id=eid,
                        alert_uid=eid,
                        alert_id=alert.id,
                        asset_id=drift_asset_code,
                        asset_type="DriftMonitor",
                        substation_id=substation_id,
                        rule_code=rule_code,
                        severity=AlertSeverity.WARNING,
                        status=AlertStatus.ACTIVE,
                        metric_name=feat[:64],
                        metric_value=round(metric_val, 4),
                        threshold=threshold_val,
                        unit="PSI" if is_psi else "KS-D",
                        title=title[:160],
                        message=message,
                        dedup_key=f"{drift_asset_code}:{rule_code}",
                        cooldown_seconds=cfg.window_minutes * 60,
                        triggered_at=now_utc,
                    )
                )

        # Auto-resolve previously open DriftWarnings whose feature is now STABLE
        evaluated_stable_features: set[str] = set()
        all_eval_features = list(report.get("features") or [])
        if report.get("prediction_drift"):
            all_eval_features.append(report["prediction_drift"])
        by_feature_statuses: Dict[str, set[str]] = {}
        for f in all_eval_features:
            by_feature_statuses.setdefault(str(f.get("feature", "")), set()).add(str(f.get("status", "")))
        for feat, statuses in by_feature_statuses.items():
            if "STABLE" in statuses and "DRIFT" not in statuses:
                evaluated_stable_features.add(feat)
        if (report.get("concept_drift") or {}).get("status") == "STABLE":
            evaluated_stable_features.add("concept")

        for feat in evaluated_stable_features:
            rule_code = _rule_code_for_feature(feat)
            stale_open = (
                db.query(TelemetryAlert)
                .filter(
                    TelemetryAlert.asset_code == drift_asset_code,
                    TelemetryAlert.rule_code == rule_code,
                    TelemetryAlert.acknowledged.is_(False),
                )
                .all()
            )
            for stale in stale_open:
                stale.acknowledged = True
                stale.acknowledged_at = now_utc
                stale.updated_at = now_utc

        if ws_payloads:
            try:
                default_alert_engine._publish_realtime(ws_payloads)
            except Exception as exc:
                logger.warning("DriftWarning WebSocket publish skipped: %s", exc)

        return active_alerts


drift_monitor = DriftMonitorService()
