# GridGuard IoT mTLS Device Enrollment & CRL Operations (Sprint 3 / Lane 7)

This runbook documents how to issue X.509 client certificates, publish and verify Certificate Revocation Lists (`ca.crl`), run the `crl-server` and EMQX mTLS listener (`8883`), operate the secure MQTT client, and run the security test suite.

## Prerequisites

- OpenSSL (`openssl`) and Git Bash on Windows (or standard POSIX shell + `openssl` on Linux).
- Python 3.11+ with `paho-mqtt` and `pytest`.
- Private CA files (`ca.crt`, `ca.key`) and EMQX server certificate (`server.crt`, `server.key`) under `deployments/emqx/certs/`.
- EMQX mTLS listener config at `deployments/emqx/mtls_listener.conf` (TLS 1.3 only, `TLS_AES_256_GCM_SHA384` and `TLS_CHACHA20_POLY1305_SHA256`, `verify_peer`, and CRL checking).

## 1. Issue Device Certificates & Generate CRL

Each physical device or simulator instance (such as `esp32-transformer-01` or `iot-simulator-01`) receives its own certificate and private key under `deployments/emqx/certs/clients/<device-id>/`:

```bash
./scripts/generate_client_certs.sh issue esp32-transformer-01
./scripts/generate_client_certs.sh issue iot-simulator-01
$bash = "C:\Program Files\Git\bin\bash.exe"
& $bash -c 'cd /c/Users/welcome/gridguard && CERT_DIR="C:/Users/welcome/gridguard/deployments/emqx/certs" ./scripts/generate_client_certs.sh issue esp32-transformer-01'
./scripts/generate_client_certs.sh revoke revoked-sensor-test
openssl crl -in deployments/emqx/certs/ca.crl -noout -text
docker compose -f deployments/docker-compose.iot.secure.yml up -d
python iot-simulator\src\secure_mqtt_client.py --client-id esp32-transformer-01 --check-only
$env:MQTT_BROKER_HOST = "localhost"
$env:MQTT_BROKER_PORT = "8883"
python iot-simulator\src\secure_mqtt_client.py --client-id esp32-transformer-01 --count 3 --interval 2
python -m pytest tests/security/test_mtls_handshake.py -v
ِ'@ -replace "`r`n", "`n"

[System.IO.File]::WriteAllText(
    "$PWD\docs\security\MTLS_DEVICE_ENROLLMENT.md",
    $cleanDoc,
    [System.Text.UTF8Encoding]::new($false)
)

git add docs/security/MTLS_DEVICE_ENROLLMENT.md
git commit --amend --no-edit
git log -n 1 --stat