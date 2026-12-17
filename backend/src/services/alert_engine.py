from __future__ import annotations

from datetime import datetime, timezone
import logging
import operator
import os
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence
import uuid

import redis
from sqlalchemy import insert
from sqlalchemy.orm import Session

from ..models.alert import (
    Alert,
    AlertPayload,
    AlertRuleLimit,
    AlertSeverity,
    AlertStatus,
)

logger = logging.getLogger("gridguard.alert_engine")

ALERT_PUBSUB_CHANNEL = os.getenv("ALERT_PUBSUB_CHANNEL", "gridguard:alerts:events")
DEFAULT_COOLDOWN_SECONDS = int(os.getenv("ALERT_DEDUP_COOLDOWN_SECONDS", "300"))
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

redis_client = redis.Redis.from_url(
    REDIS_URL,
    decode_responses=True,
    socket_connect_timeout=0.25,
    socket_timeout=0.25,
)

_OPERATORS: Dict[str, Callable[[float, float], bool]] = {
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
}

DEFAULT_THRESHOLD_RULES: tuple[AlertRuleLimit, ...] = (
    AlertRuleLimit(
        rule_code="TRANSFORMER_OIL_TEMP_HIGH",
        metric_name="temperature_c",
        operator=">",
        threshold=85.0,
        severity=AlertSeverity.CRITICAL,
        title="Critical Transformer Oil Temperature",
        unit="°C",
        cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
    ),
    AlertRuleLimit(
        rule_code="FEEDER_LOAD_HIGH",
        metric_name="load_percent",
        operator=">",
        threshold=90.0,
        severity=AlertSeverity.CRITICAL,
        title="Critical Feeder Load Exceeded",
        unit="%",
        cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
    ),
    AlertRuleLimit(
        rule_code="SF6_GAS_PRESSURE_LOW",
        metric_name="sf6_pressure_bar",
        operator="<",
        threshold=5.0,
        severity=AlertSeverity.CRITICAL,
        title="Critical Low SF6 Gas Insulation Pressure",
        unit="bar",
        cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
    ),
    AlertRuleLimit(
        rule_code="VOLTAGE_UNDER_LIMIT",
        metric_name="voltage_rms",
        operator="<",
        threshold=190.0,
        severity=AlertSeverity.CRITICAL,
        title="Low Line Voltage Anomaly",
        unit="V",
        cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        max_applicable_value=1000.0,
    ),
    AlertRuleLimit(
        rule_code="VOLTAGE_OVER_LIMIT",
        metric_name="voltage_rms",
        operator=">",
        threshold=255.0,
        severity=AlertSeverity.WARNING,
        title="Over-Voltage Line Anomaly",
        unit="V",
        cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
        max_applicable_value=1000.0,
    ),
    AlertRuleLimit(
        rule_code="GRID_FREQUENCY_LOW",
        metric_name="frequency_hz",
        operator="<",
        threshold=49.5,
        severity=AlertSeverity.WARNING,
        title="Grid Under-Frequency Deviation",
        unit="Hz",
        cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
    ),
    AlertRuleLimit(
        rule_code="GRID_FREQUENCY_HIGH",
        metric_name="frequency_hz",
        operator=">",
        threshold=50.5,
        severity=AlertSeverity.WARNING,
        title="Grid Over-Frequency Deviation",
        unit="Hz",
        cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
    ),
    AlertRuleLimit(
        rule_code="CRITICAL_HEALTH_DEGRADATION",
        metric_name="health_score",
        operator="<",
        threshold=35.0,
        severity=AlertSeverity.CRITICAL,
        title="Critical Asset Health Degradation",
        unit="%",
        cooldown_seconds=DEFAULT_COOLDOWN_SECONDS,
    ),
)

_REDIS_OFFLINE_BACKOFF_SECONDS = 15.0


