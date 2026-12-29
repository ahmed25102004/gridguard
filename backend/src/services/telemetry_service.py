import asyncio
from datetime import datetime, timezone
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..models.asset import Asset
from ..models.telemetry import TelemetryAlert, TelemetryReading
from ..models.work_order import WorkOrder
from .alert_engine import default_alert_engine
from .drift_monitor_service import drift_monitor
from .ml_scoring_service import LiveMLScoringService
from ..schemas.telemetry import (
    TelemetryAlertResponse,
    TelemetryIngestResponse,
    TelemetryReadingIn,
    TelemetryReadingResponse,
)

logger = logging.getLogger("gridguard.telemetry")


class TelemetryBroadcaster:
    """In-memory async pub/sub fan-out for live Server-Sent Events (SSE) telemetry."""

    def __init__(self) -> None:
        self._subscribers: set[tuple[asyncio.Queue, Optional[int], asyncio.AbstractEventLoop]] = set()

    def subscribe(
        self, scoped_substation_id: Optional[int] = None
    ) -> Tuple[asyncio.Queue, asyncio.AbstractEventLoop]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers.add((q, scoped_substation_id, loop))
        return q, loop

    def unsubscribe(
        self, q: asyncio.Queue, scoped_substation_id: Optional[int], loop: asyncio.AbstractEventLoop
    ) -> None:
        self._subscribers.discard((q, scoped_substation_id, loop))

    def publish_reading(
        self,
        reading: TelemetryReadingResponse,
        alerts: List[TelemetryAlertResponse],
    ) -> None:
        if not self._subscribers:
            return
        payload = {
            "type": "telemetry",
            "reading": reading.model_dump(mode="json"),
            "alerts": [a.model_dump(mode="json") for a in alerts],
        }
        for q, scope_sub, loop in list(self._subscribers):
            if scope_sub is not None and reading.substation_id != scope_sub:
                continue
            try:
                def _enqueue(target_q: asyncio.Queue = q, msg: Dict[str, Any] = payload) -> None:
                    if target_q.full():
                        try:
                            target_q.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    try:
                        target_q.put_nowait(msg)
                    except asyncio.QueueFull:
                        pass

                loop.call_soon_threadsafe(_enqueue)
            except Exception:
                self._subscribers.discard((q, scope_sub, loop))


broadcaster = TelemetryBroadcaster()


