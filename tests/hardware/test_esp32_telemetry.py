"""
Sprint 4 - Lane 7: ESP32 firmware verification tests.

Layers
------
1. Static checks (always run): deliverables, secrets hygiene, config, topic/ACL match,
   non-blocking design, sensor-error handling.
2. Payload contract (runs if pydantic is installed): the JSON the firmware emits is
   accepted by the backend TelemetryReadingIn schema.
3. Optional:
   - RUN_PIO_BUILD=1        -> compile the firmware with PlatformIO
   - MQTT_TEST_* variables  -> live mTLS subscription to the real ESP32 telemetry
"""
import importlib.util
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
FW = REPO_ROOT / "iot-firmware"
CONFIG_H = FW / "include" / "config.h"
SECRETS_TEMPLATE = FW / "secrets.h.template"
SENSOR_CPP = FW / "src" / "sensor_reader.cpp"
PUBLISHER_CPP = FW / "src" / "tls_mqtt_publisher.cpp"
SKETCH = FW / "esp32_transformer_node.ino"
ACL_CONF = REPO_ROOT / "deployments" / "emqx" / "acl.conf"
BACKEND_SCHEMA = REPO_ROOT / "backend" / "src" / "schemas" / "telemetry.py"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def config_define(name: str) -> str:
    match = re.search(rf'^\s*#define\s+{name}\s+(.+?)\s*$', read(CONFIG_H), re.MULTILINE)
    assert match, f"{name} not defined in config.h"
    return match.group(1).strip()


# ---------------------------------------------------------------- deliverables

@pytest.mark.parametrize("path", [SKETCH, SECRETS_TEMPLATE, SENSOR_CPP, PUBLISHER_CPP, CONFIG_H])
def test_required_deliverable_exists(path):
    assert path.is_file(), f"missing deliverable: {path.relative_to(REPO_ROOT)}"


def test_no_second_setup_loop_definition():
    """A leftover src/main.cpp would define setup()/loop() twice."""
    assert not (FW / "src" / "main.cpp").exists()


# ----------------------------------------------------------------- secrets

def test_secrets_template_contains_only_placeholders():
    text = read(SECRETS_TEMPLATE)
    assert "YOUR_WIFI_SSID" in text and "YOUR_CLIENT_PRIVATE_KEY" in text
    # a real PEM body is long base64 lines; placeholders are not
    assert not re.search(r"^[A-Za-z0-9+/=]{60,}$", text, re.MULTILINE), "real key/cert material found"


