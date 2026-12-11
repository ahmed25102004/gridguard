/**
 * GridGuard - Sprint 4
 * ESP32 Transformer Telemetry
 *
 * Sensors:
 *   - PZEM-004T v3.0
 *   - DS18B20
 *
 * Communication:
 *   - MQTT over TLS
 *   - Mutual TLS client authentication
 *   - CA certificate verification
 *
 * Note:
 *   EMQX must enforce TLS 1.3 on its listener.
 */

#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <PZEM004Tv30.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <math.h>
#include <time.h>

#include "config.h"
#include "secrets.h"

// --------------------------------------------------
// Configuration
// --------------------------------------------------

static constexpr unsigned long WIFI_RETRY_INTERVAL_MS = 10000;
static constexpr unsigned long MQTT_RETRY_INTERVAL_MS = 5000;
static constexpr unsigned long DS18B20_CONVERSION_MS = 750;

static constexpr char DEVICE_CLIENT_ID[] = "esp32-transformer-01";
static constexpr char NTP_SERVER[] = "pool.ntp.org";

// --------------------------------------------------
// Hardware
// --------------------------------------------------

PZEM004Tv30 pzem(Serial2, PIN_PZEM_RX, PIN_PZEM_TX);

OneWire oneWire(PIN_ONEWIRE_BUS);
DallasTemperature tempSensor(&oneWire);

// --------------------------------------------------
// Secure MQTT
// --------------------------------------------------

WiFiClientSecure secureClient;
PubSubClient mqttClient(secureClient);

// --------------------------------------------------
// Runtime state
// --------------------------------------------------

unsigned long lastTelemetryTime = 0;
unsigned long lastWiFiAttempt = 0;
unsigned long lastMQTTAttempt = 0;
unsigned long temperatureReadyAt = 0;

bool temperatureConversionPending = false;
float oilTemperatureC = NAN;

// --------------------------------------------------
// Wi-Fi
// --------------------------------------------------

void maintainWiFi() {
    if (WiFi.status() == WL_CONNECTED) {
        return;
    }

    unsigned long now = millis();
    if (now - lastWiFiAttempt < WIFI_RETRY_INTERVAL_MS) {
        return;
    }

    lastWiFiAttempt = now;
    Serial.println("[WiFi] Connection lost. Reconnecting...");

    WiFi.disconnect();
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    digitalWrite(PIN_STATUS_LED, LOW);
}

// --------------------------------------------------
// Time synchronization
// --------------------------------------------------

void initializeTime() {
    configTime(0, 0, NTP_SERVER);
    Serial.println("[TIME] NTP synchronization requested.");
}

bool getTimestamp(time_t &timestamp) {
    time(&timestamp);
    return timestamp >= 1760000000;
}

// --------------------------------------------------
// DS18B20 non-blocking temperature acquisition
// --------------------------------------------------

void updateTemperature() {
    unsigned long now = millis();

    if (!temperatureConversionPending) {
        tempSensor.requestTemperatures();
        temperatureReadyAt = now + DS18B20_CONVERSION_MS;
        temperatureConversionPending = true;
        return;
    }

    if (static_cast<long>(now - temperatureReadyAt) < 0) {
        return;
    }

    float reading = tempSensor.getTempCByIndex(0);
    if (reading != DEVICE_DISCONNECTED_C &&
        !isnan(reading) &&
        isfinite(reading) &&
        reading >= -55.0f &&
        reading <= 125.0f) {
        oilTemperatureC = reading;
    } else {
        oilTemperatureC = NAN;
        Serial.println("[SENSOR] DS18B20 reading unavailable.");
    }

    temperatureConversionPending = false;
}

// --------------------------------------------------
// MQTT connection
// --------------------------------------------------

void maintainMQTT() {
#if ENABLE_MQTT_INGEST
    if (WiFi.status() != WL_CONNECTED) {
        return;
    }

    if (mqttClient.connected()) {
        return;
    }

    unsigned long now = millis();
    if (now - lastMQTTAttempt < MQTT_RETRY_INTERVAL_MS) {
        return;
    }

    lastMQTTAttempt = now;
    Serial.println("[MQTT] Connecting to secure EMQX broker...");

    bool connected = mqttClient.connect(
        DEVICE_CLIENT_ID,
        MQTT_USER,
        MQTT_PASSWORD
    );

    if (connected) {
        Serial.println("[MQTT] Secure connection established.");
        digitalWrite(PIN_STATUS_LED, HIGH);
    } else {
        Serial.printf("[MQTT] Connection failed. State: %d\n", mqttClient.state());
        digitalWrite(PIN_STATUS_LED, LOW);
    }
#endif
}

