#ifndef SENSOR_READER_H
#define SENSOR_READER_H

#include <Arduino.h>

// Invalid or unavailable readings are reported as NAN (serialized as JSON null).
struct SensorReadings {
    float oil_temperature_c;
    float voltage_v;
    float current_a;
    float power_w;
    float frequency_hz;
    float power_factor;
    float load_percent;      // derived: power_w / RATED_POWER_W * 100
    float sf6_pressure_bar;  // simulated (no physical sensor)
};

void sensorsBegin();
void sensorsUpdate();          // call every loop(): non-blocking DS18B20 state machine
SensorReadings sensorsRead();  // snapshot, called at publish time

uint32_t sensorTemperatureErrorCount();
uint32_t sensorPzemErrorCount();

#endif
