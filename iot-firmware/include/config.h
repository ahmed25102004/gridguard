#ifndef CONFIG_H
#define CONFIG_H

// GridGuard - Sprint 4 ESP32 Configuration (non-secret settings only).
// WiFi/MQTT credentials and certificates live in secrets.h (untracked).

// MQTT over TLS (mutual TLS) - EMQX listener
#define MQTT_PORT 8883
#define ENABLE_MQTT_INGEST 1
#define ENABLE_HTTP_INGEST 0

// Hardware identification
#define SUBSTATION_ID "sub-cairo-north"
#define FEEDER_ID "feeder-01"
#define ASSET_ID "AST-TRF-001"
#define DEVICE_CLIENT_ID "esp32-transformer-01"

// NOTE: EMQX ACL allows publish only to .../assets/${username}/telemetry,
// so MQTT_USER in secrets.h MUST be exactly equal to ASSET_ID.
#define RATED_POWER_W 2200.0f

// No SF6 pressure sensor exists on the bench prototype. This value is a
// configurable simulated reading (bar). Alert threshold in the spec is < 5.0 bar.
#define SF6_PRESSURE_SIMULATED_BAR 6.0f

// MQTT topic: grid/substations/{sub_id}/feeders/{feeder_id}/assets/{asset_id}/telemetry
#define MQTT_TELEMETRY_TOPIC \
    "grid/substations/" SUBSTATION_ID \
    "/feeders/" FEEDER_ID \
    "/assets/" ASSET_ID "/telemetry"

// ESP32 pins
#define PIN_PZEM_RX 16
#define PIN_PZEM_TX 17
#define PIN_ONEWIRE_BUS 4
#define PIN_STATUS_LED 2

// Timing (override with -D build flags if needed)
#ifndef TELEMETRY_INTERVAL_MS
#define TELEMETRY_INTERVAL_MS 5000
#endif
#ifndef WIFI_RETRY_INTERVAL_MS
#define WIFI_RETRY_INTERVAL_MS 10000
#endif
#ifndef MQTT_RETRY_INTERVAL_MS
#define MQTT_RETRY_INTERVAL_MS 5000
#endif
#ifndef DS18B20_CONVERSION_MS
#define DS18B20_CONVERSION_MS 800
#endif
#ifndef PROBE_RESCAN_INTERVAL_MS
#define PROBE_RESCAN_INTERVAL_MS 5000
#endif

#define NTP_SERVER "pool.ntp.org"

#endif
