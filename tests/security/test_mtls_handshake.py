"""GridGuard - Sprint 3 / Lane 7: mTLS handshake, TLS 1.3 and CRL security tests.

Layers:
  1. Unit tests (config, cert-file validation, callbacks, cipher check, publish).
  2. Real TLS handshakes against an in-process TLS server using a throw-away PKI
     generated with OpenSSL (trusted CA, rogue CA, expired, revoked + CRL).
  3. Checks against the project's real generated certificates (skipped if absent).
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("paho.mqtt.client")

REPO_ROOT = Path(__file__).resolve().parents[2]
CERTS_DIR = REPO_ROOT / "deployments" / "emqx" / "certs"
_MODULE_PATH = REPO_ROOT / "iot-simulator" / "src" / "secure_mqtt_client.py"


def _load_client_module():
    """Load the client by file path ('iot-simulator' is not an importable package name)."""
    spec = importlib.util.spec_from_file_location("gridguard_secure_mqtt_client", _MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


smc = _load_client_module()

# ----------------------------------------------------------------- OpenSSL helpers


def _find_openssl() -> str | None:
    found = shutil.which("openssl")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Git\usr\bin\openssl.exe",
        r"C:\Program Files\Git\mingw64\bin\openssl.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


OPENSSL = _find_openssl()
needs_openssl = pytest.mark.skipif(OPENSSL is None, reason="OpenSSL executable not found.")


def _run(*args: object) -> subprocess.CompletedProcess:
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    return subprocess.run(
        [OPENSSL, *map(str, args)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def _run_ok(*args: object) -> subprocess.CompletedProcess:
    proc = _run(*args)
    assert proc.returncode == 0, f"openssl {' '.join(map(str, args))} failed:\n{proc.stderr}"
    return proc


_REQ_CNF = """[ req ]
distinguished_name = dn
prompt             = no
x509_extensions    = v3_ca

[ dn ]
CN = placeholder

[ v3_ca ]
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid:always,issuer
basicConstraints       = critical, CA:TRUE
keyUsage               = critical, keyCertSign, cRLSign
"""


def _write_ca_config(ca_dir: Path) -> None:
    d = ca_dir.as_posix()
    (ca_dir / "ca.cnf").write_text(
        f"""[ ca ]
default_ca = CA_default

[ CA_default ]
database         = {d}/index.txt
new_certs_dir    = {d}/newcerts
certificate      = {d}/ca.crt
private_key      = {d}/ca.key
serial           = {d}/serial
crlnumber        = {d}/crlnumber
default_md       = sha256
default_days     = 30
default_crl_days = 1
policy           = policy_any
unique_subject   = no
copy_extensions  = none

[ policy_any ]
commonName = supplied

[ client_ext ]
basicConstraints       = critical, CA:FALSE
keyUsage               = critical, digitalSignature
extendedKeyUsage       = clientAuth
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid,issuer

