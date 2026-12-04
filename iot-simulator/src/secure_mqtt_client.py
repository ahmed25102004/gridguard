"""GridGuard - Sprint 3 / Lane 7: Mutual TLS (mTLS) MQTT client for the IoT simulator.

Security properties enforced by this client:
  * TLS 1.3 only (min = max = TLSv1.3)
  * Server certificate verified against the private CA + hostname check
  * Client X.509 certificate presented (mTLS), one unique cert/key per device
  * Private key must be 0600 on POSIX systems (refuses to start otherwise)
  * Negotiated cipher suite verified after the handshake
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import ssl
import stat
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt

LOGGER = logging.getLogger("gridguard.mtls_client")

# Python's ssl module cannot restrict TLS 1.3 cipher suites, so the allowed set is
# enforced by the broker (mtls_listener.conf) AND verified here after the handshake.
ALLOWED_CIPHERS = frozenset(
    {
        "TLS_AES_256_GCM_SHA384",
        "TLS_CHACHA20_POLY1305_SHA256",
    }
)


class MTLSConfigError(ValueError):
    """Invalid mTLS configuration (missing/insecure certificate files, bad settings)."""


@dataclass(frozen=True)
class MTLSClientConfig:
    host: str
    port: int
    client_id: str
    ca_cert: Path
    client_cert: Path
    client_key: Path
    topic: str
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    keepalive: int = 30
    connect_timeout: float = 10.0

    @classmethod
    def from_env_and_args(cls, args: argparse.Namespace) -> "MTLSClientConfig":
        repo_root = Path(__file__).resolve().parents[2]
        cert_dir = repo_root / "deployments" / "emqx" / "certs"

        client_id = (args.client_id or os.getenv("MQTT_CLIENT_ID", "iot-simulator-01")).strip()
        host = (args.host or os.getenv("MQTT_BROKER_HOST", "localhost")).strip()
        port = args.port if args.port is not None else int(os.getenv("MQTT_BROKER_PORT", "8883"))

        ca_cert = Path(args.ca_cert or os.getenv("CA_CERT_PATH", str(cert_dir / "ca.crt")))
        client_cert = Path(
            args.client_cert
            or os.getenv(
                "CLIENT_CERT_PATH",
                str(cert_dir / "clients" / client_id / f"{client_id}.crt"),
            )
        )
        client_key = Path(
            args.client_key
            or os.getenv(
                "CLIENT_KEY_PATH",
                str(cert_dir / "clients" / client_id / f"{client_id}.key"),
            )
        )

        topic = (
            args.topic
            or os.getenv(
                "MQTT_TOPIC",
                f"grid/substations/default/feeders/default/assets/{client_id}/telemetry",
            )
        ).strip()

        # Broker (Sprint 2) also requires username/password; read from env only,
        # never from the command line (keeps secrets out of shell history).
        username = os.getenv("MQTT_USERNAME") or None
        password = os.getenv("MQTT_PASSWORD") or None

        keepalive = int(os.getenv("MQTT_KEEPALIVE", "30"))
        timeout = float(os.getenv("MQTT_CONNECT_TIMEOUT", "10"))

        if not host:
            raise MTLSConfigError("Broker host must not be empty.")
        if not 1 <= port <= 65535:
            raise MTLSConfigError(f"Invalid MQTT port: {port}")
        if not client_id:
            raise MTLSConfigError("Client ID must not be empty.")
        if not topic:
            raise MTLSConfigError("MQTT topic must not be empty.")
        if keepalive <= 0:
            raise MTLSConfigError("Keepalive must be positive.")
        if timeout <= 0:
            raise MTLSConfigError("Connection timeout must be positive.")
        if password and not username:
            raise MTLSConfigError("MQTT_PASSWORD is set but MQTT_USERNAME is missing.")

        return cls(
            host=host,
            port=port,
            client_id=client_id,
            ca_cert=ca_cert.resolve(),
            client_cert=client_cert.resolve(),
            client_key=client_key.resolve(),
            topic=topic,
            username=username,
            password=password,
            keepalive=keepalive,
            connect_timeout=timeout,
        )


def validate_cert_files(config: MTLSClientConfig) -> None:
    """Check that certificate files exist, are non-empty, and the key is 0600 (POSIX)."""
    for label, path in (
        ("CA certificate", config.ca_cert),
        ("Client certificate", config.client_cert),
        ("Client private key", config.client_key),
    ):
        if not path.is_file():
            raise MTLSConfigError(f"{label} not found: {path}")
        if path.stat().st_size == 0:
            raise MTLSConfigError(f"{label} is empty: {path}")

    if os.name != "nt":
        mode = stat.S_IMODE(config.client_key.stat().st_mode)
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise MTLSConfigError(
                f"Private key permissions are too broad: {oct(mode)}. Expected 0600."
            )


def build_mtls_ssl_context(config: MTLSClientConfig) -> ssl.SSLContext:
    """Create a TLS 1.3-only context that verifies the server and presents our client cert."""
    # cafile given => ONLY our private CA is trusted (system CAs are not loaded).
    context = ssl.create_default_context(
        purpose=ssl.Purpose.SERVER_AUTH,
        cafile=str(config.ca_cert),
    )
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.maximum_version = ssl.TLSVersion.TLSv1_3
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True

    context.load_cert_chain(
        certfile=str(config.client_cert),
        keyfile=str(config.client_key),
    )
    return context


class SecureMQTTClient:
    """paho-mqtt client using mandatory mutual TLS."""

    def __init__(self, config: MTLSClientConfig) -> None:
        self.config = config

        validate_cert_files(config)
        self.ssl_context = build_mtls_ssl_context(config)

        self.connected = False
        self.connect_rc: int | None = None
        self.negotiated_cipher: str | None = None
        self.negotiated_version: str | None = None

        self._connection_event = threading.Event()
        self._loop_started = False

        self._client = self._create_mqtt_client()

    # ------------------------------------------------------------------ setup
    def _create_mqtt_client(self) -> Any:
        if hasattr(mqtt, "CallbackAPIVersion"):  # paho-mqtt >= 2.0
            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=self.config.client_id,
                protocol=mqtt.MQTTv311,
            )
            client.on_connect = self._on_connect_v2
            client.on_disconnect = self._on_disconnect_v2
        else:  # paho-mqtt 1.x
            client = mqtt.Client(
                client_id=self.config.client_id,
                protocol=mqtt.MQTTv311,
            )
            client.on_connect = self._on_connect_v1
            client.on_disconnect = self._on_disconnect_v1

        client.on_connect_fail = self._on_connect_fail

        if self.config.username:
            client.username_pw_set(self.config.username, self.config.password)

        client.tls_set_context(self.ssl_context)
        return client

    # -------------------------------------------------------------- callbacks
    def _on_connect_v2(
        self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any = None
    ) -> None:
        del client, userdata, flags, properties
        code = getattr(reason_code, "value", reason_code)
        self.connect_rc = int(code)
        self.connected = not bool(getattr(reason_code, "is_failure", bool(code)))
        self._connection_event.set()
        LOGGER.info("MQTT connection result: %s", reason_code)

    def _on_disconnect_v2(
        self,
        client: Any,
        userdata: Any,
        disconnect_flags: Any,
        reason_code: Any,
        properties: Any = None,
    ) -> None:
        del client, userdata, disconnect_flags, properties
        self.connected = False
        # A disconnect before CONNACK (e.g. broker rejected our cert) must not wait for timeout.
        self._connection_event.set()
        LOGGER.info("MQTT disconnected: %s", reason_code)

    def _on_connect_v1(self, client: Any, userdata: Any, flags: Any, rc: int) -> None:
        del client, userdata, flags
        self.connect_rc = rc
        self.connected = rc == 0
        self._connection_event.set()
        LOGGER.info("MQTT connection result: %s", rc)

    def _on_disconnect_v1(self, client: Any, userdata: Any, rc: int) -> None:
        del client, userdata
        self.connected = False
        self._connection_event.set()
        LOGGER.info("MQTT disconnected: %s", rc)

    def _on_connect_fail(self, client: Any, userdata: Any) -> None:
        del client, userdata
        self.connected = False
        self._connection_event.set()
        LOGGER.error("MQTT connection attempt failed (TLS handshake or network error).")

    # ------------------------------------------------------------ TLS checks
    def _verify_negotiated_session(self) -> None:
        """Verify TLS version and cipher suite that were actually negotiated."""
        sock = self._client.socket()
        if not isinstance(sock, ssl.SSLSocket):
            raise ConnectionError("MQTT socket is not a TLS socket.")

        version = sock.version()
        cipher = sock.cipher()
        cipher_name = cipher[0] if cipher else None

        self.negotiated_version = version
        self.negotiated_cipher = cipher_name

        if version != "TLSv1.3":
            raise ConnectionError(f"Unexpected TLS version negotiated: {version}")
        if cipher_name not in ALLOWED_CIPHERS:
            raise ConnectionError(f"Cipher suite not allowed: {cipher_name}")

        LOGGER.info("TLS session verified: %s / %s", version, cipher_name)

    # ------------------------------------------------------------- operations
    def connect_and_wait(self) -> bool:
        """Connect and wait for CONNACK. Returns False if rejected, timed out, or insecure."""
        self.connected = False
        self.connect_rc = None
        self._connection_event.clear()

        try:
            result = self._client.connect(
                self.config.host,
                self.config.port,
                keepalive=self.config.keepalive,
            )
            if result != mqtt.MQTT_ERR_SUCCESS:
                raise ConnectionError(f"MQTT connect failed with code {result}")

            self._client.loop_start()
            self._loop_started = True

            if not self._connection_event.wait(timeout=self.config.connect_timeout):
                LOGGER.error("MQTT connection timed out.")
                self.disconnect()
                return False

            if not self.connected:
                LOGGER.error("Broker rejected the connection (rc=%s).", self.connect_rc)
                self.disconnect()
                return False

            self._verify_negotiated_session()

            LOGGER.info(
                "mTLS MQTT connection established with %s:%s as '%s'",
                self.config.host,
                self.config.port,
                self.config.client_id,
            )
            return True

        except Exception:
            self.disconnect()
            raise

    def publish_telemetry(self, payload: dict[str, Any], qos: int = 1) -> bool:
        """Publish a JSON payload and wait for broker acknowledgement."""
        if not self.connected:
            raise RuntimeError("Cannot publish: MQTT client is not connected.")
        if qos not in (0, 1, 2):
            raise ValueError("QoS must be 0, 1, or 2.")

        body = json.dumps(payload, separators=(",", ":"))
        info = self._client.publish(
            topic=self.config.topic,
            payload=body,
            qos=qos,
            retain=False,
        )

        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            LOGGER.error("MQTT publish failed: rc=%s", info.rc)
            return False

        info.wait_for_publish(timeout=self.config.connect_timeout)
        if not info.is_published():
            LOGGER.error("MQTT publish timed out.")
            return False
        return True

    def disconnect(self) -> None:
        """Stop the network loop and disconnect cleanly."""
        try:
            if self.connected:
                self._client.disconnect()
        finally:
            if self._loop_started:
                self._client.loop_stop()
                self._loop_started = False
            self.connected = False


# ------------------------------------------------------------------------ CLI
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="GridGuard mTLS MQTT IoT Client")
    parser.add_argument("--host", default=None, help="Broker hostname (default: localhost)")
    parser.add_argument("--port", type=int, default=None, help="Broker TLS port (default: 8883)")
    parser.add_argument("--client-id", default=None, help="Unique device ID (certificate CN)")
    parser.add_argument("--ca-cert", default=None, help="Path to CA certificate")
    parser.add_argument("--client-cert", default=None, help="Path to client certificate")
    parser.add_argument("--client-key", default=None, help="Path to client private key")
    parser.add_argument("--topic", default=None, help="MQTT telemetry topic")
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Validate certificates and TLS context without connecting.",
    )
    parser.add_argument("--interval", type=float, default=2.0, help="Seconds between messages.")
    parser.add_argument(
        "--count",
        type=int,
        default=1,
        help="Number of messages. Use 0 for continuous publishing.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = parse_args(argv)

    if args.interval <= 0:
        LOGGER.error("Interval must be positive.")
        return 2
    if args.count < 0:
        LOGGER.error("Count cannot be negative.")
        return 2

    try:
        config = MTLSClientConfig.from_env_and_args(args)
        client = SecureMQTTClient(config)
    except (ValueError, OSError, ssl.SSLError) as exc:
        LOGGER.error("mTLS initialization failed: %s", exc)
        return 2

    if args.check_only:
        LOGGER.info("TLS context validated. Client ID: %s", config.client_id)
        LOGGER.info(
            "TLS versions allowed: %s - %s",
            client.ssl_context.minimum_version.name,
            client.ssl_context.maximum_version.name,
        )
        return 0

    try:
        if not client.connect_and_wait():
            return 1

        sent = 0
        while args.count == 0 or sent < args.count:
            payload = {
                "device_id": config.client_id,
                "timestamp": int(time.time()),
                "status": "nominal",
                "sequence": sent + 1,
            }
            if not client.publish_telemetry(payload, qos=1):
                return 1

            sent += 1
            LOGGER.info("Published message %d to %s", sent, config.topic)

            if args.count == 0 or sent < args.count:
                time.sleep(args.interval)
        return 0

    except KeyboardInterrupt:
        LOGGER.info("Interrupted by user.")
        return 0
    except (OSError, ssl.SSLError, RuntimeError, ConnectionError) as exc:
        LOGGER.error("MQTT mTLS error: %s", exc)
        return 1
    finally:
        client.disconnect()


if __name__ == "__main__":
    sys.exit(main())