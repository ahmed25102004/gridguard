#ifndef CONFIG_H
#define CONFIG_H

// GridGuard - Sprint 4 ESP32 Configuration

// MQTT over TLS
#define MQTT_PORT 8883
#define ENABLE_MQTT_INGEST 1
#define ENABLE_HTTP_INGEST 0

// Hardware Identification
#define SUBSTATION_ID "sub-cairo-north"
#define FEEDER_ID "feeder-01"
#define ASSET_ID "AST-TRF-001"

#define RATED_POWER_W 2200.0f

// MQTT Topic
#define MQTT_TELEMETRY_TOPIC \
    "grid/substations/" SUBSTATION_ID \
    "/feeders/" FEEDER_ID \
    "/assets/" ASSET_ID "/telemetry"

// ESP32 Hardware Pins
#define PIN_PZEM_RX 16
#define PIN_PZEM_TX 17
#define PIN_ONEWIRE_BUS 4
#define PIN_STATUS_LED 2

// Telemetry Interval
#define TELEMETRY_INTERVAL_MS 5000

#endif