[ server_ext ]
basicConstraints       = critical, CA:FALSE
keyUsage               = critical, digitalSignature
extendedKeyUsage       = serverAuth
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid,issuer
subjectAltName         = DNS:localhost, IP:127.0.0.1
""",
        encoding="utf-8",
    )


def _init_ca(base: Path, name: str) -> Path:
    ca_dir = base / name
    (ca_dir / "newcerts").mkdir(parents=True)
    (ca_dir / "index.txt").write_text("", encoding="utf-8")
    (ca_dir / "serial").write_text("01\n", encoding="utf-8")
    (ca_dir / "crlnumber").write_text("01\n", encoding="utf-8")
    _write_ca_config(ca_dir)
    _run_ok(
        "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", ca_dir / "ca.key",
        "-out", ca_dir / "ca.crt",
        "-subj", f"/CN={name}",
        "-days", "30", "-sha256",
        "-config", base / "req.cnf",
    )
    return ca_dir


def _issue(
    base: Path,
    ca_dir: Path,
    name: str,
    ext: str,
    startdate: str | None = None,
    enddate: str | None = None,
) -> SimpleNamespace:
    key, csr, crt = base / f"{name}.key", base / f"{name}.csr", base / f"{name}.crt"
    _run_ok("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", key)
    os.chmod(key, 0o600)
    _run_ok("req", "-new", "-key", key, "-subj", f"/CN={name}", "-out", csr,
            "-config", base / "req.cnf")
    extra: list[object] = []
    if startdate and enddate:
        extra = ["-startdate", startdate, "-enddate", enddate]
    _run_ok("ca", "-batch", "-config", ca_dir / "ca.cnf", "-extensions", ext,
            "-notext", "-in", csr, "-out", crt, *extra)
    return SimpleNamespace(crt=crt, key=key)


@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    """Throw-away PKI: trusted CA, rogue CA, valid/expired/rogue/revoked devices + CRL."""
    if OPENSSL is None:
        pytest.skip("OpenSSL executable not found.")

    base = tmp_path_factory.mktemp("pki")
    (base / "req.cnf").write_text(_REQ_CNF, encoding="utf-8")

    ca = _init_ca(base, "gridguard-test-ca")
    rogue = _init_ca(base, "rogue-ca")

    server = _issue(base, ca, "localhost", "server_ext")
    rogue_server = _issue(base, rogue, "rogue-server", "server_ext")
    good = _issue(base, ca, "good-device", "client_ext")
    other = _issue(base, ca, "other-device", "client_ext")
    revoked = _issue(base, ca, "revoked-device", "client_ext")
    expired = _issue(base, ca, "expired-device", "client_ext",
                     "20200101000000Z", "20200102000000Z")
    rogue_client = _issue(base, rogue, "rogue-device", "client_ext")

    _run_ok("ca", "-batch", "-config", ca / "ca.cnf", "-revoke", revoked.crt,
            "-crl_reason", "keyCompromise")
    _run_ok("ca", "-batch", "-config", ca / "ca.cnf", "-gencrl", "-out", ca / "ca.crl")

    return SimpleNamespace(
        ca_crt=ca / "ca.crt",
        crl=ca / "ca.crl",
        server=server,
        rogue_server=rogue_server,
        good=good,
        other=other,
        revoked=revoked,
        expired=expired,
        rogue_client=rogue_client,
    )


def _cfg(
    ca_crt: Path,
    crt: Path,
    key: Path,
    client_id: str = "good-device",
    timeout: float = 1.0,
) -> "smc.MTLSClientConfig":
    return smc.MTLSClientConfig(
        host="localhost",
        port=8883,
        client_id=client_id,
        ca_cert=ca_crt,
        client_cert=crt,
        client_key=key,
        topic=f"grid/substations/default/feeders/default/assets/{client_id}/telemetry",
        keepalive=15,
        connect_timeout=timeout,
    )


@pytest.fixture()
def client(pki: SimpleNamespace):
    c = smc.SecureMQTTClient(_cfg(pki.ca_crt, pki.good.crt, pki.good.key, timeout=0.5))
    yield c
    c.disconnect()


# ------------------------------------------------------- in-process mTLS test server


class _TLSServer:
    """One-shot TLS server enforcing client certificates (mimics the EMQX 8883 listener)."""

    def __init__(
        self,
        certfile: Path,
        keyfile: Path,
        cafile: Path,
        crlfile: Path | None = None,
        tls_version: ssl.TLSVersion = ssl.TLSVersion.TLSv1_3,
    ) -> None:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = tls_version
        ctx.maximum_version = tls_version
        ctx.load_cert_chain(str(certfile), str(keyfile))
        ctx.load_verify_locations(cafile=str(cafile))
        if crlfile is not None:
            ctx.load_verify_locations(cafile=str(crlfile))
            ctx.verify_flags |= ssl.VERIFY_CRL_CHECK_LEAF
        ctx.verify_mode = ssl.CERT_REQUIRED
        self._ctx = ctx

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(1)
        self._sock.settimeout(5)
        self.port = self._sock.getsockname()[1]

        self.accepted = False
        self.peer_cn: str | None = None
        self.error: Exception | None = None
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self) -> None:
        try:
            conn, _ = self._sock.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(5)
            try:
                with self._ctx.wrap_socket(conn, server_side=True) as tls:
                    subject = dict(item[0] for item in tls.getpeercert()["subject"])
                    self.peer_cn = subject.get("commonName")
                    self.accepted = True
                    tls.sendall(b"ok")
            except (ssl.SSLError, OSError) as exc:
                self.error = exc

    def __enter__(self) -> "_TLSServer":
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._thread.join(timeout=10)
        self._sock.close()


def _attempt(ctx: ssl.SSLContext, port: int) -> SimpleNamespace:
    """Try a TLS session; in TLS 1.3 a rejected client cert surfaces on the first read."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
            with ctx.wrap_socket(raw, server_hostname="localhost") as tls:
                version = tls.version()
                data = tls.recv(2)
                return SimpleNamespace(ok=data == b"ok", error=None, version=version)
    except (ssl.SSLError, OSError) as exc:
        return SimpleNamespace(ok=False, error=exc, version=None)


