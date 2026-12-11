from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
FIRMWARE_DIR = REPO_ROOT / "iot-firmware"


def test_required_firmware_files_exist():
    assert (FIRMWARE_DIR / "platformio.ini").is_file()
    assert (FIRMWARE_DIR / "include" / "config.h").is_file()
    assert (FIRMWARE_DIR / "src" / "main.cpp").is_file()
    assert (FIRMWARE_DIR / "secrets.h.template").is_file()


def test_gitignore_excludes_secrets_and_pio_build():
    gitignore_text = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8", errors="ignore")
    assert "secrets.h" in gitignore_text
    assert "iot-firmware/.pio/" in gitignore_text


def test_config_enables_mqtt_tls_port_8883():
    config_text = (FIRMWARE_DIR / "include" / "config.h").read_text(encoding="utf-8", errors="ignore")
    assert "#define MQTT_PORT 8883" in config_text
    assert "#define ENABLE_MQTT_INGEST 1" in config_text
    assert "#define ENABLE_HTTP_INGEST 0" in config_text
    assert "MQTT_TELEMETRY_TOPIC" in config_text


def test_main_cpp_configures_mtls_and_null_safe_json():
    main_text = (FIRMWARE_DIR / "src" / "main.cpp").read_text(encoding="utf-8", errors="ignore")
    assert "setCACert(" in main_text
    assert "setCertificate(" in main_text
    assert "setPrivateKey(" in main_text
    assert "nullptr" in main_text
    assert "mqttClient.publish(" in main_text


def test_esp32_mtls_certs_present_when_certs_dir_exists():
    certs_dir = REPO_ROOT / "deployments" / "emqx" / "certs"
    if not certs_dir.exists():
        return
    client_dir = certs_dir / "clients" / "esp32-transformer-01"
    assert (certs_dir / "ca.crt").is_file()
    assert (client_dir / "esp32-transformer-01.crt").is_file()
    assert (client_dir / "esp32-transformer-01.key").is_file()