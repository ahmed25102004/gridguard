import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DashboardProvider } from "../DashboardContext";
import { DashboardShell } from "../DashboardShell";
import { AlertsPanel } from "../../telemetry/AlertsPanel";
import * as authApi from "../../../lib/api/auth";
import * as telemetryApi from "../../../lib/api/telemetry";

vi.mock("next/navigation", () => ({
  usePathname: () => "/assets",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("next/dynamic", () => ({
  default: () => () => null,
}));

describe("Global WebSocket Real-Time Alerts Integration", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("renders Header Bell, pinned CRITICAL Toast with action buttons, syncs AlertsPanel, and persists Acknowledge", async () => {
    localStorage.setItem("access_token", "valid-jwt-ws");

    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue({
      id: 2,
      email: "eng.ws@gridguard.io",
      full_name: "Ahmed Mousa",
      is_active: true,
      role: "Engineer",
      permissions: ["assets:read", "telemetry:write"],
    });

    vi.spyOn(telemetryApi, "fetchLiveAlerts").mockResolvedValue([]);
    vi.spyOn(telemetryApi, "fetchTelemetryAlerts").mockResolvedValue([]);
    const ackSpy = vi
      .spyOn(telemetryApi, "acknowledgeLiveAlert")
      .mockImplementation(async (ref) => ({
        event_type: "ALERT_ACKNOWLEDGED",
        event_id: "evt-ack-1",
        alert_uid: String(ref),
        alert_id: 42,
        asset_id: "AST-TRF-001",
        substation_id: 1,
        rule_code: "TRANSFORMER_OIL_TEMP_HIGH",
        severity: "CRITICAL",
        status: "ACKNOWLEDGED",
        acknowledged: true,
        metric_name: "temperature_c",
        metric_value: 89.4,
        threshold: 85.0,
        unit: "°C",
        title: "Critical Transformer Oil Temperature",
        message: "AST-TRF-001 temperature_c = 89.40 °C breached limit (> 85.0 °C).",
        dedup_key: "AST-TRF-001:TRANSFORMER_OIL_TEMP_HIGH",
        cooldown_seconds: 300,
        triggered_at: "2026-12-09T19:00:00Z",
      }));

    let pushAlert: ((alert: telemetryApi.LiveAlertPayload) => void) | null = null;
    let setWsState: ((connected: boolean) => void) | undefined;

    vi.spyOn(telemetryApi, "subscribeAlertWebSocket").mockImplementation(
      (onAlert, onStatusChange) => {
        pushAlert = onAlert;
        setWsState = onStatusChange;
        onStatusChange?.(true);
        return () => {
          onStatusChange?.(false);
        };
      }
    );

    render(
      <DashboardProvider>
        <DashboardShell>
          <AlertsPanel userRole="Engineer" />
        </DashboardShell>
      </DashboardProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("alerts-ws-status-pill")).toHaveTextContent(
        "WS Live Connected"
      );
    });
    expect(setWsState).toBeDefined();
    expect(pushAlert).not.toBeNull();

    const criticalAlert: telemetryApi.LiveAlertPayload = {
      event_type: "ALERT_TRIGGERED",
      event_id: "uid-trf-894",
      alert_uid: "uid-trf-894",
      asset_id: "AST-TRF-001",
      asset_type: "Transformer",
      substation_id: 1,
      rule_code: "TRANSFORMER_OIL_TEMP_HIGH",
      severity: "CRITICAL",
      status: "ACTIVE",
      acknowledged: false,
      metric_name: "temperature_c",
      metric_value: 89.4,
      threshold: 85.0,
      unit: "°C",
      title: "Critical Transformer Oil Temperature",
      message: "AST-TRF-001 temperature_c = 89.40 °C breached limit (> 85.0 °C).",
      dedup_key: "AST-TRF-001:TRANSFORMER_OIL_TEMP_HIGH",
      cooldown_seconds: 300,
      triggered_at: "2026-12-09T19:00:00Z",
    };

    act(() => {
      pushAlert?.(criticalAlert);
    });

    // Toast stack displays immediately with metric/threshold + 3 action buttons
    const toast = await screen.findByTestId("live-toast-uid-trf-894");
    expect(toast).toHaveTextContent("AST-TRF-001");
    expect(toast).toHaveTextContent("89.4 °C / limit 85 °C");
    expect(toast).toHaveTextContent("Acknowledge");
    expect(toast).toHaveTextContent("Create Work Order");
    expect(toast).toHaveTextContent("Ask AI Assistant");

    // Header Bell count updates immediately
    expect(screen.getByTestId("alerts-bell-count")).toHaveTextContent("1");

    // Header Bell Dropdown lists the live alert
    fireEvent.click(screen.getByTestId("alerts-bell-btn"));
    const dropdown = screen.getByTestId("alerts-bell-dropdown");
    expect(dropdown).toHaveTextContent("WS Live");
    expect(dropdown).toHaveTextContent("Critical Transformer Oil Temperature");

    // AlertsPanel ALSO updates live without refresh
    expect(screen.getByTestId("alerts-panel")).toHaveTextContent("AST-TRF-001");

    // Clicking Acknowledge calls REST endpoint, clears toast, and zeroes header badge
    const ackButtons = screen.getAllByTestId("ack-alert-uid-trf-894");
    await act(async () => {
      fireEvent.click(ackButtons[0]);
    });

    await waitFor(() => {
      expect(ackSpy).toHaveBeenCalledWith("uid-trf-894");
    });
    expect(screen.queryByTestId("live-toast-uid-trf-894")).not.toBeInTheDocument();
    expect(screen.queryByTestId("alerts-bell-count")).not.toBeInTheDocument();
  });
});
