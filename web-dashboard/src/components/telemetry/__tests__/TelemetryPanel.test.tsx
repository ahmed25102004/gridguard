import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DashboardProvider } from "../../layout/DashboardContext";
import { TelemetryPanel } from "../TelemetryPanel";
import * as telemetryApi from "../../../lib/api/telemetry";

vi.mock("next/navigation", () => ({
  usePathname: () => "/assets",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

describe("SCADA Live Hardware Telemetry & JSON Upload UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("renders live hardware metrics, alerts, and supports uploading a JSON readings file", async () => {
    vi.spyOn(telemetryApi, "subscribeTelemetryStream").mockImplementation(
      () => () => {}
    );
    vi.spyOn(telemetryApi, "fetchTelemetryStatus").mockResolvedValue({
      mqtt_enabled: false,
      mqtt_connected: false,
      mqtt_broker: "localhost:1883",
      mqtt_topic: "grid/substations/+/feeders/+/assets/+/telemetry",
      total_readings: 2,
      active_alerts: 1,
      critical_alerts: 1,
      last_reading_at: "2026-12-06T12:00:00Z",
    });

    const sampleReading: telemetryApi.TelemetryReading = {
      id: 1,
      asset_code: "AST-TRF-001",
      asset_pk: 1,
      substation_id: 1,
      voltage_rms: 223.8,
      current_a: 6.45,
      power_w: 1412.5,
      temperature_c: 54.2,
      load_percent: 64.2,
      frequency_hz: 50.01,
      power_factor: 0.98,
      source: "esp32_http",
      recorded_at: "2026-12-06T12:00:00Z",
      created_at: "2026-12-06T12:00:00Z",
    };

    vi.spyOn(telemetryApi, "fetchLatestTelemetry").mockResolvedValue([sampleReading]);
    vi.spyOn(telemetryApi, "fetchTelemetryHistory").mockResolvedValue([sampleReading]);
    vi.spyOn(telemetryApi, "fetchTelemetryAlerts").mockResolvedValue([
      {
        id: 10,
        asset_code: "AST-TRF-001",
        rule_code: "HIGH_OIL_TEMP",
        severity: "CRITICAL",
        title: "Critical Transformer / Oil Temperature",
        message: "AST-TRF-001 top-oil temperature reached 86.2°C.",
        acknowledged: false,
        triggered_at: "2026-12-06T12:00:00Z",
        updated_at: "2026-12-06T12:00:00Z",
      },
    ]);

    const uploadSpy = vi
      .spyOn(telemetryApi, "uploadTelemetryJsonFile")
      .mockResolvedValue({
        ingested_count: 1,
        alerts_triggered: 0,
        readings: [sampleReading],
        alerts: [],
      });

    render(
      <DashboardProvider>
        <TelemetryPanel userRole="Engineer" />
      </DashboardProvider>
    );

    expect((await screen.findAllByText("223.8 V")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("6.45 A").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("54.2 °C").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("50.01 Hz").length).toBeGreaterThanOrEqual(1);
    expect(
      screen.getByText("Critical Transformer / Oil Temperature")
    ).toBeInTheDocument();

    const fileInput = screen.getByTestId("telemetry-json-file-input");
    const jsonFile = new File(
      [JSON.stringify({ asset_id: "AST-TRF-001", voltage_rms: 223.8 })],
      "readings.json",
      { type: "application/json" }
    );
    fireEvent.change(fileInput, { target: { files: [jsonFile] } });

    await waitFor(() => {
      expect(uploadSpy).toHaveBeenCalledWith(jsonFile);
    });
    expect(
      await screen.findByText(/Ingested 1 JSON reading\(s\) from readings\.json/i)
    ).toBeInTheDocument();
  });
});