def test_secrets_h_is_git_ignored_and_untracked():
    if shutil.which("git") is None:
        pytest.skip("git not available")
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", "iot-firmware/include/secrets.h"], cwd=REPO_ROOT
    )
    assert ignored.returncode == 0, "iot-firmware/include/secrets.h is NOT git-ignored"
    tracked = subprocess.run(
        ["git", "ls-files", "iot-firmware/include/secrets.h"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert tracked.stdout.strip() == "", "secrets.h is tracked by git"


def test_secrets_template_username_matches_asset_id():
    """EMQX ACL matches ${username}; it must equal the asset id in the topic."""
    user = re.search(r'#define\s+MQTT_USER\s+"([^"]+)"', read(SECRETS_TEMPLATE))
    assert user and user.group(1) == config_define("ASSET_ID").strip('"')


# ------------------------------------------------------------------ config

def test_config_uses_tls_port_and_5s_interval():
    assert config_define("MQTT_PORT") == "8883"
    assert config_define("ENABLE_MQTT_INGEST") == "1"
    assert config_define("ENABLE_HTTP_INGEST") == "0"
    assert config_define("TELEMETRY_INTERVAL_MS") == "5000"


def test_topic_follows_namespace_and_acl():
    sub = config_define("SUBSTATION_ID").strip('"')
    feeder = config_define("FEEDER_ID").strip('"')
    asset = config_define("ASSET_ID").strip('"')
    topic = f"grid/substations/{sub}/feeders/{feeder}/assets/{asset}/telemetry"
    assert re.fullmatch(r"grid/substations/[^/]+/feeders/[^/]+/assets/[^/]+/telemetry", topic)
    assert "MQTT_TELEMETRY_TOPIC" in read(CONFIG_H)
    acl = read(ACL_CONF)
    assert "assets/${username}/telemetry" in acl, "ACL rule for sensor publish not found"


# --------------------------------------------------------- firmware design

def test_publisher_uses_mutual_tls():
    text = read(PUBLISHER_CPP)
    for call in ("setCACert(", "setCertificate(", "setPrivateKey(", "WiFiClientSecure", "PubSubClient"):
        assert call in text, f"{call} missing in tls_mqtt_publisher.cpp"


def test_payload_formatter_contains_contract_fields():
    text = read(PUBLISHER_CPP)
    for key in ("temperature", "load_percentage", "sf6_pressure", "timestamp"):
        assert f'"{key}"' in text, f"payload field {key} missing"
    assert "nullptr" in text, "sensor errors must serialize to JSON null"


def test_reconnect_state_machine_present():
    text = read(PUBLISHER_CPP)
    for state in ("WIFI_CONNECTING", "MQTT_CONNECTING", "ONLINE"):
        assert state in text


def test_sensor_reader_handles_crc_failures_gracefully():
    text = read(SENSOR_CPP)
    assert "DEVICE_DISCONNECTED_C" in text, "DS18B20 CRC/disconnect result is not checked"
    assert "[SENSOR]" in text, "sensor errors must be logged"
    assert "setWaitForConversion(false)" in text, "DS18B20 conversion must not block"


def test_main_loop_never_blocks_long():
    """Watchdog safety: no long delay() and no busy-wait on WiFi."""
    combined = read(SKETCH) + read(PUBLISHER_CPP) + read(SENSOR_CPP)
    for value in re.findall(r"\bdelay\(\s*(\d+)\s*\)", combined):
        assert int(value) <= 10, f"delay({value}) can starve the watchdog"
    assert not re.search(r"while\s*\(\s*WiFi\.status\(\)", combined), "blocking WiFi wait loop found"


# --------------------------------------------------------- payload contract

SAMPLE_PAYLOAD = {
    "asset_id": "AST-TRF-001",
    "asset_type": "Transformer",
    "temperature": 55.4,
    "load_percentage": 68.2,
    "sf6_pressure": 6.0,
    "timestamp": "2026-12-11T10:15:30Z",
    "voltage_rms": 224.5,
    "current_a": 4.12,
    "power_w": 1500.2,
    "frequency_hz": 50.0,
    "power_factor": 0.98,
    "sf6_simulated": True,
    "source": "esp32_hardware",
    "device_id": "esp32-transformer-01",
}


def _load_backend_schema():
    pytest.importorskip("pydantic")
    spec = importlib.util.spec_from_file_location("gridguard_telemetry_schema", BACKEND_SCHEMA)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.TelemetryReadingIn


def test_payload_accepted_by_backend_schema():
    model = _load_backend_schema()(**SAMPLE_PAYLOAD)
    assert model.temperature_c == 55.4          # alias: temperature
    assert model.load_percent == 68.2           # alias: load_percentage
    assert model.timestamp is not None


def test_payload_with_sensor_errors_still_valid():
    """Failed sensors produce JSON null, which the backend must tolerate."""
    broken = dict(SAMPLE_PAYLOAD, temperature=None, voltage_rms=None, power_w=None,
                  load_percentage=None, timestamp=None)
    model = _load_backend_schema()(**broken)
    assert model.temperature_c is None
    assert model.timestamp is not None          # backend fills receive time


# ------------------------------------------------------ optional: PlatformIO

@pytest.mark.skipif(os.getenv("RUN_PIO_BUILD") != "1", reason="set RUN_PIO_BUILD=1 to compile")
def test_firmware_compiles_with_platformio():
    secrets = FW / "include" / "secrets.h"
    created = False
    if not secrets.exists():
        shutil.copy(SECRETS_TEMPLATE, secrets)
        created = True
    try:
        result = subprocess.run(
            [sys.executable, "-m", "platformio", "run"],
            cwd=FW, capture_output=True, text=True, timeout=900,
        )
        assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    finally:
        if created:
            secrets.unlink()


# --------------------------------------------- optional: live mTLS subscription

LIVE_VARS = ("MQTT_TEST_HOST", "MQTT_TEST_CA", "MQTT_TEST_CERT", "MQTT_TEST_KEY",
             "MQTT_TEST_USER", "MQTT_TEST_PASSWORD")


@pytest.mark.skipif(
    not all(os.getenv(v) for v in LIVE_VARS),
    reason="set MQTT_TEST_HOST/CA/CERT/KEY/USER/PASSWORD to test a live ESP32",
)
def test_live_esp32_publishes_valid_telemetry_every_5_seconds():
    mqtt = pytest.importorskip("paho.mqtt.client")
    sub = config_define("SUBSTATION_ID").strip('"')
    feeder = config_define("FEEDER_ID").strip('"')
    asset = config_define("ASSET_ID").strip('"')
    topic = os.getenv("MQTT_TEST_TOPIC", f"grid/substations/{sub}/feeders/{feeder}/assets/{asset}/telemetry")

    received = []
    done = threading.Event()

    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f"pytest-esp32-{os.getpid()}")
    client.username_pw_set(os.environ["MQTT_TEST_USER"], os.environ["MQTT_TEST_PASSWORD"])
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_verify_locations(os.environ["MQTT_TEST_CA"])
    context.load_cert_chain(os.environ["MQTT_TEST_CERT"], os.environ["MQTT_TEST_KEY"])
    client.tls_set_context(context)

    def on_connect(cl, userdata, flags, reason_code, properties=None):
        cl.subscribe(topic, qos=1)

    def on_message(cl, userdata, msg):
        received.append((time.monotonic(), json.loads(msg.payload.decode("utf-8"))))
        if len(received) >= 2:
            done.set()

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(os.environ["MQTT_TEST_HOST"], int(os.getenv("MQTT_TEST_PORT", "8883")), keepalive=30)
    client.loop_start()
    try:
        assert done.wait(timeout=30), "did not receive 2 telemetry messages within 30 s"
    finally:
        client.loop_stop()
        client.disconnect()

    for _, payload in received:
        for key in ("temperature", "load_percentage", "sf6_pressure", "timestamp"):
            assert key in payload, f"{key} missing in live payload"
        if payload["timestamp"] is not None:
            datetime.fromisoformat(payload["timestamp"].replace("Z", "+00:00"))
        _load_backend_schema()(**payload)

    interval = received[1][0] - received[0][0]
    assert 3.0 <= interval <= 8.0, f"publish interval {interval:.1f}s is not ~5s"
