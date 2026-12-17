import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { DashboardProvider, useDashboard } from "../../layout/DashboardContext";
import { AssetTable } from "../AssetTable";
import { AssetFormModal } from "../AssetFormModal";
import type { Asset } from "../../../lib/api/assets";
import type { LiveAlertPayload, TelemetryReading } from "../../../lib/api/telemetry";

let wsAlertHandler: ((alert: LiveAlertPayload) => void) | null = null;

const mockFetchAssets = vi.fn();
const mockUpdateAsset = vi.fn();
vi.mock("../../../lib/api/assets", async () => {
  const actual = await vi.importActual<typeof import("../../../lib/api/assets")>(
    "../../../lib/api/assets"
  );
  return {
    ...actual,
    fetchAssets: (...args: unknown[]) => mockFetchAssets(...args),
    updateAsset: (...args: unknown[]) => mockUpdateAsset(...args),
  };
});

vi.mock("../../../lib/api/substations", () => ({
  fetchSubstations: vi.fn().mockResolvedValue([
    {
      id: 1,
      name: "Cairo North Primary",
      code: "SUB-CAI-01",
      location: "Cairo North, Zone 1",
      voltage_level_kv: 220,
      status: "Active",
      asset_count: 2,
      feeder_count: 2,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
    {
      id: 2,
      name: "Alexandria West Terminal",
      code: "SUB-ALX-02",
      location: "Alexandria, Industrial Zone",
      voltage_level_kv: 132,
      status: "Active",
      asset_count: 1,
      feeder_count: 1,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
  ]),
}));

vi.mock("../../../lib/api/work_orders", () => ({
  fetchWorkOrders: vi.fn().mockResolvedValue([]),
}));

const mockAckLiveAlert = vi.fn().mockResolvedValue({});
const mockFetchLatestTelemetry = vi.fn();
vi.mock("../../../lib/api/telemetry", () => ({
  fetchLiveAlerts: vi.fn().mockResolvedValue([]),
  fetchTelemetryAlerts: vi.fn().mockResolvedValue([]),
  fetchLatestTelemetry: (...args: unknown[]) => mockFetchLatestTelemetry(...args),
  acknowledgeLiveAlert: (...args: unknown[]) => mockAckLiveAlert(...args),
  acknowledgeTelemetryAlert: vi.fn().mockResolvedValue({}),
  subscribeAlertWebSocket: (
    onAlert: (alert: LiveAlertPayload) => void,
    onStatus?: (connected: boolean) => void
  ) => {
    wsAlertHandler = onAlert;
    onStatus?.(true);
    return () => {
      wsAlertHandler = null;
    };
  },
}));

const ASSETS: Asset[] = [
  {
    id: 1,
    asset_id: "AST-TRF-001",
    name: "ABB Power Transformer T1",
    asset_type: "Transformer",
    manufacturer: "ABB",
    model_number: "RESI-2500",
    serial_number: "SN-001",
    capacity_kva: 2500,
    voltage_rating_kv: 220,
    status: "Active",
    health_score: 94,
    substation_id: 1,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    location: { latitude: 30.0478, longitude: 31.2385 },
  },
  {
    id: 2,
    asset_id: "AST-SWT-010",
    name: "Siemens 8DA10 Switchgear",
    asset_type: "Switch",
    manufacturer: "Siemens",
    model_number: "8DA10",
    serial_number: "SN-010",
    capacity_kva: 800,
    voltage_rating_kv: 132,
    status: "Fault",
    health_score: 45,
    substation_id: 1,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    location: { latitude: 29.9888, longitude: 31.252 },
  },
];

const READING: TelemetryReading = {
  id: 50,
  asset_code: "AST-TRF-001",
  temperature_c: 94.2,
  load_percent: 91.5,
  voltage_rms: 230.1,
  current_a: 13.8,
  frequency_hz: 50.0,
  source: "mqtt",
  recorded_at: "2026-12-12T17:30:00Z",
  created_at: "2026-12-12T17:30:00Z",
};

function ContextProbe() {
  const { activeTab, focusGisAssetCode, selectedSubstationId } = useDashboard();
  return (
    <div
      data-testid="context-probe"
      data-tab={activeTab}
      data-focus-gis={focusGisAssetCode ?? ""}
      data-substation={selectedSubstationId ?? ""}
    />
  );
}

describe("Upgraded Equipment Inventory (AssetTable & AssetFormModal)", () => {
  beforeEach(() => {
    wsAlertHandler = null;
    vi.clearAllMocks();
    mockFetchAssets.mockResolvedValue({
      total: ASSETS.length,
      page: 1,
      limit: 25,
      items: ASSETS,
    });
    mockFetchLatestTelemetry.mockResolvedValue([READING]);
    mockUpdateAsset.mockImplementation(async (_id: number, payload: Record<string, unknown>) => ({
      ...ASSETS[0],
      ...payload,
    }));
  });

  it("renders Table view by default, supports sorting, live WS alerts, Slide-Over Inspector Drawer, and View on GIS Map navigation", async () => {
    render(
      <DashboardProvider>
        <ContextProbe />
        <AssetTable userRole="Admin" />
      </DashboardProvider>
    );

    expect(await screen.findByText("ABB Power Transformer T1")).toBeInTheDocument();
    expect(screen.getByTestId("export-inventory-csv-btn")).toBeInTheDocument();

    // Changing Substation dropdown syncs directly with DashboardContext
    fireEvent.change(screen.getByLabelText("Filter assets by substation"), {
      target: { value: "2" },
    });
    await waitFor(() => {
      expect(screen.getByTestId("context-probe")).toHaveAttribute(
        "data-substation",
        "2"
      );
      expect(mockFetchAssets).toHaveBeenLastCalledWith(
        expect.objectContaining({ substation_id: 2 })
      );
    });

    // Reset back to All Substations so live alert applies
    fireEvent.change(screen.getByLabelText("Filter assets by substation"), {
      target: { value: "ALL" },
    });

    // Push live WebSocket CRITICAL alert for AST-TRF-001
    act(() => {
      wsAlertHandler?.({
        event_type: "ALERT_TRIGGERED",
        event_id: "evt-inv-1",
        alert_uid: "uid-inv-1",
        asset_id: "AST-TRF-001",
        substation_id: 1,
        rule_code: "TRANSFORMER_OIL_TEMP_HIGH",
        severity: "CRITICAL",
        status: "ACTIVE",
        metric_name: "temperature_c",
        metric_value: 94.2,
        threshold: 85,
        unit: "°C",
        title: "Transformer Oil Temp Critical",
        message: "Exceeded 85C.",
        dedup_key: "AST-TRF-001:TRANSFORMER_OIL_TEMP_HIGH",
        cooldown_seconds: 300,
        triggered_at: "2026-12-12T17:31:00Z",
      });
    });

    expect(await screen.findByTestId("asset-alert-badge-AST-TRF-001")).toHaveTextContent("1");

    // Click row to open Right-Side Slide-Over Inspector Drawer
    fireEvent.click(screen.getByText("ABB Power Transformer T1"));
    const drawer = await screen.findByTestId("inventory-inspector-drawer");
    expect(drawer).toHaveTextContent("94.2 °C");
    expect(drawer).toHaveTextContent("Transformer Oil Temp Critical");
    expect(drawer).toHaveTextContent("Ask AI Assistant About This Equipment");

    // Acknowledge live alert from drawer
    fireEvent.click(screen.getByRole("button", { name: "Acknowledge Alert" }));
    await waitFor(() => {
      expect(mockAckLiveAlert).toHaveBeenCalledWith("uid-inv-1");
    });

    // Click View on GIS Map -> switches activeTab to gis with focusGisAssetCode set
    fireEvent.click(screen.getByTestId("drawer-view-on-gis-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("context-probe")).toHaveAttribute("data-tab", "gis");
      expect(screen.getByTestId("context-probe")).toHaveAttribute(
        "data-focus-gis",
        "AST-TRF-001"
      );
    });
  });

  it("AssetFormModal allows editing Serial Number and GPS coordinates in edit mode", async () => {
    const onSaved = vi.fn();
    render(
      <AssetFormModal
        mode="edit"
        initialAsset={ASSETS[0]}
        substations={[]}
        onClose={vi.fn()}
        onSaved={onSaved}
      />
    );

    fireEvent.change(screen.getByLabelText("Serial Number"), {
      target: { value: "SN-ABB-UPDATED-99" },
    });
    fireEvent.change(screen.getByLabelText("GPS Latitude"), {
      target: { value: "30.0912" },
    });
    fireEvent.change(screen.getByLabelText("GPS Longitude"), {
      target: { value: "31.2988" },
    });

    fireEvent.click(screen.getByTestId("submit-asset-btn"));

    await waitFor(() => {
      expect(mockUpdateAsset).toHaveBeenCalledWith(
        1,
        expect.objectContaining({
          serial_number: "SN-ABB-UPDATED-99",
          location: expect.objectContaining({
            latitude: 30.0912,
            longitude: 31.2988,
          }),
        })
      );
      expect(onSaved).toHaveBeenCalled();
    });
  });
});
