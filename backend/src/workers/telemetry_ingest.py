from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import json
import logging
import os
import threading
import time
from typing import Any, Callable, Deque, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import insert
from sqlalchemy.orm import Session

from ..database import SessionLocal
from ..models.asset import Asset
from ..models.telemetry import TelemetryReading
from ..services.alert_engine import ThresholdAlertEngine, default_alert_engine

logger = logging.getLogger("gridguard.worker.telemetry_ingest")

DEFAULT_MQTT_TOPIC = os.getenv(
    "MQTT_TELEMETRY_TOPIC",
    "grid/substations/+/feeders/+/assets/+/telemetry",
)

_ALIAS_MAP: Dict[str, tuple[str, ...]] = {
    "asset_id": ("asset_id", "equipment_id", "device_id", "Asset_ID", "assetId"),
    "asset_type": ("asset_type", "Asset_Type", "type"),
    "region": ("region", "Region"),
    "city": ("city", "City"),
    "voltage_rms": ("voltage_rms", "voltage", "voltage_v", "Voltage", "voltageRms"),
    "current_a": ("current_a", "current", "current_rms", "Current"),
    "power_w": ("power_w", "power", "active_power_w", "Power"),
    "temperature_c": (
        "temperature_c",
        "temperature",
        "oil_temp_c",
        "oil_temp",
        "temp_c",
        "Temperature",
    ),
    "load_percent": (
        "load_percent",
        "feeder_load",
        "load",
        "load_percentage",
        "Load_Percentage",
    ),
    "frequency_hz": ("frequency_hz", "frequency", "freq_hz", "freq", "Frequency"),
    "power_factor": ("power_factor", "pf", "cos_phi", "Power_Factor"),
    "sf6_pressure_bar": (
        "sf6_pressure_bar",
        "sf6_pressure",
        "gas_pressure_bar",
        "sf6_bar",
        "sf6_gas_pressure",
    ),
    "health_score": ("health_score", "Health_Score"),
    "failure_probability": ("failure_probability", "Failure_Probability"),
    "timestamp": ("timestamp", "recorded_at", "ts"),
}


def _to_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _parse_timestamp(raw_ts: Any) -> datetime:
    if isinstance(raw_ts, datetime):
        return raw_ts if raw_ts.tzinfo else raw_ts.replace(tzinfo=timezone.utc)
    if isinstance(raw_ts, str) and raw_ts.strip():
        try:
            iso = raw_ts.strip().replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def normalize_telemetry_packet(
    raw: Dict[str, Any],
    *,
    topic: Optional[str] = None,
    default_source: str = "mqtt",
) -> Optional[Dict[str, Any]]:
    """
    Fast-path telemetry normalizer designed for >= 500 msg/s ingestion without
    full Pydantic validation overhead per packet while enforcing field hygiene.
    """
    if not isinstance(raw, dict):
        return None

    resolved: Dict[str, Any] = {}
    for canonical, candidates in _ALIAS_MAP.items():
        for alias in candidates:
            if alias in raw and raw[alias] is not None and raw[alias] != "":
                resolved[canonical] = raw[alias]
                break

    asset_id = str(resolved.get("asset_id") or "AST-ESP32-001").strip()[:100]
    if len(asset_id) < 2:
        return None

    substation_raw = raw.get("substation_id")
    substation_id: Optional[int] = None
    if substation_raw is not None:
        try:
            substation_id = int(substation_raw)
        except (TypeError, ValueError):
            substation_id = None

    return {
        "asset_id": asset_id,
        "asset_type": (
            str(resolved["asset_type"]).strip()[:50]
            if resolved.get("asset_type") is not None
            else None
        ),
        "substation_id": substation_id,
        "region": (
            str(resolved["region"]).strip()[:100]
            if resolved.get("region") is not None
            else None
        ),
        "city": (
            str(resolved["city"]).strip()[:100]
            if resolved.get("city") is not None
            else None
        ),
        "voltage_rms": _to_float(resolved.get("voltage_rms")),
        "current_a": _to_float(resolved.get("current_a")),
        "power_w": _to_float(resolved.get("power_w")),
        "temperature_c": _to_float(resolved.get("temperature_c")),
        "load_percent": _to_float(resolved.get("load_percent")),
        "frequency_hz": _to_float(resolved.get("frequency_hz")),
        "power_factor": _to_float(resolved.get("power_factor")),
        "sf6_pressure_bar": _to_float(resolved.get("sf6_pressure_bar")),
        "health_score": _to_float(resolved.get("health_score")),
        "failure_probability": _to_float(resolved.get("failure_probability")),
        "synthetic_fault": (
            str(raw["synthetic_fault"]).strip()[:80]
            if raw.get("synthetic_fault") is not None
            else None
        ),
        "source": str(raw.get("source") or default_source).strip()[:40],
        "topic": str(raw.get("topic") or topic)[:255] if (raw.get("topic") or topic) else None,
        "recorded_at": _parse_timestamp(resolved.get("timestamp")),
        "raw_payload_json": json.dumps(raw, default=str),
    }


