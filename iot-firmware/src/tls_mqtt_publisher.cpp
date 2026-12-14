#include "tls_mqtt_publisher.h"

#include <ArduinoJson.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <math.h>
#include <time.h>

#include "config.h"
#include "secrets.h"

// ---------------------------------------------------------------------------
// payload_formatter
// ---------------------------------------------------------------------------

static constexpr time_t MIN_VALID_EPOCH = 1760000000;  // NTP considered synced after this

static bool isTimeSynced() {
    return time(nullptr) >= MIN_VALID_EPOCH;
}

static bool isoTimestamp(char *out, size_t size) {
    if (!isTimeSynced()) {
        return false;
    }
    const time_t now = time(nullptr);
    struct tm utc;
    gmtime_r(&now, &utc);
    return strftime(out, size, "%Y-%m-%dT%H:%M:%SZ", &utc) > 0;
}

static void setNumberOrNull(JsonDocument &doc, const char *key, float value, float scale) {
    if (isnan(value) || !isfinite(value)) {
        doc[key] = nullptr;  // sensor error -> JSON null, never a fake value
    } else {
        doc[key] = roundf(value * scale) / scale;
    }
}

size_t buildTelemetryPayload(const SensorReadings &r, char *buffer, size_t bufferSize) {
    JsonDocument doc;
    doc["asset_id"] = ASSET_ID;
    doc["asset_type"] = "Transformer";

    // TelemetryPayload contract: temperature, load_percentage, sf6_pressure, timestamp
    setNumberOrNull(doc, "temperature", r.oil_temperature_c, 10.0f);
    setNumberOrNull(doc, "load_percentage", r.load_percent, 10.0f);
    setNumberOrNull(doc, "sf6_pressure", r.sf6_pressure_bar, 100.0f);

    char ts[25];
    if (isoTimestamp(ts, sizeof(ts))) {
        doc["timestamp"] = ts;
    } else {
        doc["timestamp"] = nullptr;  // backend falls back to receive time
    }

    // Extra PZEM measurements
    setNumberOrNull(doc, "voltage_rms", r.voltage_v, 10.0f);
    setNumberOrNull(doc, "current_a", r.current_a, 100.0f);
    setNumberOrNull(doc, "power_w", r.power_w, 10.0f);
    setNumberOrNull(doc, "frequency_hz", r.frequency_hz, 100.0f);
    setNumberOrNull(doc, "power_factor", r.power_factor, 100.0f);

    doc["sf6_simulated"] = true;  // no physical SF6 sensor on the bench prototype
    doc["source"] = "esp32_hardware";
    doc["device_id"] = DEVICE_CLIENT_ID;

    if (measureJson(doc) >= bufferSize) {
        return 0;
    }
    return serializeJson(doc, buffer, bufferSize);
}

// ---------------------------------------------------------------------------
// tls_mqtt_client: WiFi + mutual-TLS MQTT with a non-blocking reconnect state machine
// ---------------------------------------------------------------------------

static WiFiClientSecure secureClient;
static PubSubClient mqttClient(secureClient);

static LinkState linkState = LinkState::WIFI_CONNECTING;
static unsigned long lastWifiAttempt = 0;
static unsigned long lastMqttAttempt = 0;
static uint32_t publishFailures = 0;

const char *publisherStateName() {
    switch (linkState) {
        case LinkState::WIFI_CONNECTING: return "WIFI_CONNECTING";
        case LinkState::MQTT_CONNECTING: return "MQTT_CONNECTING";
        case LinkState::ONLINE: return "ONLINE";
    }
    return "UNKNOWN";
}

LinkState publisherState() {
    return linkState;
}

static void setState(LinkState next) {
    if (next != linkState) {
        linkState = next;
        Serial.printf("[LINK] state -> %s\n", publisherStateName());
    }
}

static void startWifi() {
    WiFi.disconnect();
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    lastWifiAttempt = millis();
}

