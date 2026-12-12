/**
- GridGuard - Sprint 4 - ESP32 Transformer Node
- DS18B20 oil temperature + PZEM-004T electrical metering,
- published as JSON over MQTT with TLS (mutual TLS) to EMQX port 8883.
 *
- sensor_reader.cpp      -> sensor_drivers
- tls_mqtt_publisher.cpp -> tls_mqtt_client + payload_formatter
 */

#include <Arduino.h>

#include "config.h"
#include "src/sensor_reader.h"
#include "src/tls_mqtt_publisher.h"

static unsigned long lastTelemetryMs = 0;

void setup() {
    Serial.begin(115200);
    pinMode(PIN_STATUS_LED, OUTPUT);
    digitalWrite(PIN_STATUS_LED, LOW);

    Serial.println();
    Serial.println("==================================");
    Serial.println(" GridGuard ESP32 Transformer Node");
    Serial.println(" MQTT over TLS (mutual TLS)");
    Serial.println("==================================");

    sensorsBegin();
    publisherBegin();
}

void loop() {
    sensorsUpdate();    // non-blocking DS18B20 state machine
    publisherLoop();    // non-blocking WiFi/MQTT reconnect state machine

    digitalWrite(PIN_STATUS_LED, publisherState() == LinkState::ONLINE ? HIGH : LOW);

    const unsigned long now = millis();
    if (now - lastTelemetryMs >= TELEMETRY_INTERVAL_MS) {
        lastTelemetryMs = now;
        publisherPublish(sensorsRead());
    }

    delay(2);  // yields to the RTOS so the watchdog is never starved
}