class ThresholdAlertEngine:
    """
    Evaluates normalized telemetry readings against electrical threshold rules,
    enforces 5-minute alert deduplication via Redis/in-memory TTL locks, and
    publishes standardized AlertPayload events to Redis Pub/Sub and WebSockets.
    """

    def __init__(
        self,
        rules: Optional[Sequence[AlertRuleLimit]] = None,
        *,
        cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS,
        pubsub_channel: str = ALERT_PUBSUB_CHANNEL,
        clock: Optional[Callable[[], float]] = None,
        redis_override: Any = None,
    ) -> None:
        self.rules: tuple[AlertRuleLimit, ...] = tuple(rules or DEFAULT_THRESHOLD_RULES)
        self.cooldown_seconds = cooldown_seconds
        self.pubsub_channel = pubsub_channel
        self._custom_clock = clock is not None
        self._clock: Callable[[], float] = clock or time.monotonic
        self._redis_override = redis_override

        self._lock = threading.Lock()
        self._memory_dedup: Dict[str, float] = {}
        self._redis_offline_until: Dict[int, float] = {}
        self._ws_publishers: List[Callable[[AlertPayload], None]] = []

    def _get_redis(self) -> Any:
        return self._redis_override if self._redis_override is not None else redis_client

    def _is_redis_in_cooldown(self, client: Any) -> bool:
        return time.monotonic() < self._redis_offline_until.get(id(client), 0.0)

    def _mark_redis_offline(self, client: Any) -> None:
        self._redis_offline_until[id(client)] = time.monotonic() + _REDIS_OFFLINE_BACKOFF_SECONDS

    def register_ws_publisher(self, publisher: Callable[[AlertPayload], None]) -> None:
        """Register an in-process real-time publisher (e.g. WebSocket ConnectionManager)."""
        with self._lock:
            if publisher not in self._ws_publishers:
                self._ws_publishers.append(publisher)

    def unregister_ws_publisher(self, publisher: Callable[[AlertPayload], None]) -> None:
        with self._lock:
            if publisher in self._ws_publishers:
                self._ws_publishers.remove(publisher)

    def reset_dedup_cache(self) -> None:
        """Clear local dedup state and test-clock keys (useful in automated tests)."""
        with self._lock:
            self._memory_dedup.clear()
            self._redis_offline_until.clear()

    @staticmethod
    def build_dedup_key(asset_id: str, rule_code: str) -> str:
        return f"{asset_id.strip().upper()}:{rule_code.strip().upper()}"

    def _acquire_dedup_slot(self, dedup_key: str, cooldown_seconds: int) -> bool:
        """
        Return True if the alert is allowed to fire now (not within cooldown window).
        Uses atomic Redis SET EX NX when available, falling back seamlessly to an
        in-memory monotonic TTL guard if Redis is unreachable.
        """
        now = self._clock()
        ttl = max(1, int(cooldown_seconds))
        redis_key = f"gridguard:alert:dedup:{dedup_key}"

        client = self._get_redis()
        if client is not None and not self._is_redis_in_cooldown(client):
            try:
                acquired = client.set(redis_key, f"{now:.6f}", ex=ttl, nx=True)
                if acquired:
                    return True
                if self._custom_clock:
                    prev_raw = client.get(redis_key)
                    if prev_raw is not None and (now - float(prev_raw)) >= ttl:
                        client.set(redis_key, f"{now:.6f}", ex=ttl)
                        return True
                return False
            except (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError, OSError):
                self._mark_redis_offline(client)
            except Exception as exc:
                logger.warning("Unexpected Redis dedup error (%s); using local TTL cache.", exc)

        with self._lock:
            expiry = self._memory_dedup.get(dedup_key)
            if expiry is not None and now < expiry:
                return False
            # Prune expired keys occasionally to keep memory bounded
            if len(self._memory_dedup) > 10000:
                self._memory_dedup = {k: v for k, v in self._memory_dedup.items() if v > now}
            self._memory_dedup[dedup_key] = now + ttl
            return True

    def _publish_realtime(self, payloads: Iterable[AlertPayload]) -> None:
        client = self._get_redis()
        with self._lock:
            publishers = list(self._ws_publishers)

        for payload in payloads:
            # 1. Dispatch immediately to local WebSocket connections (<10ms)
            for pub in publishers:
                try:
                    pub(payload)
                except Exception as exc:
                    logger.warning("WebSocket publisher error: %s", exc)

            # 2. Fan out to Redis Pub/Sub for distributed API workers
            if client is not None and not self._is_redis_in_cooldown(client):
                try:
                    client.publish(self.pubsub_channel, payload.to_ws_json())
                except (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError, OSError):
                    self._mark_redis_offline(client)
                except Exception as exc:
                    logger.warning("Redis Pub/Sub publish failed: %s", exc)

    @staticmethod
    def _extract_field(packet: Any, name: str) -> Any:
        if isinstance(packet, dict):
            return packet.get(name)
        return getattr(packet, name, None)

    def _rule_matches(self, rule: AlertRuleLimit, asset_type: Optional[str], value: Any) -> Optional[float]:
        if value is None:
            return None
        try:
            numeric_val = float(value)
        except (TypeError, ValueError):
            return None

        if rule.asset_types:
            norm_type = (asset_type or "").strip().lower()
            if norm_type not in {t.lower() for t in rule.asset_types}:
                return None

        if rule.max_applicable_value is not None and numeric_val >= rule.max_applicable_value:
            return None
        if rule.min_applicable_value is not None and numeric_val <= rule.min_applicable_value:
            return None

        cmp_fn = _OPERATORS[rule.operator]
        if cmp_fn(numeric_val, rule.threshold):
            return numeric_val
        return None

    def evaluate_packet(
        self,
        packet: Any,
        *,
        dispatch: bool = True,
    ) -> List[AlertPayload]:
        """Evaluate a single reading dictionary or schema against all threshold rules."""
        asset_id = (
            self._extract_field(packet, "asset_id")
            or self._extract_field(packet, "asset_code")
            or "UNKNOWN-ASSET"
        )
        asset_type = self._extract_field(packet, "asset_type")
        substation_id = self._extract_field(packet, "substation_id")
        reading_id = self._extract_field(packet, "reading_id")

        triggered: List[AlertPayload] = []
        now_utc = datetime.now(timezone.utc)

        for rule in self.rules:
            raw_val = self._extract_field(packet, rule.metric_name)
            matched_val = self._rule_matches(rule, asset_type, raw_val)
            if matched_val is None:
                continue

            cooldown = rule.cooldown_seconds if rule.cooldown_seconds else self.cooldown_seconds
            dedup_key = self.build_dedup_key(str(asset_id), rule.rule_code)
            if not self._acquire_dedup_slot(dedup_key, cooldown):
                continue

            unit_suffix = f" {rule.unit}".rstrip() if rule.unit else ""
            eid = str(uuid.uuid4())
            payload = AlertPayload(
                event_id=eid,
                alert_uid=eid,
                asset_id=str(asset_id),
                asset_type=asset_type,
                substation_id=substation_id,
                reading_id=reading_id,
                rule_code=rule.rule_code,
                severity=rule.severity,
                status=AlertStatus.ACTIVE,
                metric_name=rule.metric_name,
                metric_value=matched_val,
                threshold=rule.threshold,
                unit=rule.unit,
                title=rule.title,
                message=(
                    f"{asset_id} {rule.metric_name} = {matched_val:.2f}{unit_suffix} "
                    f"breached limit ({rule.operator} {rule.threshold}{unit_suffix})."
                ),
                dedup_key=dedup_key,
                cooldown_seconds=cooldown,
                triggered_at=now_utc,
            )
            triggered.append(payload)

        if dispatch and triggered:
            self._publish_realtime(triggered)

        return triggered

    def evaluate_batch(
        self,
        packets: Sequence[Any],
        *,
        db: Optional[Session] = None,
        commit: bool = True,
        dispatch: bool = True,
    ) -> List[AlertPayload]:
        """
        High-throughput batch evaluation: triggers immediate real-time notifications
        and optionally bulk-inserts Alert rows via SQLAlchemy Core insert.
        """
        emitted: List[AlertPayload] = []
        for pkt in packets:
            emitted.extend(self.evaluate_packet(pkt, dispatch=False))

        if dispatch and emitted:
            self._publish_realtime(emitted)

        if db is not None and emitted:
            now_utc = datetime.now(timezone.utc)
            rows = [
                {
                    "alert_uid": alert.event_id,
                    "asset_id": alert.asset_id,
                    "asset_pk": self._extract_field(
                        next(
                            (
                                p
                                for p in packets
                                if (
                                    self._extract_field(p, "asset_id")
                                    or self._extract_field(p, "asset_code")
                                )
                                == alert.asset_id
                            ),
                            {},
                        ),
                        "asset_pk",
                    ),
                    "substation_id": alert.substation_id,
                    "reading_id": alert.reading_id,
                    "rule_code": alert.rule_code,
                    "severity": alert.severity.value,
                    "status": alert.status.value,
                    "metric_name": alert.metric_name,
                    "metric_value": alert.metric_value,
                    "threshold": alert.threshold,
                    "unit": alert.unit,
                    "title": alert.title,
                    "message": alert.message,
                    "dedup_key": alert.dedup_key,
                    "cooldown_seconds": alert.cooldown_seconds,
                    "acknowledged": False,
                    "triggered_at": alert.triggered_at,
                    "updated_at": now_utc,
                }
                for alert in emitted
            ]
            db.execute(insert(Alert.__table__), rows)
            if commit:
                db.commit()

        return emitted


default_alert_engine = ThresholdAlertEngine()
