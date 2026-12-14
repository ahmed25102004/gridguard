import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { DashboardProvider } from "../../layout/DashboardContext";
import { GisMapPanel } from "../GisMapPanel";
import type { GisLeafletMapProps } from "../GisLeafletMap";
import type { Asset, SpatialRadiusAssetItem } from "../../../lib/api/assets";
import type { SubstationItem } from "../../../lib/api/substations";
import type { LiveAlertPayload, TelemetryReading } from "../../../lib/api/telemetry";

// Capture latest props passed to GisLeafletMap so tests can assert map state & trigger map events
let latestMapProps: GisLeafletMapProps | null = null;
let capturedWsCallback: ((alert: LiveAlertPayload) => void) | null = null;
let capturedWsStatusCallback: ((connected: boolean) => void) | null = null;

vi.mock("next/dynamic", () => ({
  default: () => {
    const MockDynamicLeaflet = (props: GisLeafletMapProps) => {
      latestMapProps = props;
      return (
        <div
          data-testid="mock-leaflet-map"
          data-tile-layer={props.tileLayer}
          data-radius-km={props.radiusKm}
          data-center-lat={props.center.lat}
          data-center-lon={props.center.lon}
          data-asset-count={props.assets.length}
        >
          <button
            type="button"
            data-testid="mock-map-click-center"
            onClick={() => props.onCenterChange(30.1234, 31.4567)}
          >
            Simulate Map Click
          </button>
          {props.assets.map((item) => (
            <button
              key={item.asset.id}
              type="button"
              data-testid={`mock-pin-${item.asset.asset_id}`}
              data-alert-count={props.alertsByAssetCode[item.asset.asset_id]?.count ?? 0}
              onClick={() => props.onSelectAsset(item)}
            >
              {item.asset.asset_id}
            </button>
          ))}
        </div>
      );
    };
    return MockDynamicLeaflet;
  },
}));

const mockFetchAssetsInRadius = vi.fn();
vi.mock("../../../lib/api/assets", async () => {
  const actual = await vi.importActual<typeof import("../../../lib/api/assets")>(
    "../../../lib/api/assets"
  );
  return {
    ...actual,
    fetchAssetsInRadius: (...args: unknown[]) => mockFetchAssetsInRadius(...args),
  };
});

const mockFetchLiveAlerts = vi.fn();
const mockFetchTelemetryAlerts = vi.fn();
const mockFetchLatestTelemetry = vi.fn();
const mockAcknowledgeLiveAlert = vi.fn();
const mockAcknowledgeTelemetryAlert = vi.fn();

vi.mock("../../../lib/api/telemetry", () => ({
  fetchLiveAlerts: (...args: unknown[]) => mockFetchLiveAlerts(...args),
  fetchTelemetryAlerts: (...args: unknown[]) => mockFetchTelemetryAlerts(...args),
  fetchLatestTelemetry: (...args: unknown[]) => mockFetchLatestTelemetry(...args),
  acknowledgeLiveAlert: (...args: unknown[]) => mockAcknowledgeLiveAlert(...args),
  acknowledgeTelemetryAlert: (...args: unknown[]) => mockAcknowledgeTelemetryAlert(...args),
  subscribeAlertWebSocket: (
    onAlert: (alert: LiveAlertPayload) => void,
    onStatus?: (connected: boolean) => void
  ) => {
    capturedWsCallback = onAlert;
    capturedWsStatusCallback = onStatus ?? null;
    onStatus?.(true);
    return () => {
      capturedWsCallback = null;
      capturedWsStatusCallback = null;
    };
  },
}));