class TelemetryService:
    """Persists hardware/JSON/MQTT sensor readings, triggers threshold alerts, and serves live queries."""

    @staticmethod
    def _evaluate_thresholds(
        db: Session,
        reading: TelemetryReading,
    ) -> List[TelemetryAlert]:
        candidates: List[tuple[str, str, str, str, Optional[str], Optional[float]]] = []

        if reading.synthetic_fault:
            candidates.append(
                (
                    f"SYNTHETIC_{reading.synthetic_fault.upper()}",
                    "CRITICAL",
                    f"Fault Triggered: {reading.synthetic_fault}",
                    f"{reading.asset_code} reported fault condition '{reading.synthetic_fault}'.",
                    "synthetic_fault",
                    None,
                )
            )

        if reading.temperature_c is not None:
            if reading.temperature_c >= 85.0:
                candidates.append(
                    (
                        "HIGH_OIL_TEMP",
                        "CRITICAL",
                        "Critical Transformer / Oil Temperature",
                        f"{reading.asset_code} top-oil temperature reached {reading.temperature_c:.1f}°C (>= 85°C alarm threshold).",
                        "temperature_c",
                        reading.temperature_c,
                    )
                )
            elif reading.temperature_c >= 75.0:
                candidates.append(
                    (
                        "ELEVATED_OIL_TEMP",
                        "WARNING",
                        "Elevated Oil Temperature",
                        f"{reading.asset_code} temperature reached {reading.temperature_c:.1f}°C (warning >= 75°C).",
                        "temperature_c",
                        reading.temperature_c,
                    )
                )

        if reading.load_percent is not None:
            if reading.load_percent >= 100.0:
                candidates.append(
                    (
                        "OVERLOAD",
                        "CRITICAL",
                        "Asset Overload Detected",
                        f"{reading.asset_code} load reached {reading.load_percent:.1f}% (>= 100% rated capacity).",
                        "load_percent",
                        reading.load_percent,
                    )
                )
            elif reading.load_percent >= 85.0:
                candidates.append(
                    (
                        "HIGH_LOAD",
                        "WARNING",
                        "Sustained High Load",
                        f"{reading.asset_code} load reached {reading.load_percent:.1f}% (warning >= 85%).",
                        "load_percent",
                        reading.load_percent,
                    )
                )

        if reading.voltage_rms is not None and reading.voltage_rms < 1000.0:
            if reading.voltage_rms <= 0.5:
                candidates.append(
                    (
                        "VOLTAGE_LOSS",
                        "CRITICAL",
                        "Zero Voltage / Feeder Outage",
                        f"{reading.asset_code} voltage dropped to {reading.voltage_rms:.1f} V.",
                        "voltage_rms",
                        reading.voltage_rms,
                    )
                )
            elif reading.voltage_rms < 190.0 or reading.voltage_rms > 255.0:
                candidates.append(
                    (
                        "VOLTAGE_ANOMALY",
                        "CRITICAL",
                        "Line Voltage Out of Safe Range",
                        f"{reading.asset_code} measured {reading.voltage_rms:.1f} V (safe LV band: 190–255 V).",
                        "voltage_rms",
                        reading.voltage_rms,
                    )
                )

        if reading.frequency_hz is not None and (
            reading.frequency_hz < 49.5 or reading.frequency_hz > 50.5
        ):
            candidates.append(
                (
                    "FREQ_DEVIATION",
                    "WARNING",
                    "Grid Frequency Deviation",
                    f"{reading.asset_code} grid frequency measured {reading.frequency_hz:.2f} Hz (nominal 50.0 Hz ±0.5 Hz).",
                    "frequency_hz",
                    reading.frequency_hz,
                )
            )

        if reading.health_score is not None and reading.health_score <= 35.0:
            candidates.append(
                (
                    "LOW_HEALTH_SCORE",
                    "CRITICAL",
                    "Critical Asset Health Degradation",
                    f"{reading.asset_code} health score dropped to {reading.health_score:.1f}%.",
                    "health_score",
                    reading.health_score,
                )
            )

        raised: List[TelemetryAlert] = []
        for rule_code, severity, title, message, metric_name, metric_val in candidates:
            existing = (
                db.query(TelemetryAlert)
                .filter(
                    TelemetryAlert.asset_code == reading.asset_code,
                    TelemetryAlert.rule_code == rule_code,
                    TelemetryAlert.acknowledged.is_(False),
                )
                .first()
            )
            if existing is not None:
                existing.reading_id = reading.id
                existing.severity = severity
                existing.message = message
                existing.metric_value = metric_val
                existing.updated_at = datetime.now(timezone.utc)
                raised.append(existing)
            else:
                alert = TelemetryAlert(
                    asset_code=reading.asset_code,
                    asset_pk=reading.asset_pk,
                    substation_id=reading.substation_id,
                    reading_id=reading.id,
                    rule_code=rule_code,
                    severity=severity,
                    title=title,
                    message=message,
                    metric_name=metric_name,
                    metric_value=metric_val,
                    acknowledged=False,
                )
                db.add(alert)
                raised.append(alert)

        return raised

    @classmethod
    def ingest_readings(
        cls,
        db: Session,
        items: List[TelemetryReadingIn],
        *,
        default_source: str = "http_json",
        scoped_substation_id: Optional[int] = None,
    ) -> TelemetryIngestResponse:
        """Persists one or more normalized telemetry packets and evaluates threshold alerts."""
        if not items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No telemetry readings provided.",
            )

        saved_readings: List[TelemetryReading] = []
        saved_alerts: List[TelemetryAlert] = []

        for item in items:
            clean_code = item.asset_id.strip()
            matched_asset = (
                db.query(Asset)
                .filter(func.lower(Asset.asset_id) == clean_code.lower())
                .first()
            )
            resolved_substation_id = (
                matched_asset.substation_id
                if matched_asset is not None
                else item.substation_id
            )
            if (
                scoped_substation_id is not None
                and resolved_substation_id is not None
                and resolved_substation_id != scoped_substation_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Tenant violation: Cannot ingest telemetry for assets outside assigned substation.",
                )
            if scoped_substation_id is not None and resolved_substation_id is None:
                resolved_substation_id = scoped_substation_id

            canonical_code = matched_asset.asset_id if matched_asset else clean_code

            computed_health = item.health_score
            computed_failure_prob = item.failure_probability
            if computed_health is None or computed_failure_prob is None:
                recent_rows = (
                    db.query(TelemetryReading.temperature_c, TelemetryReading.load_percent)
                    .filter(TelemetryReading.asset_code == canonical_code)
                    .order_by(TelemetryReading.recorded_at.desc())
                    .limit(30)
                    .all()
                )
                recent_temps = [r[0] for r in recent_rows if r[0] is not None]
                recent_loads = [r[1] for r in recent_rows if r[1] is not None]
                ml_score = LiveMLScoringService.score_reading(
                    asset_code=canonical_code,
                    asset_type=item.asset_type
                    or (matched_asset.asset_type if matched_asset else None),
                    voltage_rms=item.voltage_rms,
                    current_a=item.current_a,
                    temperature_c=item.temperature_c,
                    load_percent=item.load_percent,
                    frequency_hz=item.frequency_hz,
                    sf6_pressure_bar=item.sf6_pressure_bar,
                    recent_temperatures=recent_temps,
                    recent_loads=recent_loads,
                )
                if computed_health is None:
                    computed_health = ml_score.health_score
                if computed_failure_prob is None:
                    computed_failure_prob = ml_score.failure_probability

            if matched_asset is not None and computed_health is not None:
                matched_asset.health_score = computed_health

            reading = TelemetryReading(
                asset_code=canonical_code,
                asset_pk=matched_asset.id if matched_asset else None,
                substation_id=resolved_substation_id,
                asset_type=item.asset_type
                or (matched_asset.asset_type if matched_asset else None),
                region=item.region,
                city=item.city,
                weather_condition=item.weather_condition,
                voltage_rms=item.voltage_rms,
                current_a=item.current_a,
                power_w=item.power_w,
                temperature_c=item.temperature_c,
                load_percent=item.load_percent,
                frequency_hz=item.frequency_hz,
                power_factor=item.power_factor,
                sf6_pressure_bar=item.sf6_pressure_bar,
                health_score=computed_health,
                failure_probability=computed_failure_prob,
                synthetic_fault=item.synthetic_fault,
                source=(item.source or default_source).strip()[:40],
                topic=item.topic,
                raw_payload_json=json.dumps(item.model_dump(mode="json")),
                recorded_at=item.timestamp or datetime.now(timezone.utc),
            )
            db.add(reading)
            db.flush()

            alerts_for_row = cls._evaluate_thresholds(db, reading)
            saved_readings.append(reading)
            saved_alerts.extend(alerts_for_row)

        db.commit()
        for r in saved_readings:
            db.refresh(r)
        for a in saved_alerts:
            db.refresh(a)

        reading_dtos = [TelemetryReadingResponse.model_validate(r) for r in saved_readings]
        alert_dtos = [TelemetryAlertResponse.model_validate(a) for a in saved_alerts]

        for r_dto in reading_dtos:
            matching_alerts = [a for a in alert_dtos if a.reading_id == r_dto.id]
            broadcaster.publish_reading(r_dto, matching_alerts)

        # Forward to Sprint 5 real-time threshold AlertEngine (WebSocket + Redis Pub/Sub fan-out)
        try:
            default_alert_engine.evaluate_batch(
                [
                    {
                        "asset_id": r.asset_code,
                        "asset_pk": r.asset_pk,
                        "asset_type": r.asset_type,
                        "substation_id": r.substation_id,
                        "reading_id": r.id,
                        "temperature_c": r.temperature_c,
                        "load_percent": r.load_percent,
                        "sf6_pressure_bar": r.sf6_pressure_bar,
                        "voltage_rms": r.voltage_rms,
                        "frequency_hz": r.frequency_hz,
                        "health_score": r.health_score,
                    }
                    for r in saved_readings
                ],
                db=db,
                commit=True,
                dispatch=True,
            )
        except Exception as exc:
            logger.warning("AlertEngine real-time evaluation skipped: %s", exc)

        # Non-blocking background Data & Concept Drift evaluation trigger (Sprint 7)
        try:
            drift_monitor.record_ingested_readings(len(saved_readings))
        except Exception as exc:
            logger.warning("Background drift monitor trigger skipped: %s", exc)

        return TelemetryIngestResponse(
            ingested_count=len(reading_dtos),
            alerts_triggered=len(alert_dtos),
            readings=reading_dtos,
            alerts=alert_dtos,
        )

    @staticmethod
    def _apply_scope_to_query(
        query: Any,
        model: Any,
        *,
        substation_id: Optional[int],
        scoped_substation_id: Optional[int],
        technician_user_id: Optional[int],
        db: Session,
    ) -> Any:
        effective_sub = (
            scoped_substation_id if scoped_substation_id is not None else substation_id
        )
        if effective_sub is not None:
            query = query.filter(
                or_(model.substation_id == effective_sub, model.substation_id.is_(None))
                if scoped_substation_id is None
                else model.substation_id == effective_sub
            )
        if technician_user_id is not None:
            assigned_codes = [
                row[0]
                for row in db.query(WorkOrder.equipment_id)
                .filter(
                    WorkOrder.assigned_to_id == technician_user_id,
                    WorkOrder.equipment_id.isnot(None),
                )
                .distinct()
                .all()
            ]
            query = (
                query.filter(model.asset_code.in_(assigned_codes))
                if assigned_codes
                else query.filter(model.id == -1)
            )
        return query

    @classmethod
    def get_latest_per_asset(
        cls,
        db: Session,
        *,
        substation_id: Optional[int] = None,
        asset_code: Optional[str] = None,
        limit: int = 50,
        scoped_substation_id: Optional[int] = None,
        technician_user_id: Optional[int] = None,
    ) -> List[TelemetryReadingResponse]:
        query = db.query(TelemetryReading)
        query = cls._apply_scope_to_query(
            query,
            TelemetryReading,
            substation_id=substation_id,
            scoped_substation_id=scoped_substation_id,
            technician_user_id=technician_user_id,
            db=db,
        )
        if asset_code:
            query = query.filter(
                func.lower(TelemetryReading.asset_code) == asset_code.strip().lower()
            )

        rows = (
            query.order_by(TelemetryReading.recorded_at.desc(), TelemetryReading.id.desc())
            .limit(max(limit * 10, 200))
            .all()
        )
        seen: set[str] = set()
        latest: List[TelemetryReadingResponse] = []
        for row in rows:
            key = row.asset_code.upper()
            if key in seen:
                continue
            seen.add(key)
            latest.append(TelemetryReadingResponse.model_validate(row))
            if len(latest) >= limit:
                break
        return latest

    @classmethod
    def get_history(
        cls,
        db: Session,
        *,
        asset_code: Optional[str] = None,
        substation_id: Optional[int] = None,
        limit: int = 60,
        scoped_substation_id: Optional[int] = None,
        technician_user_id: Optional[int] = None,
    ) -> List[TelemetryReadingResponse]:
        query = db.query(TelemetryReading)
        query = cls._apply_scope_to_query(
            query,
            TelemetryReading,
            substation_id=substation_id,
            scoped_substation_id=scoped_substation_id,
            technician_user_id=technician_user_id,
            db=db,
        )
        if asset_code:
            query = query.filter(
                func.lower(TelemetryReading.asset_code) == asset_code.strip().lower()
            )
        rows = (
            query.order_by(TelemetryReading.recorded_at.desc(), TelemetryReading.id.desc())
            .limit(limit)
            .all()
        )
        return [TelemetryReadingResponse.model_validate(r) for r in rows]

    @classmethod
    def list_alerts(
        cls,
        db: Session,
        *,
        substation_id: Optional[int] = None,
        severity: Optional[str] = None,
        include_acknowledged: bool = False,
        limit: int = 50,
        scoped_substation_id: Optional[int] = None,
        technician_user_id: Optional[int] = None,
    ) -> List[TelemetryAlertResponse]:
        query = db.query(TelemetryAlert)
        query = cls._apply_scope_to_query(
            query,
            TelemetryAlert,
            substation_id=substation_id,
            scoped_substation_id=scoped_substation_id,
            technician_user_id=technician_user_id,
            db=db,
        )
        if not include_acknowledged:
            query = query.filter(TelemetryAlert.acknowledged.is_(False))
        if severity:
            query = query.filter(TelemetryAlert.severity == severity.upper())
        alerts = (
            query.order_by(TelemetryAlert.triggered_at.desc(), TelemetryAlert.id.desc())
            .limit(limit)
            .all()
        )
        return [TelemetryAlertResponse.model_validate(a) for a in alerts]

    @classmethod
    def acknowledge_alert(
        cls,
        db: Session,
        *,
        alert_id: int,
        user_id: int,
        work_order_id: Optional[int] = None,
        scoped_substation_id: Optional[int] = None,
    ) -> TelemetryAlertResponse:
        alert = db.query(TelemetryAlert).filter(TelemetryAlert.id == alert_id).first()
        if alert is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Telemetry alert #{alert_id} not found.",
            )
        if (
            scoped_substation_id is not None
            and alert.substation_id is not None
            and alert.substation_id != scoped_substation_id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tenant violation: Alert belongs to another substation.",
            )
        alert.acknowledged = True
        alert.acknowledged_by_id = user_id
        alert.acknowledged_at = datetime.now(timezone.utc)
        if work_order_id is not None:
            alert.work_order_id = work_order_id
        db.commit()
        db.refresh(alert)
        return TelemetryAlertResponse.model_validate(alert)