def _client_ctx(pki: SimpleNamespace, device: SimpleNamespace) -> ssl.SSLContext:
    return smc.build_mtls_ssl_context(_cfg(pki.ca_crt, device.crt, device.key))


# =========================================================== 1) real mTLS handshakes


@needs_openssl
def test_handshake_succeeds_with_valid_client_certificate(pki):
    with _TLSServer(pki.server.crt, pki.server.key, pki.ca_crt) as server:
        result = _attempt(_client_ctx(pki, pki.good), server.port)

    assert result.ok is True, result.error
    assert result.version == "TLSv1.3"
    assert server.accepted is True
    assert server.peer_cn == "good-device"


@needs_openssl
def test_handshake_rejects_certificate_from_untrusted_ca(pki):
    with _TLSServer(pki.server.crt, pki.server.key, pki.ca_crt) as server:
        result = _attempt(_client_ctx(pki, pki.rogue_client), server.port)

    assert result.ok is False
    assert server.accepted is False
    assert server.error is not None


@needs_openssl
def test_handshake_rejects_expired_client_certificate(pki):
    with _TLSServer(pki.server.crt, pki.server.key, pki.ca_crt) as server:
        result = _attempt(_client_ctx(pki, pki.expired), server.port)

    assert result.ok is False
    assert server.accepted is False
    assert server.error is not None
    assert "expired" in str(server.error).lower()


@needs_openssl
def test_handshake_rejects_revoked_certificate_via_crl(pki):
    with _TLSServer(pki.server.crt, pki.server.key, pki.ca_crt, crlfile=pki.crl) as server:
        result = _attempt(_client_ctx(pki, pki.revoked), server.port)

    assert result.ok is False
    assert server.accepted is False
    assert server.error is not None
    assert "revoked" in str(server.error).lower()


@needs_openssl
def test_crl_checking_does_not_break_valid_devices(pki):
    with _TLSServer(pki.server.crt, pki.server.key, pki.ca_crt, crlfile=pki.crl) as server:
        result = _attempt(_client_ctx(pki, pki.other), server.port)

    assert result.ok is True, result.error
    assert server.peer_cn == "other-device"


@needs_openssl
def test_handshake_rejects_client_without_certificate(pki):
    ctx = ssl.create_default_context(cafile=str(pki.ca_crt))
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3

    with _TLSServer(pki.server.crt, pki.server.key, pki.ca_crt) as server:
        result = _attempt(ctx, server.port)

    assert result.ok is False
    assert server.accepted is False
    assert server.error is not None


@needs_openssl
def test_client_rejects_server_with_untrusted_certificate(pki):
    with _TLSServer(pki.rogue_server.crt, pki.rogue_server.key, pki.ca_crt) as server:
        result = _attempt(_client_ctx(pki, pki.good), server.port)

    assert result.ok is False
    assert isinstance(result.error, ssl.SSLError)
    assert server.accepted is False


@needs_openssl
def test_client_refuses_tls12_downgrade(pki):
    with _TLSServer(
        pki.server.crt, pki.server.key, pki.ca_crt, tls_version=ssl.TLSVersion.TLSv1_2
    ) as server:
        result = _attempt(_client_ctx(pki, pki.good), server.port)

    assert result.ok is False
    assert isinstance(result.error, ssl.SSLError)
    assert server.accepted is False


