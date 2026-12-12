#include "sensor_reader.h"

#include <DallasTemperature.h>
#include <OneWire.h>
#include <PZEM004Tv30.h>
#include <math.h>

#include "config.h"

static PZEM004Tv30 pzem(Serial2, PIN_PZEM_RX, PIN_PZEM_TX);
static OneWire oneWire(PIN_ONEWIRE_BUS);
static DallasTemperature tempSensor(&oneWire);
static DeviceAddress probeAddress;

static bool probeFound = false;
static bool conversionPending = false;
static unsigned long conversionReadyAt = 0;
static unsigned long lastProbeScan = 0;
static float oilTemperatureC = NAN;
static uint32_t temperatureErrors = 0;
static uint32_t pzemErrors = 0;

static bool isValid(float value) {
    return !isnan(value) && isfinite(value);
}

void sensorsBegin() {
    tempSensor.begin();
    tempSensor.setWaitForConversion(false);  // never block the main loop

    probeFound = tempSensor.getAddress(probeAddress, 0);
    if (probeFound) {
        tempSensor.setResolution(probeAddress, 12);
        Serial.println("[SENSOR] DS18B20 probe detected.");
    } else {
        Serial.println("[SENSOR] DS18B20 probe NOT found on OneWire bus.");
    }
    lastProbeScan = millis();
}

void sensorsUpdate() {
    const unsigned long now = millis();

    // Probe missing: re-scan the bus periodically instead of every loop.
    if (!probeFound) {
        if (now - lastProbeScan < PROBE_RESCAN_INTERVAL_MS) {
            return;
        }
        lastProbeScan = now;
        tempSensor.begin();
        probeFound = tempSensor.getAddress(probeAddress, 0);
        oilTemperatureC = NAN;
        conversionPending = false;
        if (!probeFound) {
            temperatureErrors++;
            Serial.println("[SENSOR] DS18B20 probe still missing (check wiring / 4.7k pull-up).");
            return;
        }
        tempSensor.setResolution(probeAddress, 12);
        Serial.println("[SENSOR] DS18B20 probe re-detected.");
    }

    if (!conversionPending) {
        tempSensor.requestTemperatures();
        conversionReadyAt = now + DS18B20_CONVERSION_MS;
        conversionPending = true;
        return;
    }

    if (static_cast<long>(now - conversionReadyAt) < 0) {
        return;
    }
    conversionPending = false;

    const float reading = tempSensor.getTempC(probeAddress);

    // DallasTemperature returns DEVICE_DISCONNECTED_C when the scratchpad CRC
    // check fails or the probe stops answering: log it and keep running.
    if (reading == DEVICE_DISCONNECTED_C) {
        temperatureErrors++;
        oilTemperatureC = NAN;
        probeFound = false;  // force re-scan
        Serial.printf("[SENSOR] DS18B20 read failed (CRC error or probe disconnected). errors=%lu\n",
                      static_cast<unsigned long>(temperatureErrors));
        return;
    }

    if (!isValid(reading) || reading < -55.0f || reading > 125.0f) {
        temperatureErrors++;
        oilTemperatureC = NAN;
        Serial.printf("[SENSOR] DS18B20 out-of-range value rejected. errors=%lu\n",
                      static_cast<unsigned long>(temperatureErrors));
        return;
    }

    oilTemperatureC = reading;
}

SensorReadings sensorsRead() {
    SensorReadings r;
    r.oil_temperature_c = oilTemperatureC;
    r.voltage_v = r.current_a = r.power_w = NAN;
    r.frequency_hz = r.power_factor = r.load_percent = NAN;

    const float voltage = pzem.voltage();
    if (isValid(voltage)) {
        r.voltage_v = voltage;
        r.current_a = pzem.current();
        r.power_w = pzem.power();
        r.frequency_hz = pzem.frequency();
        r.power_factor = pzem.pf();
    } else {
        pzemErrors++;
        Serial.printf("[SENSOR] PZEM-004T read failed (check UART wiring / AC supply). errors=%lu\n",
                      static_cast<unsigned long>(pzemErrors));
    }

    if (isValid(r.power_w) && RATED_POWER_W > 0.0f) {
        r.load_percent = fmaxf(0.0f, (r.power_w / RATED_POWER_W) * 100.0f);
    }

    r.sf6_pressure_bar = SF6_PRESSURE_SIMULATED_BAR;
    return r;
}

uint32_t sensorTemperatureErrorCount() { return temperatureErrors; }
uint32_t sensorPzemErrorCount() { return pzemErrors; }