const SAMPLE_SUBSTATIONS: SubstationItem[] = [
  {
    id: 1,
    name: "Cairo North Primary",
    code: "SUB-CAI-01",
    location: "Cairo North, Zone 1",
    voltage_level_kv: 220,
    status: "Active",
    asset_count: 2,
    feeder_count: 3,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
];

const SAMPLE_ASSETS: Asset[] = [
  {
    id: 1,
    asset_id: "AST-TRF-001",
    name: "ABB Power Transformer T1",
    asset_type: "Transformer",
    manufacturer: "ABB",
    voltage_rating_kv: 220,
    status: "Active",
    health_score: 91,
    substation_id: 1,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    location: { latitude: 30.0478, longitude: 31.2385 },
  },
  {
    id: 2,
    asset_id: "AST-SWT-010",
    name: "Siemens 8DA10 SF6 GIS Switchgear",
    asset_type: "Switch",
    manufacturer: "Siemens",
    voltage_rating_kv: 132,
    status: "Fault",
    health_score: 48,
    substation_id: 1,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    location: { latitude: 29.9888, longitude: 31.252 },
  },
];

const SPATIAL_RESULTS: SpatialRadiusAssetItem[] = [
  { asset: SAMPLE_ASSETS[0], distance_km: 0.46 },
  { asset: SAMPLE_ASSETS[1], distance_km: 6.38 },
];

const SAMPLE_READING: TelemetryReading = {
  id: 99,
  asset_code: "AST-TRF-001",
  asset_pk: 1,
  substation_id: 1,
  temperature_c: 94.6,
  load_percent: 96.2,
  voltage_rms: 229.8,
  current_a: 14.2,
  source: "mqtt",
  recorded_at: "2026-12-12T17:00:00Z",
  created_at: "2026-12-12T17:00:00Z",
};

describe("GisMapPanel Interactive Leaflet Map & Live Alerts", () => {
  beforeEach(() => {
    latestMapProps = null;
    capturedWsCallback = null;
    capturedWsStatusCallback = null;
    vi.clearAllMocks();

    mockFetchAssetsInRadius.mockResolvedValue(SPATIAL_RESULTS);
    mockFetchLiveAlerts.mockResolvedValue([]);
    mockFetchTelemetryAlerts.mockResolvedValue([]);
    mockFetchLatestTelemetry.mockResolvedValue([SAMPLE_READING]);
    mockAcknowledgeLiveAlert.mockResolvedValue({});
  });

  it("renders interactive map with tile switcher, filters, collapsible SQL, and custom map center reset", async () => {
    const onFilteredChange = vi.fn();

    render(
      <DashboardProvider>
        <GisMapPanel
          substations={SAMPLE_SUBSTATIONS}
          realAssets={SAMPLE_ASSETS}
          userRole="Engineer"
          refreshKey={0}
          onFilteredResultsChange={onFilteredChange}
        />
      </DashboardProvider>
    );

    await waitFor(() => {
      expect(mockFetchAssetsInRadius).toHaveBeenCalled();
      expect(screen.getByTestId("mock-pin-AST-TRF-001")).toBeInTheDocument();
    });

    // PostGIS SQL preview is collapsed by default and expands cleanly on click
    expect(screen.queryByTestId("gis-sql-preview")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("gis-sql-toggle-btn"));
    expect(screen.getByTestId("gis-sql-preview")).toHaveTextContent("ST_DWithin");

    // Switch base map layers (Street -> Satellite -> Dark Ops)
    fireEvent.click(screen.getByRole("button", { name: "Satellite" }));
    expect(screen.getByTestId("mock-leaflet-map")).toHaveAttribute(
      "data-tile-layer",
      "satellite"
    );
    fireEvent.click(screen.getByRole("button", { name: "Dark Ops" }));
    expect(screen.getByTestId("mock-leaflet-map")).toHaveAttribute(
      "data-tile-layer",
      "dark"
    );

    // Clicking on map sets custom query center and reveals Reset to Substation
    fireEvent.click(screen.getByTestId("mock-map-click-center"));
    await waitFor(() => {
      expect(screen.getByTestId("gis-reset-center-btn")).toBeInTheDocument();
      expect(mockFetchAssetsInRadius).toHaveBeenLastCalledWith(
        expect.objectContaining({ lat: 30.1234, lon: 31.4567 })
      );
    });

    // Resetting center restores substation centroid
    fireEvent.click(screen.getByTestId("gis-reset-center-btn"));
    await waitFor(() => {
      expect(screen.queryByTestId("gis-reset-center-btn")).not.toBeInTheDocument();
    });

    // Asset type filter forwards asset_type to /assets/spatial/radius & radius preset 100km works
    fireEvent.click(screen.getByRole("button", { name: "Transformer" }));
    fireEvent.click(screen.getByRole("button", { name: "100km" }));
    await waitFor(() => {
      expect(mockFetchAssetsInRadius).toHaveBeenLastCalledWith(
        expect.objectContaining({ asset_type: "Transformer", radius_km: 100 })
      );
    });

    // Status filter isolates Fault assets and updates scoped GeoJSON export callback
    fireEvent.click(screen.getByRole("button", { name: "Fault" }));
    await waitFor(() => {
      expect(screen.getByTestId("mock-leaflet-map")).toHaveAttribute(
        "data-asset-count",
        "1"
      );
    });
    expect(onFilteredChange).toHaveBeenCalled();
  });

  it("receives live WebSocket alerts, shows pulsing alert count on pin, opens Side Inspector with telemetry, and acknowledges alerts", async () => {
    render(
      <DashboardProvider>
        <GisMapPanel
          substations={SAMPLE_SUBSTATIONS}
          realAssets={SAMPLE_ASSETS}
          userRole="Admin"
          refreshKey={0}
        />
      </DashboardProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("mock-pin-AST-TRF-001")).toBeInTheDocument();
    });
    expect(capturedWsCallback).not.toBeNull();

    // Push a real-time CRITICAL WebSocket alert on AST-TRF-001
    act(() => {
      capturedWsCallback?.({
        event_type: "ALERT_TRIGGERED",
        event_id: "evt-901",
        alert_uid: "alert-uid-901",
        asset_id: "AST-TRF-001",
        asset_type: "Transformer",
        substation_id: 1,
        rule_code: "TRANSFORMER_OIL_TEMP_HIGH",
        severity: "CRITICAL",
        status: "ACTIVE",
        metric_name: "temperature_c",
        metric_value: 94.6,
        threshold: 85,
        unit: "°C",
        title: "Transformer Oil Over-Temperature",
        message: "Oil temperature exceeded 85°C limit.",
        dedup_key: "AST-TRF-001:TRANSFORMER_OIL_TEMP_HIGH",
        cooldown_seconds: 300,
        triggered_at: "2026-12-12T17:01:00Z",
      });
    });

    // Map marker receives live alert count & floating toast offers Focus Asset
    await waitFor(() => {
      expect(screen.getByTestId("mock-pin-AST-TRF-001")).toHaveAttribute(
        "data-alert-count",
        "1"
      );
      expect(screen.getByText("Focus Asset on Map")).toBeInTheDocument();
    });

    // Click Focus Asset on Map -> opens Side Inspector Drawer with telemetry, alert, and Ask AI Assistant
    fireEvent.click(screen.getByText("Focus Asset on Map"));
    const inspector = await screen.findByTestId("gis-side-inspector");
    expect(inspector).toHaveTextContent("ABB Power Transformer T1");
    expect(inspector).toHaveTextContent("94.6 °C");
    expect(inspector).toHaveTextContent("96.2 %");
    expect(inspector).toHaveTextContent("Transformer Oil Over-Temperature");
    expect(inspector).toHaveTextContent("Ask AI Assistant");

    // Acknowledge live alert inline from inspector
    fireEvent.click(screen.getByRole("button", { name: "Acknowledge Alert" }));
    await waitFor(() => {
      expect(mockAcknowledgeLiveAlert).toHaveBeenCalledWith("alert-uid-901");
      expect(screen.getByTestId("mock-pin-AST-TRF-001")).toHaveAttribute(
        "data-alert-count",
        "0"
      );
    });
    expect(latestMapProps?.selectedAssetId).toBe(1);
    expect(capturedWsStatusCallback).not.toBeNull();
  });
});
