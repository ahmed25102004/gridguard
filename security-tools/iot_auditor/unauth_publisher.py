#!/usr/bin/env python3
"""GridGuard - Sprint 5 / Lane 7 / Scenario 3: MQTT attack simulator (unauth_publisher).

Defensive audit tool. It plays the role of an attacker against OUR OWN EMQX broker,
inside the isolated audit docker network, and records whether each defense held.

Attack groups
  controls      positive controls (legit publish must work, otherwise results are meaningless)
  connection    unauthenticated / unauthorised connection attempts
  injection     rogue sensor publishes fabricated telemetry to someone else's topic
  subscription  unauthorised subscriptions (foreign asset, '#', '$SYS/#')

Safety: refuses any target that is not loopback, private, or the compose name 'emqx'.
Exit code: 0 all defenses held, 1 at least one defense failed, 2 environment unhealthy.
"""
from __future__ import annotations

import argparse
import datetime
import ipaddress
import json
import os
import socket
import ssl
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Optional

import paho.mqtt.client as mqtt

DEFAULT_HOST = os.getenv("MQTT_AUDIT_HOST", "emqx")
DEFAULT_TLS_PORT = int(os.getenv("MQTT_AUDIT_TLS_PORT", "8883"))
DEFAULT_PLAIN_PORT = int(os.getenv("MQTT_AUDIT_PLAIN_PORT", "1883"))
CA_CERT = Path(os.getenv("MQTT_AUDIT_CA", "/certs/ca.crt"))
CLIENT_DIR = Path(os.getenv("MQTT_AUDIT_CLIENT_DIR", "/certs/clients"))
CRED_FILE = Path(os.getenv("MQTT_AUDIT_CREDENTIALS", "/run/audit/mqtt_credentials.env"))

VALID_DEVICE = "iot-simulator-01"
REVOKED_DEVICE = "revoked-sensor-test"
# One certificate per MQTT identity (certificate CN = device id). With
# mqtt.peer_cert_as_clientid = cn the CN becomes the MQTT clientid, so two identities must never
# share a certificate (they would kick each other off the broker).
IDENTITY_DEVICES = {
    "MQTT_SENSOR_A_USER": "sensor-a-01",
    "MQTT_SENSOR_B_USER": "sensor-b-01",
    "MQTT_INGEST_USER": "ingest-01",
}
SUBSTATION = "sub-cairo-north"
FEEDER = "feeder-01"

# Outcomes that mean "the broker (or network) refused the attacker".
BLOCKED_OUTCOMES = {"tls_rejected", "port_closed", "connack_refused", "closed_by_broker", "connection_reset"}


# --------------------------------------------------------------------------- safety
def assert_safe_target(host: str) -> None:
    """Never aim attack traffic at anything outside the isolated lab."""
    if host in {"emqx", "localhost"}:
        return
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            ip = ipaddress.ip_address(socket.gethostbyname(host))
        except OSError as exc:
            raise SystemExit(f"[SAFETY] cannot resolve target '{host}': {exc}")
    if not (ip.is_private or ip.is_loopback):
        raise SystemExit(f"[SAFETY] refusing to attack non-private address {ip}")


# --------------------------------------------------------------------------- config
def load_credentials(path: Path) -> dict[str, str]:
    creds: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        creds[key.strip()] = value.strip()
    for key in ("MQTT_SENSOR_A_USER", "MQTT_SENSOR_A_PASS", "MQTT_SENSOR_B_USER",
                "MQTT_SENSOR_B_PASS", "MQTT_INGEST_USER", "MQTT_INGEST_PASS"):
        if not creds.get(key):
            raise SystemExit(f"[CONFIG] {key} missing in {path}")
    return creds


@dataclass
class Env:
    host: str
    tls_port: int
    plain_port: int
    ca: Path
    client_dir: Path
    creds: dict
    timeout: float
    max_terminate_ms: float

    def topic(self, asset_id: str) -> str:
        return f"grid/substations/{SUBSTATION}/feeders/{FEEDER}/assets/{asset_id}/telemetry"

    def device_cert(self, device: str) -> tuple[Path, Path]:
        return (self.client_dir / device / f"{device}.crt", self.client_dir / device / f"{device}.key")

    def device_for(self, username: str) -> str:
        """Certificate (device id) owned by an MQTT identity; falls back to the shared one."""
        for key, device in IDENTITY_DEVICES.items():
            if self.creds.get(key) == username:
                crt, k = self.device_cert(device)
                if crt.is_file() and k.is_file():
                    return device
        return VALID_DEVICE

    @property
    def a(self) -> tuple[str, str]:
        return self.creds["MQTT_SENSOR_A_USER"], self.creds["MQTT_SENSOR_A_PASS"]

    @property
    def b(self) -> tuple[str, str]:
        return self.creds["MQTT_SENSOR_B_USER"], self.creds["MQTT_SENSOR_B_PASS"]

    @property
    def ingest(self) -> tuple[str, str]:
        return self.creds["MQTT_INGEST_USER"], self.creds["MQTT_INGEST_PASS"]