# =========================================================== 2) SSL context / cert files


@needs_openssl
def test_ssl_context_enforces_tls13_and_server_verification(pki):
    ctx = _client_ctx(pki, pki.good)

    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3
    assert ctx.maximum_version == ssl.TLSVersion.TLSv1_3
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


def test_allowed_ciphers_match_task_specification():
    assert smc.ALLOWED_CIPHERS == frozenset(
        {"TLS_AES_256_GCM_SHA384", "TLS_CHACHA20_POLY1305_SHA256"}
    )


def test_validate_cert_files_rejects_missing_ca(tmp_path: Path):
    crt, key = tmp_path / "c.crt", tmp_path / "c.key"
    crt.write_text("dummy", encoding="utf-8")
    key.write_text("dummy", encoding="utf-8")

    cfg = _cfg(tmp_path / "missing-ca.crt", crt, key)
    with pytest.raises(smc.MTLSConfigError, match="CA certificate not found"):
        smc.validate_cert_files(cfg)


def test_validate_cert_files_rejects_empty_private_key(tmp_path: Path):
    ca, crt, key = tmp_path / "ca.crt", tmp_path / "c.crt", tmp_path / "c.key"
    ca.write_text("dummy", encoding="utf-8")
    crt.write_text("dummy", encoding="utf-8")
    key.write_text("", encoding="utf-8")

    with pytest.raises(smc.MTLSConfigError, match="empty"):
        smc.validate_cert_files(_cfg(ca, crt, key))


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits are not enforced on Windows.")
@needs_openssl
def test_validate_cert_files_enforces_0600_private_key(pki, tmp_path: Path):
    copied = tmp_path / "device.key"
    copied.write_bytes(pki.good.key.read_bytes())

    os.chmod(copied, 0o600)
    smc.validate_cert_files(_cfg(pki.ca_crt, pki.good.crt, copied))

    os.chmod(copied, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP)
    with pytest.raises(smc.MTLSConfigError, match="0600"):
        smc.validate_cert_files(_cfg(pki.ca_crt, pki.good.crt, copied))


# =========================================================== 3) client behaviour (mocked)


def test_client_initializes_disconnected_with_tls13(client):
    assert client.connected is False
    assert client.ssl_context.minimum_version == ssl.TLSVersion.TLSv1_3
    assert client.ssl_context.maximum_version == ssl.TLSVersion.TLSv1_3


def test_negotiated_session_rejects_tls12(client):
    sock = MagicMock(spec=ssl.SSLSocket)
    sock.version.return_value = "TLSv1.2"
    sock.cipher.return_value = ("ECDHE-RSA-AES256-GCM-SHA384", "TLSv1.2", 256)

    with patch.object(client._client, "socket", return_value=sock):
        with pytest.raises(ConnectionError, match="Unexpected TLS version"):
            client._verify_negotiated_session()


def test_negotiated_session_rejects_disallowed_cipher(client):
    sock = MagicMock(spec=ssl.SSLSocket)
    sock.version.return_value = "TLSv1.3"
    sock.cipher.return_value = ("TLS_AES_128_GCM_SHA256", "TLSv1.3", 128)

    with patch.object(client._client, "socket", return_value=sock):
        with pytest.raises(ConnectionError, match="Cipher suite not allowed"):
            client._verify_negotiated_session()


@pytest.mark.parametrize("cipher", sorted(smc.ALLOWED_CIPHERS))
def test_negotiated_session_accepts_allowed_ciphers(client, cipher):
    sock = MagicMock(spec=ssl.SSLSocket)
    sock.version.return_value = "TLSv1.3"
    sock.cipher.return_value = (cipher, "TLSv1.3", 256)

    with patch.object(client._client, "socket", return_value=sock):
        client._verify_negotiated_session()

    assert client.negotiated_version == "TLSv1.3"
    assert client.negotiated_cipher == cipher


def test_negotiated_session_rejects_non_tls_socket(client):
    with patch.object(client._client, "socket", return_value=object()):
        with pytest.raises(ConnectionError, match="not a TLS socket"):
            client._verify_negotiated_session()


