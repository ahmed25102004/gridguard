#ifndef CONFIG_H
#define CONFIG_H

// GridGuard ESP32 Hardware Prototype Configuration
// Substation Asset Telemetry & Sensor Definitions

// Wi-Fi Credentials (overridden via environment or provisioning)
#ifndef WIFI_SSID
#define WIFI_SSID "GridGuard-AP"
#define WIFI_PASSWORD "GridGuardSecurePass123"
#endif

// EMQX MQTT Broker Settings (optional if using MQTT transport)
#ifndef MQTT_SERVER
#define MQTT_SERVER "192.168.1.100"
#define MQTT_PORT 1883
#define MQTT_USER "gridguard_esp32"
#define MQTT_PASSWORD "Esp32SecureMqtt2026"
#endif

// Direct HTTP JSON Ingestion to GridGuard Backend (set your PC LAN IP on the same Wi-Fi)
#ifndef ENABLE_HTTP_INGEST
#define ENABLE_HTTP_INGEST 1
#endif
#ifndef ENABLE_MQTT_INGEST
#define ENABLE_MQTT_INGEST 0
#endif
#ifndef BACKEND_INGEST_URL
#define BACKEND_INGEST_URL "http://192.168.1.100:8000/telemetry/ingest"
#endif
#ifndef DEVICE_INGEST_KEY
#define DEVICE_INGEST_KEY "gridguard-esp32-dev-key-2026"
#endif

// Hardware Identification & Scoping (matches DB Asset code case-insensitively)
#define SUBSTATION_ID "sub-cairo-north"
#define FEEDER_ID "feeder-01"
#define ASSET_ID "AST-TRF-001"
#define RATED_POWER_W 2200.0f

// Telemetry MQTT Topic Namespace matching GridGuard standard:
// grid/substations/{sub_id}/feeders/{feeder_id}/assets/{asset_id}/telemetry
#define MQTT_TELEMETRY_TOPIC "grid/substations/" SUBSTATION_ID "/feeders/" FEEDER_ID "/assets/" ASSET_ID "/telemetry"

// Hardware Pin Definitions for ESP32
#define PIN_PZEM_RX 16
#define PIN_PZEM_TX 17
#define PIN_ONEWIRE_BUS 4
#define PIN_STATUS_LED 2

#define TELEMETRY_INTERVAL_MS 1000 // 1 Hz publish rate

#endif // CONFIG_H