class TelemetryIngestionWorker:
    """
    High-throughput MQTT & batch telemetry ingestion worker.

    Queues incoming sensor packets in memory and commits batches via SQLAlchemy
    Core bulk `insert()` to comfortably exceed 500 messages/second while
    evaluating threshold rules and firing alerts in < 100ms.
    """

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session] = SessionLocal,
        alert_engine: ThresholdAlertEngine = default_alert_engine,
        batch_size: int = 250,
        flush_interval_ms: float = 20.0,
        max_queue_size: int = 50000,
        mqtt_host: Optional[str] = None,
        mqtt_port: Optional[int] = None,
        mqtt_topic: str = DEFAULT_MQTT_TOPIC,
    ) -> None:
        self.session_factory = session_factory
        self.alert_engine = alert_engine
        self.batch_size = max(1, int(batch_size))
        self.flush_interval_sec = max(0.005, float(flush_interval_ms) / 1000.0)
        self.max_queue_size = max(100, int(max_queue_size))

        self.mqtt_host = mqtt_host or os.getenv("MQTT_HOST", "localhost")
        self.mqtt_port = mqtt_port or int(os.getenv("MQTT_PORT", "1883"))
        self.mqtt_username = os.getenv("MQTT_USERNAME", "")
        self.mqtt_password = os.getenv("MQTT_PASSWORD", "")
        self.mqtt_topic = mqtt_topic

        self._queue: Deque[Dict[str, Any]] = deque()
        self._cond = threading.Condition()
        self._flush_done_cond = threading.Condition()
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._mqtt_client: Optional[Any] = None
        self.mqtt_connected: bool = False

        # Asset lookup cache (lowercased asset_id -> (asset_pk, substation_id, asset_type, canonical_code))
        self._asset_cache: Dict[str, tuple[int, Optional[int], Optional[str], str]] = {}
        self._asset_cache_expires_at: float = 0.0

        # Telemetry metrics
        self._stats_lock = threading.Lock()
        self.messages_received: int = 0
        self.messages_persisted: int = 0
        self.batches_committed: int = 0
        self.alerts_emitted: int = 0
        self.dropped_messages: int = 0
        self.errors: int = 0
        self.last_flush_ms: float = 0.0

    def enqueue_message(
        self,
        raw_payload: Dict[str, Any],
        *,
        topic: Optional[str] = None,
        default_source: str = "mqtt",
    ) -> bool:
        """Normalize and queue a single sensor packet cleanly in O(1) time."""
        normalized = normalize_telemetry_packet(
            raw_payload, topic=topic, default_source=default_source
        )
        if normalized is None:
            return False

        with self._cond:
            if len(self._queue) >= self.max_queue_size:
                with self._stats_lock:
                    self.dropped_messages += 1
                return False
            self._queue.append(normalized)
            with self._stats_lock:
                self.messages_received += 1
            if len(self._queue) >= self.batch_size:
                self._cond.notify_all()
            else:
                self._cond.notify()
        return True

    def enqueue_batch(
        self,
        packets: Iterable[Dict[str, Any]],
        *,
        topic: Optional[str] = None,
        default_source: str = "mqtt",
    ) -> int:
        """Queue a batch of telemetry packets with a single lock acquisition."""
        normalized_items: List[Dict[str, Any]] = []
        for pkt in packets:
            item = normalize_telemetry_packet(pkt, topic=topic, default_source=default_source)
            if item is not None:
                normalized_items.append(item)
        if not normalized_items:
            return 0

        accepted = 0
        with self._cond:
            available = max(0, self.max_queue_size - len(self._queue))
            to_push = normalized_items[:available]
            dropped = len(normalized_items) - len(to_push)
            self._queue.extend(to_push)
            accepted = len(to_push)
            with self._stats_lock:
                self.messages_received += accepted
                self.dropped_messages += dropped
            if accepted > 0:
                self._cond.notify_all()
        return accepted

    def on_mqtt_message(self, topic: str, payload_bytes: bytes | str) -> bool:
        """Decode raw MQTT message bytes and push packet into the ingestion queue."""
        try:
            text = (
                payload_bytes.decode("utf-8")
                if isinstance(payload_bytes, (bytes, bytearray))
                else str(payload_bytes)
            )
            data = json.loads(text)
        except Exception as exc:
            logger.warning("Malformed MQTT JSON payload on %s: %s", topic, exc)
            with self._stats_lock:
                self.errors += 1
            return False

        if isinstance(data, list):
            return self.enqueue_batch(data, topic=topic, default_source="mqtt") > 0
        if isinstance(data, dict):
            return self.enqueue_message(data, topic=topic, default_source="mqtt")
        return False

    def _resolve_assets(self, db: Session, batch: List[Dict[str, Any]]) -> None:
        now = time.monotonic()
        if now >= self._asset_cache_expires_at:
            try:
                rows = db.query(
                    Asset.id, Asset.asset_id, Asset.substation_id, Asset.asset_type
                ).all()
                self._asset_cache = {
                    code.lower(): (pk, sub_id, atype, code)
                    for pk, code, sub_id, atype in rows
                }
                self._asset_cache_expires_at = now + 15.0
            except Exception:
                self._asset_cache_expires_at = now + 2.0

        for item in batch:
            cached = self._asset_cache.get(item["asset_id"].lower())
            if cached is not None:
                asset_pk, sub_id, atype, canonical_code = cached
                item["asset_pk"] = asset_pk
                item["asset_id"] = canonical_code
                if item.get("substation_id") is None:
                    item["substation_id"] = sub_id
                if item.get("asset_type") is None:
                    item["asset_type"] = atype
            else:
                item["asset_pk"] = None

    def flush_batch_sync(self, batch: List[Dict[str, Any]]) -> int:
        """
        Persist a single batch cleanly via SQLAlchemy Core bulk insert and evaluate
        real-time threshold alerts immediately.
        """
        if not batch:
            return 0
        t0 = time.perf_counter()
        db = self.session_factory()
        try:
            self._resolve_assets(db, batch)
            emitted_alerts = self.alert_engine.evaluate_batch(
                batch, db=db, commit=False, dispatch=True
            )

            now_utc = datetime.now(timezone.utc)
            reading_rows = [
                {
                    "asset_code": item["asset_id"],
                    "asset_pk": item.get("asset_pk"),
                    "substation_id": item.get("substation_id"),
                    "asset_type": item.get("asset_type"),
                    "region": item.get("region"),
                    "city": item.get("city"),
                    "voltage_rms": item.get("voltage_rms"),
                    "current_a": item.get("current_a"),
                    "power_w": item.get("power_w"),
                    "temperature_c": item.get("temperature_c"),
                    "load_percent": item.get("load_percent"),
                    "frequency_hz": item.get("frequency_hz"),
                    "power_factor": item.get("power_factor"),
                    "sf6_pressure_bar": item.get("sf6_pressure_bar"),
                    "health_score": item.get("health_score"),
                    "failure_probability": item.get("failure_probability"),
                    "synthetic_fault": item.get("synthetic_fault"),
                    "source": item.get("source", "mqtt"),
                    "topic": item.get("topic"),
                    "raw_payload_json": item.get("raw_payload_json"),
                    "recorded_at": item.get("recorded_at", now_utc),
                    "created_at": now_utc,
                }
                for item in batch
            ]
            db.execute(insert(TelemetryReading.__table__), reading_rows)
            db.commit()

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            with self._stats_lock:
                self.messages_persisted += len(reading_rows)
                self.batches_committed += 1
                self.alerts_emitted += len(emitted_alerts)
                self.last_flush_ms = round(elapsed_ms, 2)
            return len(reading_rows)
        except Exception as exc:
            db.rollback()
            with self._stats_lock:
                self.errors += 1
            logger.error("Telemetry batch flush error: %s", exc)
            return 0
        finally:
            db.close()

    def _run_loop(self) -> None:
        while not self._stop_event.is_set() or self._queue:
            batch: List[Dict[str, Any]] = []
            with self._cond:
                if not self._queue and not self._stop_event.is_set():
                    self._cond.wait(timeout=self.flush_interval_sec)
                while self._queue and len(batch) < self.batch_size:
                    batch.append(self._queue.popleft())

            if batch:
                self.flush_batch_sync(batch)

            with self._flush_done_cond:
                self._flush_done_cond.notify_all()

    def flush_now(self, timeout: float = 5.0) -> int:
        """Synchronously drain all queued messages (primarily for deterministic tests)."""
        if self._worker_thread is not None and self._worker_thread.is_alive():
            deadline = time.monotonic() + timeout
            with self._cond:
                self._cond.notify_all()
            with self._flush_done_cond:
                while time.monotonic() < deadline:
                    with self._cond:
                        empty = len(self._queue) == 0
                    if empty and self.messages_persisted >= self.messages_received - self.errors:
                        break
                    self._flush_done_cond.wait(timeout=0.02)
            return self.messages_persisted

        total = 0
        while True:
            batch: List[Dict[str, Any]] = []
            with self._cond:
                while self._queue and len(batch) < self.batch_size:
                    batch.append(self._queue.popleft())
            if not batch:
                break
            total += self.flush_batch_sync(batch)
        return total

    def start(self, *, connect_mqtt: bool = False) -> None:
        """Start background batch flushing thread and optional MQTT subscriber."""
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._stop_event.clear()
        self._worker_thread = threading.Thread(
            target=self._run_loop,
            name="gridguard-telemetry-batch-worker",
            daemon=True,
        )
        self._worker_thread.start()
        if connect_mqtt:
            self.start_mqtt()

    def start_mqtt(self) -> None:
        """Subscribe to MQTT broker telemetry topics asynchronously via paho-mqtt."""
        try:
            import paho.mqtt.client as mqtt

            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"gridguard-telemetry-worker-{os.getpid()}",
            )
            if self.mqtt_username:
                client.username_pw_set(self.mqtt_username, self.mqtt_password)

            def _on_connect(cl, userdata, flags, reason_code, properties=None):
                if reason_code == 0:
                    self.mqtt_connected = True
                    cl.subscribe(self.mqtt_topic, qos=1)
                    logger.info(
                        "Telemetry worker connected to MQTT %s:%s topic=%s",
                        self.mqtt_host,
                        self.mqtt_port,
                        self.mqtt_topic,
                    )
                else:
                    self.mqtt_connected = False

            def _on_disconnect(cl, userdata, flags, reason_code, properties=None):
                self.mqtt_connected = False

            def _on_message(cl, userdata, msg):
                self.on_mqtt_message(msg.topic, msg.payload)

            client.on_connect = _on_connect
            client.on_disconnect = _on_disconnect
            client.on_message = _on_message
            client.reconnect_delay_set(min_delay=1, max_delay=30)
            client.connect_async(self.mqtt_host, self.mqtt_port, keepalive=30)
            client.loop_start()
            self._mqtt_client = client
        except Exception as exc:
            self.mqtt_connected = False
            logger.warning("MQTT subscriber failed to initialize: %s", exc)

    def stop(self, timeout: float = 3.0) -> None:
        """Drain remaining packets cleanly and stop MQTT & batch threads."""
        if self._mqtt_client is not None:
            try:
                self._mqtt_client.loop_stop()
                self._mqtt_client.disconnect()
            except Exception:
                pass
            self._mqtt_client = None
        self.mqtt_connected = False

        self._stop_event.set()
        with self._cond:
            self._cond.notify_all()
        if self._worker_thread is not None:
            self._worker_thread.join(timeout=timeout)
            self._worker_thread = None

    def get_metrics(self) -> Dict[str, Any]:
        with self._cond:
            queue_depth = len(self._queue)
        with self._stats_lock:
            return {
                "messages_received": self.messages_received,
                "messages_persisted": self.messages_persisted,
                "batches_committed": self.batches_committed,
                "alerts_emitted": self.alerts_emitted,
                "dropped_messages": self.dropped_messages,
                "errors": self.errors,
                "queue_depth": queue_depth,
                "last_flush_ms": self.last_flush_ms,
                "mqtt_connected": self.mqtt_connected,
                "mqtt_topic": self.mqtt_topic,
            }


telemetry_ingest_worker = TelemetryIngestionWorker()
