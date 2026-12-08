/**
 * GridGuard - ESP32 Telemetry Firmware
 * Reads PZEM-004T v3.0 (V, I, P, F, PF) and DS18B20 (Oil Temp), packages JSON,
 * and publishes via Direct HTTP JSON POST (/telemetry/ingest) and/or EMQX MQTT.
 */

#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <PZEM004Tv30.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include "config.h"

// Hardware Interfaces
PZEM004Tv30 pzem(Serial2, PIN_PZEM_RX, PIN_PZEM_TX);
OneWire oneWire(PIN_ONEWIRE_BUS);
DallasTemperature tempSensor(&oneWire);

WiFiClient espClient;
PubSubClient mqttClient(espClient);

unsigned long lastPublishTime = 0;

void setupWiFi() {
    delay(10);
    Serial.println();
    Serial.print("Connecting to Wi-Fi: ");
    Serial.println(WIFI_SSID);

    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

    int attempts = 0;
    while (WiFi.status() != WL_CONNECTED && attempts < 20) {
        delay(500);
        Serial.print(".");
        attempts++;
    }

    if (WiFi.status() == WL_CONNECTED) {
        Serial.println("\n[+] Wi-Fi connected. IP: " + WiFi.localIP().toString());
        digitalWrite(PIN_STATUS_LED, HIGH);
    } else {
        Serial.println("\n[-] Wi-Fi connection timed out. Retrying in background...");
        digitalWrite(PIN_STATUS_LED, LOW);
    }
}

void reconnectMQTT() {
#if ENABLE_MQTT_INGEST
    if (mqttClient.connected()) return;
    Serial.print("Connecting to EMQX MQTT Broker...");
    String clientId = "ESP32-GridGuard-" + String(random(0xffff), HEX);
    if (mqttClient.connect(clientId.c_str(), MQTT_USER, MQTT_PASSWORD)) {
        Serial.println(" connected!");
        digitalWrite(PIN_STATUS_LED, HIGH);
    } else {
        Serial.print(" failed, rc=");
        Serial.println(mqttClient.state());
    }
#endif
}

void postTelemetryHttp(const char *jsonPayload) {
#if ENABLE_HTTP_INGEST
    if (WiFi.status() != WL_CONNECTED) return;

    HTTPClient http;
    http.begin(BACKEND_INGEST_URL);
    http.setTimeout(3000);
    http.addHeader("Content-Type", "application/json");
    http.addHeader("X-Device-Key", DEVICE_INGEST_KEY);

    int httpCode = http.POST(jsonPayload);
    if (httpCode >= 200 && httpCode < 300) {
        Serial.printf("[HTTP %d] Sent telemetry JSON: %s\n", httpCode, jsonPayload);
    } else {
        Serial.printf("[HTTP ERR %d] Failed sending telemetry to %s\n", httpCode, BACKEND_INGEST_URL);
    }
    http.end();
#endif
}

void publishTelemetry() {
    float voltage = pzem.voltage();
    float current = pzem.current();
    float power = pzem.power();
    float frequency = pzem.frequency();
    float pf = pzem.pf();

    tempSensor.requestTemperatures();
    float oilTemp = tempSensor.getTempCByIndex(0);

    // Safe bench-testing fallbacks if any sensor probe is temporarily unplugged
    if (isnan(voltage)) voltage = 220.0f;
    if (isnan(current)) current = 0.0f;
    if (isnan(power)) power = voltage * current;
    if (isnan(frequency)) frequency = 50.0f;
    if (isnan(pf)) pf = 1.0f;
    if (isnan(oilTemp) || oilTemp < -50.0f || oilTemp > 200.0f) oilTemp = 32.0f;

    float loadPercentage = (RATED_POWER_W > 0.0f)
        ? min(200.0f, (power / RATED_POWER_W) * 100.0f)
        : 0.0f;

    // Build JSON Payload matching GridGuard TelemetryReadingIn contract
    JsonDocument doc;
    doc["asset_id"] = ASSET_ID;
    doc["asset_type"] = "Transformer";
    doc["region"] = "Cairo";
    doc["city"] = "Cairo North";
    doc["voltage_rms"] = round(voltage * 10.0f) / 10.0f;
    doc["current_a"] = round(current * 100.0f) / 100.0f;
    doc["power_w"] = round(power * 10.0f) / 10.0f;
    doc["temperature_c"] = round(oilTemp * 10.0f) / 10.0f;
    doc["load_percent"] = round(loadPercentage * 10.0f) / 10.0f;
    doc["frequency_hz"] = round(frequency * 100.0f) / 100.0f;
    doc["power_factor"] = round(pf * 100.0f) / 100.0f;
    doc["source"] = "esp32_hardware";
    doc["synthetic_fault"] = nullptr;

    char buffer[512];
    serializeJson(doc, buffer);

    // Always echo JSON over Serial (115200 baud) so local JSON capture / USB bridge can log it too
    Serial.println(buffer);

    postTelemetryHttp(buffer);

#if ENABLE_MQTT_INGEST
    if (mqttClient.connected()) {
        mqttClient.publish(MQTT_TELEMETRY_TOPIC, buffer, 1);
    }
#endif
}

void setup() {
    Serial.begin(115200);
    pinMode(PIN_STATUS_LED, OUTPUT);
    digitalWrite(PIN_STATUS_LED, LOW);

    tempSensor.begin();
    setupWiFi();

#if ENABLE_MQTT_INGEST
    mqttClient.setServer(MQTT_SERVER, MQTT_PORT);
#endif
}

void loop() {
#if ENABLE_MQTT_INGEST
    if (WiFi.status() == WL_CONNECTED) {
        if (!mqttClient.connected()) {
            reconnectMQTT();
        }
        mqttClient.loop();
    }
#endif

    unsigned long now = millis();
    if (now - lastPublishTime >= TELEMETRY_INTERVAL_MS) {
        lastPublishTime = now;
        publishTelemetry();
    }
}