// --------------------------------------------------
// Sensor validation
// --------------------------------------------------

bool isValidMetric(float value) {
    return !isnan(value) && isfinite(value);
}

void setRoundedOrNull(JsonDocument &doc, const char *key, float value, float scale) {
    if (isValidMetric(value)) {
        doc[key] = roundf(value * scale) / scale;
    } else {
        doc[key] = nullptr;
    }
}

// --------------------------------------------------
// Telemetry publication
// --------------------------------------------------

void publishTelemetry() {
#if ENABLE_MQTT_INGEST
    if (!mqttClient.connected()) {
        Serial.println("[TELEMETRY] MQTT unavailable. Skipping publish.");
        return;
    }

    float voltage = pzem.voltage();
    float current = pzem.current();
    float power = pzem.power();
    float frequency = pzem.frequency();
    float powerFactor = pzem.pf();

    float loadPercentage = NAN;
    if (isValidMetric(power) && RATED_POWER_W > 0.0f) {
        loadPercentage = (power / RATED_POWER_W) * 100.0f;
    }

    JsonDocument doc;
    doc["asset_id"] = ASSET_ID;
    doc["asset_type"] = "Transformer";
    doc["region"] = "Cairo";
    doc["city"] = "Cairo North";

    setRoundedOrNull(doc, "voltage_rms", voltage, 10.0f);
    setRoundedOrNull(doc, "current_a", current, 100.0f);
    setRoundedOrNull(doc, "power_w", power, 10.0f);
    setRoundedOrNull(doc, "temperature_c", oilTemperatureC, 10.0f);
    setRoundedOrNull(doc, "load_percent", loadPercentage, 10.0f);
    setRoundedOrNull(doc, "frequency_hz", frequency, 100.0f);
    setRoundedOrNull(doc, "power_factor", powerFactor, 100.0f);

    doc["source"] = "esp32_hardware";
    doc["device_id"] = DEVICE_CLIENT_ID;
    doc["synthetic_fault"] = nullptr;

    time_t timestamp;
    if (getTimestamp(timestamp)) {
        doc["timestamp"] = static_cast<long>(timestamp);
    } else {
        doc["timestamp"] = nullptr;
    }

    char payload[768];
    size_t payloadLength = serializeJson(doc, payload, sizeof(payload));

    if (payloadLength == 0 || payloadLength >= sizeof(payload)) {
        Serial.println("[TELEMETRY] JSON serialization failed.");
        return;
    }

    Serial.println("[TELEMETRY] Payload:");
    Serial.println(payload);

    // PubSubClient publishes QoS 0; third argument is retained flag.
    bool published = mqttClient.publish(MQTT_TELEMETRY_TOPIC, payload, false);
    if (published) {
        Serial.println("[MQTT] Telemetry published.");
    } else {
        Serial.println("[MQTT] Telemetry publish failed.");
    }
#endif
}

// --------------------------------------------------
// Setup
// --------------------------------------------------

void setup() {
    Serial.begin(115200);

    pinMode(PIN_STATUS_LED, OUTPUT);
    digitalWrite(PIN_STATUS_LED, LOW);

    tempSensor.begin();
    tempSensor.setWaitForConversion(false);

#if ENABLE_MQTT_INGEST
    secureClient.setCACert(CA_CERT);
    secureClient.setCertificate(CLIENT_CERT);
    secureClient.setPrivateKey(CLIENT_KEY);
    secureClient.setHandshakeTimeout(10);

    mqttClient.setServer(MQTT_SERVER, MQTT_PORT);
    mqttClient.setBufferSize(1024);
    mqttClient.setSocketTimeout(5);
    mqttClient.setKeepAlive(30);
#endif

    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

    lastWiFiAttempt = millis();

    Serial.println();
    Serial.println("==================================");
    Serial.println(" GridGuard ESP32 Secure Firmware");
    Serial.println(" MQTT Mutual TLS Authentication");
    Serial.println("==================================");

    initializeTime();
    updateTemperature();
}

// --------------------------------------------------
// Main loop
// --------------------------------------------------

void loop() {
    maintainWiFi();

    if (WiFi.status() == WL_CONNECTED) {
        maintainMQTT();
    }

    if (mqttClient.connected()) {
        mqttClient.loop();
    }

    updateTemperature();

    unsigned long now = millis();
    if (now - lastTelemetryTime >= TELEMETRY_INTERVAL_MS) {
        lastTelemetryTime = now;
        publishTelemetry();
    }

    delay(2);
}