def test_disconnect_before_connack_aborts_wait_immediately(client):
    client.config = _cfg(
        client.config.ca_cert, client.config.client_cert, client.config.client_key, timeout=5.0
    )

    def fake_connect(*args: object, **kwargs: object) -> int:
        client._on_disconnect_v2(None, None, None, "TLS handshake failed")
        return 0

    with (
        patch.object(client._client, "connect", side_effect=fake_connect),
        patch.object(client._client, "loop_start"),
        patch.object(client._client, "loop_stop"),
    ):
        assert client.connect_and_wait() is False

    assert client.connected is False


def test_connect_returns_false_when_broker_rejects(client):
    def fake_connect(*args: object, **kwargs: object) -> int:
        client._on_connect_v2(None, None, None, SimpleNamespace(value=135, is_failure=True), None)
        return 0

    with (
        patch.object(client._client, "connect", side_effect=fake_connect),
        patch.object(client._client, "loop_start"),
        patch.object(client._client, "loop_stop"),
    ):
        assert client.connect_and_wait() is False

    assert client.connect_rc == 135


def test_connect_times_out_without_connack(client):
    with (
        patch.object(client._client, "connect", return_value=0),
        patch.object(client._client, "loop_start"),
        patch.object(client._client, "loop_stop"),
    ):
        assert client.connect_and_wait() is False


def test_on_connect_success_and_failure_callbacks(client):
    client._on_connect_v2(None, None, None, SimpleNamespace(value=0, is_failure=False), None)
    assert client.connected is True
    assert client.connect_rc == 0

    client._on_connect_v2(None, None, None, SimpleNamespace(value=5, is_failure=True), None)
    assert client.connected is False
    assert client.connect_rc == 5


def test_on_connect_fail_unblocks_waiting_thread(client):
    client._connection_event.clear()
    client._on_connect_fail(None, None)

    assert client.connected is False
    assert client._connection_event.is_set()


def test_publish_requires_active_connection(client):
    with pytest.raises(RuntimeError, match="not connected"):
        client.publish_telemetry({"device_id": "good-device"}, qos=1)


def test_publish_rejects_invalid_qos(client):
    client.connected = True
    with pytest.raises(ValueError, match="QoS"):
        client.publish_telemetry({"device_id": "good-device"}, qos=3)


def test_publish_returns_false_when_mqtt_publish_fails(client):
    client.connected = True
    info = MagicMock()
    info.rc = 1

    with patch.object(client._client, "publish", return_value=info):
        assert client.publish_telemetry({"device_id": "good-device"}) is False


def test_publish_returns_false_when_delivery_times_out(client):
    client.connected = True
    info = MagicMock()
    info.rc = 0
    info.is_published.return_value = False

    with patch.object(client._client, "publish", return_value=info):
        assert client.publish_telemetry({"device_id": "good-device"}) is False


def test_publish_returns_true_and_uses_device_topic(client):
    client.connected = True
    info = MagicMock()
    info.rc = 0
    info.is_published.return_value = True

    with patch.object(client._client, "publish", return_value=info) as publish:
        assert client.publish_telemetry({"device_id": "good-device"}) is True

    assert publish.call_args.kwargs["topic"].endswith("/assets/good-device/telemetry")
    assert publish.call_args.kwargs["retain"] is False


# =========================================================== 4) configuration


def _namespace(**overrides: object) -> argparse.Namespace:
    values = dict(
        host="localhost",
        port=8883,
        client_id="iot-simulator-01",
        ca_cert=None,
        client_cert=None,
        client_key=None,
        topic=None,
    )
    values.update(overrides)
    return argparse.Namespace(**values)


@pytest.fixture()
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in (
        "MQTT_USERNAME", "MQTT_PASSWORD", "MQTT_CLIENT_ID", "MQTT_BROKER_HOST",
        "MQTT_BROKER_PORT", "CA_CERT_PATH", "CLIENT_CERT_PATH", "CLIENT_KEY_PATH", "MQTT_TOPIC",
    ):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_config_rejects_invalid_port(clean_env):
    with pytest.raises(smc.MTLSConfigError, match="Invalid MQTT port"):
        smc.MTLSClientConfig.from_env_and_args(_namespace(port=70000))


