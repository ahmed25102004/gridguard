#ifndef TLS_MQTT_PUBLISHER_H
#define TLS_MQTT_PUBLISHER_H

#include <Arduino.h>
#include "sensor_reader.h"

enum class LinkState : uint8_t {
    WIFI_CONNECTING,
    MQTT_CONNECTING,
    ONLINE
};

void publisherBegin();
void publisherLoop();                                  // call every loop(), never blocks long
bool publisherPublish(const SensorReadings &readings); // true if the broker accepted the message
LinkState publisherState();
const char *publisherStateName();

// payload_formatter: builds the TelemetryPayload JSON. Returns bytes written, 0 on failure.
size_t buildTelemetryPayload(const SensorReadings &readings, char *buffer, size_t bufferSize);

#endif