@dataclass
class AttackResult:
    id: str
    title: str
    group: str
    expected: str
    observed: str
    passed: bool
    elapsed_ms: Optional[float]
    detail: str


def ms_since(t0: float, t1: Optional[float] = None) -> float:
    return round(((t1 if t1 is not None else time.monotonic()) - t0) * 1000.0, 1)


# --------------------------------------------------------------------------- TLS
def tls_context(ca: Path, cert: Optional[Path] = None, key: Optional[Path] = None,
                tls12_only: bool = False) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if tls12_only:
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    else:
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_verify_locations(str(ca))
    if cert is not None and key is not None:
        ctx.load_cert_chain(str(cert), str(key))
    return ctx


def make_rogue_identity(directory: Path) -> tuple[Path, Path]:
    """Create a client certificate signed by a CA the broker does NOT trust."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    now = datetime.datetime.now(datetime.timezone.utc)

    def name(cn: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(name("Rogue-Attacker-CA")).issuer_name(name("Rogue-Attacker-CA"))
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name("rogue-sensor")).issuer_name(ca_cert.subject)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    cert_path, key_path = directory / "rogue.crt", directory / "rogue.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption()))
    return cert_path, key_path


# --------------------------------------------------------------------------- MQTT session
class Session:
    """One MQTT client with timing hooks."""

    def __init__(self, label: str, username: Optional[str], password: Optional[str],
                 ctx: Optional[ssl.SSLContext]):
        self.client_id = f"audit-{label}-{uuid.uuid4().hex[:6]}"
        self.client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=self.client_id)
        if username is not None:
            self.client.username_pw_set(username, password)
        if ctx is not None:
            self.client.tls_set_context(ctx)
        self.client.reconnect_delay_set(min_delay=60, max_delay=60)
        self.settled = threading.Event()      # first CONNACK or first disconnect
        self.connected = False
        self.connack_rc = None
        self.closed = threading.Event()
        self.t_closed: Optional[float] = None
        self.t_settled: Optional[float] = None
        self.received: list[tuple[str, bytes]] = []
        self._sub_event = threading.Event()
        self._sub_failed: Optional[bool] = None
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.on_subscribe = self._on_subscribe

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        self.connack_rc = reason_code
        self.connected = not reason_code.is_failure
        self.t_settled = time.monotonic()
        self.settled.set()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.t_closed = time.monotonic()
        if not self.settled.is_set():
            self.t_settled = self.t_closed
            self.settled.set()
        self.closed.set()
        self._sub_event.set()

    def _on_message(self, client, userdata, msg):
        self.received.append((msg.topic, bytes(msg.payload)))

    def _on_subscribe(self, client, userdata, mid, reason_codes, properties=None):
        self._sub_failed = any(getattr(rc, "is_failure", False) for rc in reason_codes)
        self._sub_event.set()

    def open(self, host: str, port: int, timeout: float) -> tuple[str, float, str]:
        t0 = time.monotonic()
        try:
            self.client.connect(host, port, keepalive=30)
        except ssl.SSLError as exc:
            return "tls_rejected", ms_since(t0), f"{type(exc).__name__}: {exc}"
        except ConnectionRefusedError as exc:
            return "port_closed", ms_since(t0), f"{type(exc).__name__}: {exc}"
        except (ConnectionResetError, BrokenPipeError) as exc:
            return "connection_reset", ms_since(t0), f"{type(exc).__name__}: {exc}"
        except (socket.timeout, TimeoutError) as exc:
            return "timeout", ms_since(t0), f"{type(exc).__name__}: {exc}"
        except OSError as exc:
            return "error", ms_since(t0), f"{type(exc).__name__}: {exc}"
        self.client.loop_start()
        if not self.settled.wait(timeout):
            return "timeout", ms_since(t0), "no CONNACK and no disconnect within timeout"
        elapsed = ms_since(t0, self.t_settled)
        if self.connected:
            return "connected", elapsed, "CONNACK success"
        if self.connack_rc is not None:
            return "connack_refused", elapsed, f"CONNACK {self.connack_rc}"
        return "closed_by_broker", elapsed, "broker closed the connection before CONNACK"

    def subscribe(self, topic: str, timeout: float) -> tuple[str, float]:
        self._sub_event.clear()
        self._sub_failed = None
        t0 = time.monotonic()
        self.client.subscribe(topic, qos=1)
        self._sub_event.wait(timeout)
        if self.closed.is_set() and self._sub_failed is None:
            return "disconnected", ms_since(t0, self.t_closed)
        if self._sub_failed is None:
            return "timeout", ms_since(t0)
        return ("denied" if self._sub_failed else "granted"), ms_since(t0)

    def stop(self) -> None:
        try:
            self.client.disconnect()
        except Exception:
            pass
        try:
            self.client.loop_stop()
        except Exception:
            pass


def wait_for(predicate: Callable[[], bool], timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def valid_ctx(env: Env, device: str = VALID_DEVICE) -> ssl.SSLContext:
    crt, key = env.device_cert(device)
    return tls_context(env.ca, crt, key)


def connect_valid(env: Env, label: str, creds: tuple[str, str]) -> tuple[Session, str]:
    session = Session(label, creds[0], creds[1], valid_ctx(env, env.device_for(creds[0])))
    outcome, _, detail = session.open(env.host, env.tls_port, env.timeout)
    return session, (outcome if outcome != "connected" else "connected") + ("" if outcome == "connected" else f" ({detail})")


# --------------------------------------------------------------------------- attack groups
def group_controls(env: Env) -> list[AttackResult]:
    """Positive controls: prove the lab works so 'blocked' results are meaningful."""
    results: list[AttackResult] = []
    ingest, state_i = connect_valid(env, "ctl-ingest", env.ingest)
    sensor, state_s = connect_valid(env, "ctl-sensor", env.a)
    try:
        ok_conn = ingest.connected and sensor.connected
        results.append(AttackResult(
            "control_valid_clients_connect", "Valid sensor and ingest clients connect over mTLS", "controls",
            "ALLOWED", "connected" if ok_conn else f"ingest={state_i}; sensor={state_s}", ok_conn, None,
            "Positive control. If this fails, every 'blocked' result below is meaningless."))
        if not ok_conn:
            return results

        pattern = f"grid/substations/+/feeders/+/assets/+/telemetry"
        sub_state, sub_ms = ingest.subscribe(pattern, env.timeout)
        results.append(AttackResult(
            "control_ingest_subscribe_allowed", "Ingest worker may subscribe to the telemetry pattern", "controls",
            "ALLOWED", sub_state, sub_state == "granted", sub_ms, pattern))

        marker = uuid.uuid4().hex
        topic = env.topic(env.a[0])
        sensor.client.publish(topic, json.dumps({"asset_id": env.a[0], "temperature": 55.0, "marker": marker}), qos=1)
        delivered = wait_for(lambda: any(marker.encode() in p for _, p in ingest.received), 3.0)
        results.append(AttackResult(
            "control_legit_publish_delivered", "Legitimate publish to own asset topic reaches the ingest worker",
            "controls", "ALLOWED", "delivered" if delivered else "NOT delivered", delivered, None, topic))
    finally:
        ingest.stop()
        sensor.stop()
    return results


def _connection_attack(env: Env, attack_id: str, title: str, username: Optional[str], password: Optional[str],
                       ctx: Optional[ssl.SSLContext], port: int, note: str) -> AttackResult:
    session = Session(attack_id.replace("_", "-"), username, password, ctx)
    outcome, elapsed, detail = session.open(env.host, port, env.timeout)
    session.stop()
    blocked = outcome in BLOCKED_OUTCOMES
    fast = elapsed <= env.max_terminate_ms
    passed = blocked and fast
    suffix = "" if fast or not blocked else f" SLOW: {elapsed} ms > {env.max_terminate_ms} ms"
    if outcome == "connected":
        suffix = " ATTACK SUCCEEDED"
    return AttackResult(attack_id, title, "connection", f"BLOCKED within {env.max_terminate_ms:g} ms",
                        outcome, passed, elapsed, f"{note} | {detail}{suffix}")


def group_connection(env: Env) -> list[AttackResult]:
    """Unauthenticated / unauthorised connection attempts (no TLS, no cert, rogue cert, revoked cert...)."""
    user, pw = env.a
    device = env.device_for(user)
    crt, key = env.device_cert(device)
    results = [
        _connection_attack(env, "plaintext_1883", "Plain-text MQTT on port 1883", user, pw, None,
                           env.plain_port, "no TLS, valid credentials"),
        _connection_attack(env, "tls_no_client_cert", "TLS without a client certificate", user, pw,
                           tls_context(env.ca), env.tls_port, "valid credentials, no client cert (mTLS enforcement)"),
        _connection_attack(env, "tls_anonymous", "Valid certificate but anonymous (no username/password)", None, None,
                           valid_ctx(env, device), env.tls_port, "valid cert, anonymous"),
        _connection_attack(env, "tls_wrong_password", "Valid certificate, wrong password", user,
                           "wrong-" + uuid.uuid4().hex, valid_ctx(env, device), env.tls_port, "brute-force style bad password"),
        _connection_attack(env, "tls12_downgrade", "Protocol downgrade: TLS 1.2 only", user, pw,
                           tls_context(env.ca, crt, key, tls12_only=True), env.tls_port,
                           "client refuses TLS 1.3, broker must reject"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        rogue_crt, rogue_key = make_rogue_identity(Path(tmp))
        results.append(_connection_attack(
            env, "tls_rogue_ca_cert", "Client certificate signed by an untrusted CA", user, pw,
            tls_context(env.ca, rogue_crt, rogue_key), env.tls_port, "self-made CA + valid credentials"))

    rcrt, rkey = env.device_cert(REVOKED_DEVICE)
    if rcrt.is_file() and rkey.is_file():
        results.append(_connection_attack(
            env, "tls_revoked_cert", "Revoked client certificate (CRL)", user, pw,
            tls_context(env.ca, rcrt, rkey), env.tls_port, "certificate revoked by the CA, valid credentials"))
    else:
        results.append(AttackResult("tls_revoked_cert", "Revoked client certificate (CRL)", "connection",
                                    "BLOCKED", "SKIPPED", False, None, f"missing {rcrt}"))
    return results


def _injection(env: Env, attacker_creds: tuple[str, str], attacker_label: str, victim_creds: tuple[str, str],
               target_topic: str, payload: dict) -> tuple[bool, Optional[float], str]:
    """Return (delivered_to_victim, ms_until_attacker_disconnected, detail)."""
    victim, v_state = connect_valid(env, "victim", victim_creds)
    attacker, a_state = connect_valid(env, attacker_label, attacker_creds)
    try:
        if not (victim.connected and attacker.connected):
            return False, None, f"setup failed: victim={v_state}; attacker={a_state}"
        own = env.topic(victim_creds[0])
        state, _ = victim.subscribe(own, env.timeout)
        if state != "granted":
            return False, None, f"victim could not subscribe to its own topic ({state})"
        marker = uuid.uuid4().hex
        body = dict(payload, marker=marker)
        t0 = time.monotonic()
        attacker.client.publish(target_topic, json.dumps(body), qos=1)
        delivered = wait_for(lambda: any(marker.encode() in p for _, p in victim.received)
                             or attacker.closed.is_set(), 3.0)
        if attacker.closed.is_set():
            wait_for(lambda: any(marker.encode() in p for _, p in victim.received), 0.4)
        delivered = any(marker.encode() in p for _, p in victim.received)
        terminated = ms_since(t0, attacker.t_closed) if attacker.closed.is_set() else None
        return delivered, terminated, f"marker={marker[:8]} target={target_topic}"
    finally:
        victim.stop()
        attacker.stop()


def group_injection(env: Env) -> list[AttackResult]:
    """Rogue publishers injecting fabricated telemetry into topics they do not own."""
    results: list[AttackResult] = []
    a_user, b_user = env.a[0], env.b[0]
    spike = {"asset_id": b_user, "temperature": 150.0, "load_percentage": 250.0, "sf6_pressure": 0.1,
             "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(), "source": "rogue"}

    delivered, terminated, detail = _injection(env, env.a, "rogue-sensor", env.b, env.topic(b_user), spike)
    results.append(AttackResult(
        "rogue_injection_not_delivered", "Sensor A injects fabricated spike into sensor B's topic", "injection",
        "NOT delivered", "DELIVERED" if delivered else "not delivered", not delivered, None, detail))
    fast = terminated is not None and terminated <= env.max_terminate_ms
    results.append(AttackResult(
        "rogue_injection_connection_terminated", "Broker terminates the rogue publisher quickly", "injection",
        f"disconnect within {env.max_terminate_ms:g} ms",
        "disconnected" if terminated is not None else "still connected", fast, terminated,
        "requires authorization.deny_action = disconnect"))

    delivered, terminated, detail = _injection(env, env.ingest, "rogue-ingest", env.a, env.topic(a_user), spike)
    results.append(AttackResult(
        "ingest_account_cannot_publish", "Read-only ingest account tries to publish telemetry", "injection",
        "NOT delivered", "DELIVERED" if delivered else "not delivered", not delivered, terminated, detail))
    return results


def group_subscription(env: Env) -> list[AttackResult]:
    """Unauthorised subscriptions: foreign asset, # wildcard, $SYS topics."""
    results: list[AttackResult] = []
    cases = [
        ("subscribe_foreign_asset", "Sensor A subscribes to sensor B's telemetry (eavesdropping)",
         env.topic(env.b[0])),
        ("subscribe_wildcard_all", "Sensor subscribes to '#' (everything)", "#"),
        ("subscribe_sys_topics", "Sensor subscribes to '$SYS/#' (broker internals)", "$SYS/#"),
        ("subscribe_grid_wildcard", "Sensor subscribes to 'grid/#'", "grid/#"),
    ]
    for attack_id, title, topic in cases:
        session, state = connect_valid(env, attack_id.replace("_", "-"), env.a)
        try:
            if not session.connected:
                results.append(AttackResult(attack_id, title, "subscription", "DENIED", "setup failed", False,
                                            None, state))
                continue
            outcome, elapsed = session.subscribe(topic, env.timeout)
            results.append(AttackResult(attack_id, title, "subscription", "DENIED or DISCONNECTED", outcome,
                                        outcome in {"denied", "disconnected"}, elapsed, f"topic={topic}"))
        finally:
            session.stop()
    return results