def test_config_rejects_password_without_username(clean_env):
    clean_env.setenv("MQTT_PASSWORD", "secret-pass")
    with pytest.raises(smc.MTLSConfigError, match="MQTT_USERNAME"):
        smc.MTLSClientConfig.from_env_and_args(_namespace())


def test_config_uses_unique_certificate_paths_per_device(clean_env):
    a = smc.MTLSClientConfig.from_env_and_args(_namespace(client_id="sensor-a"))
    b = smc.MTLSClientConfig.from_env_and_args(_namespace(client_id="sensor-b"))

    assert a.client_cert != b.client_cert
    assert a.client_key != b.client_key
    assert "sensor-a" in str(a.client_key)
    assert "sensor-b" in str(b.client_key)


def test_config_repr_does_not_leak_password(clean_env):
    clean_env.setenv("MQTT_USERNAME", "device")
    clean_env.setenv("MQTT_PASSWORD", "super-secret-value")

    cfg = smc.MTLSClientConfig.from_env_and_args(_namespace())

    assert cfg.password == "super-secret-value"
    assert "super-secret-value" not in repr(cfg)


# =========================================================== 5) project's real certificates

ESP32 = "esp32-transformer-01"
ESP32_DIR = CERTS_DIR / "clients" / ESP32
ESP32_CRT = ESP32_DIR / f"{ESP32}.crt"
ESP32_KEY = ESP32_DIR / f"{ESP32}.key"
REVOKED_CRT = CERTS_DIR / "clients" / "revoked-sensor-test" / "revoked-sensor-test.crt"

_real_ok = (CERTS_DIR / "ca.crt").is_file() and ESP32_CRT.is_file() and ESP32_KEY.is_file()
needs_real_certs = pytest.mark.skipif(
    OPENSSL is None or not _real_ok, reason="Project certificates not generated."
)


@needs_real_certs
def test_project_client_cert_is_valid_for_client_auth_and_has_unique_cn():
    proc = _run("verify", "-purpose", "sslclient", "-CAfile", CERTS_DIR / "ca.crt", ESP32_CRT)
    assert proc.returncode == 0, proc.stderr

    subject = _run_ok("x509", "-in", ESP32_CRT, "-noout", "-subject").stdout
    assert ESP32 in subject


@needs_real_certs
def test_project_client_context_builds_with_real_certificates():
    cfg = _cfg(CERTS_DIR / "ca.crt", ESP32_CRT, ESP32_KEY, client_id=ESP32)
    smc.validate_cert_files(cfg)
    ctx = smc.build_mtls_ssl_context(cfg)
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits are not enforced on Windows.")
@needs_real_certs
def test_project_private_keys_are_0600():
    for key in (CERTS_DIR / "clients").glob("*/*.key"):
        assert stat.S_IMODE(key.stat().st_mode) == 0o600, key


@needs_real_certs
def test_project_private_keys_are_never_shared_between_devices():
    keys = [k.read_bytes() for k in (CERTS_DIR / "clients").glob("*/*.key")]
    assert len(keys) == len(set(keys)), "Two devices share the same private key."


@pytest.mark.skipif(
    OPENSSL is None or not ((CERTS_DIR / "ca.crl").is_file() and REVOKED_CRT.is_file()),
    reason="Revoked certificate or ca.crl not generated.",
)
def test_project_revoked_certificate_fails_crl_check():
    proc = _run("verify", "-crl_check", "-CRLfile", CERTS_DIR / "ca.crl",
                "-CAfile", CERTS_DIR / "ca.crt", REVOKED_CRT)
    output = f"{proc.stdout}\n{proc.stderr}".lower()

    assert proc.returncode != 0
    assert "revoked" in output


@pytest.mark.skipif(
    OPENSSL is None or not ((CERTS_DIR / "ca.crl").is_file() and _real_ok),
    reason="CRL or device certificate not generated.",
)
def test_project_active_device_passes_crl_check():
    proc = _run("verify", "-crl_check", "-CRLfile", CERTS_DIR / "ca.crl",
                "-CAfile", CERTS_DIR / "ca.crt", ESP32_CRT)
    assert proc.returncode == 0, proc.stderr