void publisherBegin() {
    secureClient.setCACert(CA_CERT);
    secureClient.setCertificate(CLIENT_CERT);
    secureClient.setPrivateKey(CLIENT_KEY);
    secureClient.setHandshakeTimeout(8);  // seconds, bounds the blocking TLS handshake

    mqttClient.setServer(MQTT_SERVER, MQTT_PORT);
    mqttClient.setBufferSize(1024);
    mqttClient.setSocketTimeout(5);
    mqttClient.setKeepAlive(30);

    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(false);  // the state machine owns reconnection
    Serial.printf("[WIFI] Connecting to %s\n", WIFI_SSID);
    startWifi();
    setState(LinkState::WIFI_CONNECTING);
}

static void tryMqttConnect() {
    // TLS certificate validity checks need a correct clock, so wait for NTP first.
    if (!isTimeSynced()) {
        Serial.println("[TIME] Waiting for NTP sync before TLS handshake...");
        return;
    }

    Serial.println("[MQTT] TLS handshake + connect to EMQX (port 8883)...");
    if (mqttClient.connect(DEVICE_CLIENT_ID, MQTT_USER, MQTT_PASSWORD)) {
        Serial.println("[MQTT] mTLS session established.");
        setState(LinkState::ONLINE);
        return;
    }

    char tlsError[100] = {0};
    secureClient.lastError(tlsError, sizeof(tlsError));
    Serial.printf("[MQTT] Connect failed. mqtt_state=%d tls_error=%s\n", mqttClient.state(), tlsError);
}

void publisherLoop() {
    const unsigned long now = millis();

    switch (linkState) {
        case LinkState::WIFI_CONNECTING:
            if (WiFi.status() == WL_CONNECTED) {
                Serial.printf("[WIFI] Connected. IP=%s\n", WiFi.localIP().toString().c_str());
                configTime(0, 0, NTP_SERVER);
                lastMqttAttempt = now - MQTT_RETRY_INTERVAL_MS;  // try MQTT immediately
                setState(LinkState::MQTT_CONNECTING);
            } else if (now - lastWifiAttempt >= WIFI_RETRY_INTERVAL_MS) {
                Serial.println("[WIFI] Not connected yet. Retrying...");
                startWifi();
            }
            break;

        case LinkState::MQTT_CONNECTING:
            if (WiFi.status() != WL_CONNECTED) {
                Serial.println("[WIFI] Connection lost.");
                startWifi();
                setState(LinkState::WIFI_CONNECTING);
            } else if (now - lastMqttAttempt >= MQTT_RETRY_INTERVAL_MS) {
                lastMqttAttempt = now;
                tryMqttConnect();
            }
            break;

        case LinkState::ONLINE:
            if (WiFi.status() != WL_CONNECTED) {
                Serial.println("[WIFI] Connection lost.");
                startWifi();
                setState(LinkState::WIFI_CONNECTING);
            } else if (!mqttClient.connected()) {
                Serial.printf("[MQTT] Broker dropped connection (state=%d).\n", mqttClient.state());
                lastMqttAttempt = now;  // wait one retry interval before reconnecting
                setState(LinkState::MQTT_CONNECTING);
            } else {
                mqttClient.loop();
            }
            break;
    }
}

bool publisherPublish(const SensorReadings &readings) {
    if (linkState != LinkState::ONLINE || !mqttClient.connected()) {
        Serial.printf("[TELEMETRY] Link %s - skipping publish.\n", publisherStateName());
        return false;
    }

    char payload[512];
    if (buildTelemetryPayload(readings, payload, sizeof(payload)) == 0) {
        Serial.println("[TELEMETRY] JSON serialization failed.");
        return false;
    }

    Serial.println(payload);
    const bool ok = mqttClient.publish(MQTT_TELEMETRY_TOPIC, payload, false);
    if (ok) {
        Serial.println("[MQTT] Telemetry published.");
    } else {
        publishFailures++;
        Serial.printf("[MQTT] Publish failed. failures=%lu\n", static_cast<unsigned long>(publishFailures));
    }
    return ok;
}