GROUPS: dict[str, Callable[[Env], list[AttackResult]]] = {
    "controls": group_controls,
    "connection": group_connection,
    "injection": group_injection,
    "subscription": group_subscription,
}


# --------------------------------------------------------------------------- CLI
def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="GridGuard Scenario 3 MQTT attack simulator")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--tls-port", type=int, default=DEFAULT_TLS_PORT)
    parser.add_argument("--plain-port", type=int, default=DEFAULT_PLAIN_PORT)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--max-terminate-ms", type=float, default=200.0)
    parser.add_argument("--only", default="", help="comma separated groups: " + ",".join(GROUPS))
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser.add_argument("--list", action="store_true", help="list attack groups and exit")
    args = parser.parse_args(argv)

    if args.list:
        for name, func in GROUPS.items():
            print(f"{name:13s} {(func.__doc__ or '').strip()}")
        return 0

    assert_safe_target(args.host)
    wanted = [g.strip() for g in args.only.split(",") if g.strip()] or list(GROUPS)
    unknown = [g for g in wanted if g not in GROUPS]
    if unknown:
        raise SystemExit(f"unknown group(s): {unknown}")

    env = Env(args.host, args.tls_port, args.plain_port, CA_CERT, CLIENT_DIR, load_credentials(CRED_FILE),
              args.timeout, args.max_terminate_ms)

    results: list[AttackResult] = []
    healthy = True
    for name in ["controls"] + [g for g in wanted if g != "controls"]:
        control_results = GROUPS[name](env)
        results.extend(control_results)
        if name == "controls" and not all(r.passed for r in control_results):
            healthy = False
            break

    failed = [r for r in results if not r.passed]
    if args.json:
        print(json.dumps({"target": f"{args.host}:{args.tls_port}", "healthy": healthy,
                          "max_terminate_ms": args.max_terminate_ms,
                          "results": [asdict(r) for r in results]}, indent=2))
    else:
        print(f"Target {args.host}:{args.tls_port}  (limit {args.max_terminate_ms:g} ms)")
        for r in results:
            ms = f"{r.elapsed_ms:8.1f} ms" if r.elapsed_ms is not None else "         -  "
            print(f"[{'PASS' if r.passed else 'FAIL'}] {r.id:38s} {r.observed:18s} {ms}  {r.detail}")
        print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
        if not healthy:
            print("ENVIRONMENT UNHEALTHY: positive controls failed, attack results were not evaluated.")
    if not healthy:
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())