# GridGuard ESP32 IoT Firmware (Sprint 4 - Lane 7)

ESP32 transformer node: reads a DS18B20 oil-temperature probe and a PZEM-004T v3.0
meter, then publishes JSON telemetry to EMQX over **MQTT with mutual TLS (port 8883)**.

## Layout
| File | Section | Role |
|---|---|---|
| `esp32_transformer_node.ino` | esp32_firmware | `setup()` / `loop()` wiring |
| `src/sensor_reader.cpp` | sensor_drivers | Non-blocking DS18B20 + PZEM reads, CRC/error handling |
| `src/tls_mqtt_publisher.cpp` | tls_mqtt_client, payload_formatter | WiFiClientSecure mTLS, reconnect state machine, JSON builder |
| `include/config.h` | - | Non-secret settings (topic, pins, intervals) |
| `secrets.h.template` | - | Template for `include/secrets.h` (git-ignored) |

## Hardware
* ESP32 DevKit V1
* PZEM-004T v3.0 on UART2: RX2 = GPIO16, TX2 = GPIO17
* DS18B20 on GPIO4 (needs a 4.7 kOhm pull-up to 3.3V)
* **SF6 pressure:** there is no physical SF6 sensor. `sf6_pressure` is a simulated,
  configurable value (`SF6_PRESSURE_SIMULATED_BAR` in `config.h`) and the payload
  carries `"sf6_simulated": true`.

## Setup
1. Copy `secrets.h.template` to `include/secrets.h` and fill in WiFi, broker host,
   MQTT password, and the CA / client certificate / client key
   (generate them with `scripts/generate_client_certs.sh`).
2. `MQTT_USER` **must equal `ASSET_ID`** (`AST-TRF-001`): the EMQX ACL only allows
   publishing to `.../assets/${username}/telemetry`.
3. Build / flash / monitor:
```bash
cd iot-firmware
pio run
pio run --target upload
pio device monitor -b 115200
```
`include/secrets.h` is git-ignored. Never commit it.

## Behaviour
* Publishes every **5 s** (`TELEMETRY_INTERVAL_MS`); the main loop never blocks, so the
  watchdog is never starved.
* Connection state machine: `WIFI_CONNECTING -> MQTT_CONNECTING -> ONLINE`; WiFi and broker
  drops are retried automatically.
* TLS handshake starts only after NTP time is synced (certificate validity needs a clock).
* Sensor failures (DS18B20 CRC error / disconnected probe, PZEM read failure) are logged
  with `[SENSOR]` and the affected field is sent as JSON `null`. No fake values are invented.

## Topic
```text
grid/substations/sub-cairo-north/feeders/feeder-01/assets/AST-TRF-001/telemetry
```

## Payload
```json
{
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
  "sf6_simulated": true,
  "source": "esp32_hardware",
  "device_id": "esp32-transformer-01"
}
```
`load_percentage` = PZEM active power / `RATED_POWER_W` x 100.

## Tests
```bash
python -m pytest tests/hardware/test_esp32_telemetry.py -v
RUN_PIO_BUILD=1 python -m pytest tests/hardware/test_esp32_telemetry.py -v   # also compiles
```
Live test (real ESP32 + EMQX): set `MQTT_TEST_HOST`, `MQTT_TEST_CA`, `MQTT_TEST_CERT`,
`MQTT_TEST_KEY`, `MQTT_TEST_USER`, `MQTT_TEST_PASSWORD`.
