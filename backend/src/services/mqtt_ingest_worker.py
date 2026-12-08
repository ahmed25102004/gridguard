import json
import logging
import os
from typing import Any, Optional

from ..database import SessionLocal
from ..schemas.telemetry import TelemetryReadingIn
from .telemetry_service import TelemetryService

logger = logging.getLogger("gridguard.mqtt_ingest")

DEFAULT_MQTT_TOPIC = os.getenv(
    "MQTT_TELEMETRY_TOPIC",
    "grid/substations/+/feeders/+/assets/+/telemetry",
)


class MqttIngestWorker:
    """
    Optional non-blocking EMQX MQTT subscriber that feeds live edge/simulator
    JSON packets into TelemetryService whenever MQTT is enabled & reachable.
    """

    def __init__(self) -> None:
        self.enabled: bool = os.getenv("MQTT_ENABLED", "false").lower() in {
            "1",
            "true",
            "yes",
        }
        self.host: str = os.getenv("MQTT_HOST", "localhost")
        self.port: int = int(os.getenv("MQTT_PORT", "1883"))
        self.username: str = os.getenv("MQTT_USERNAME", "")
        self.password: str = os.getenv("MQTT_PASSWORD", "")
        self.topic: str = DEFAULT_MQTT_TOPIC
        self.connected: bool = False
        self._client: Optional[Any] = None

    def start(self) -> None:
        if not self.enabled:
            logger.info("MQTT ingest worker disabled (set MQTT_ENABLED=true to enable).")
            return
        try:
            import paho.mqtt.client as mqtt

            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"gridguard-backend-ingest-{os.getpid()}",
            )
            if self.username:
                client.username_pw_set(self.username, self.password)

            def _on_connect(cl, userdata, flags, reason_code, properties=None):
                if reason_code == 0:
                    self.connected = True
                    cl.subscribe(self.topic, qos=1)
                    logger.info(
                        "MQTT ingest worker connected to %s:%s subscribed to %s",
                        self.host,
                        self.port,
                        self.topic,
                    )
                else:
                    self.connected = False
                    logger.warning("MQTT connect failed rc=%s", reason_code)

            def _on_disconnect(cl, userdata, flags, reason_code, properties=None):
                self.connected = False

            def _on_message(cl, userdata, msg):
                try:
                    raw = json.loads(msg.payload.decode("utf-8"))
                    if isinstance(raw, dict):
                        raw.setdefault("source", "mqtt")
                        raw.setdefault("topic", msg.topic)
                        reading_in = TelemetryReadingIn.model_validate(raw)
                        with SessionLocal() as db:
                            TelemetryService.ingest_readings(
                                db, [reading_in], default_source="mqtt"
                            )
                except Exception as exc:
                    logger.warning("Failed to ingest MQTT packet from %s: %s", msg.topic, exc)

            client.on_connect = _on_connect
            client.on_disconnect = _on_disconnect
            client.on_message = _on_message
            client.reconnect_delay_set(min_delay=2, max_delay=30)
            client.connect_async(self.host, self.port, keepalive=30)
            client.loop_start()
            self._client = client
        except Exception as exc:
            self.connected = False
            logger.warning("MQTT ingest worker could not start (%s); HTTP/JSON ingest remains active.", exc)

    def stop(self) -> None:
        if self._client is not None:
            try:
                self._client.loop_stop()
                self._client.disconnect()
            except Exception:
                pass
            self._client = None
        self.connected = False


mqtt_worker = MqttIngestWorker()
