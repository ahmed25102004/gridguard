import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { DashboardProvider } from "../../layout/DashboardContext";
import TerritoryGisMapPage from "../../../app/map/page";
import { generateTerritoryStressNodes } from "../territoryStressNodes";
import {
  buildAssetPinIcon,
  resolveMapPinTier,
  type MapAssetNode,
} from "../AssetMarker";
import type { GisMapProps } from "../GisMap";

let latestGisMapProps: GisMapProps | null = null;

vi.mock("next/navigation", () => ({
  usePathname: () => "/map",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("next/dynamic", () => ({
  default: () => {
    return function MockClusteredGisMap(props: GisMapProps) {
      latestGisMapProps = props;
      return (
        <div
          data-testid="mock-sprint6-gismap"
          data-node-count={props.nodes.length}
          data-tile-layer={props.tileLayer}
        >
          {props.nodes.slice(0, 5).map((n) => (
            <button
              key={n.asset_id}
              type="button"
              data-testid={`cluster-node-${n.asset_id}`}
              onClick={() => props.onSelectNode?.(n)}
            >
              {n.asset_id}
            </button>
          ))}
        </div>
      );
    };
  },
}));

vi.mock("../../../lib/api/auth", () => ({
  getCurrentUser: vi.fn().mockResolvedValue({
    id: 1,
    email: "eng@gridguard.io",
    full_name: "Grid Engineer",
    role: "Engineer",
    is_active: true,
    permissions: [],
  }),
}));

vi.mock("../../../lib/api/assets", () => ({
  fetchAssets: vi.fn().mockResolvedValue({
    total: 3,
    page: 1,
    limit: 1500,
    items: [
      {
        id: 1,
        asset_id: "AST-TRF-001",
        name: "Cairo 220kV Transformer",
        asset_type: "Transformer",
        manufacturer: "ABB",
        status: "Active",
        health_score: 95,
        substation_id: 1,
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
        location: { latitude: 30.0478, longitude: 31.2385 },
      },
      {
        id: 2,
        asset_id: "AST-TRF-002",
        name: "Giza Transformer Bay",
        asset_type: "Transformer",
        manufacturer: "Siemens",
        status: "Maintenance",
        health_score: 68,
        substation_id: 1,
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
        location: { latitude: 30.0667, longitude: 31.2064 },
      },
      {
        id: 3,
        asset_id: "AST-SWT-010",
        name: "Maadi SF6 Switchgear",
        asset_type: "Switch",
        manufacturer: "Siemens",
        status: "Fault",
        health_score: 39,
        substation_id: 1,
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
        location: { latitude: 29.9888, longitude: 31.252 },
      },
    ],
  }),
}));

vi.mock("../../../lib/api/sync", () => ({
  fetchSyncLogs: vi.fn().mockResolvedValue([
    {
      id: 1,
      device_id: "ANDROID-TAB-01",
      user_id: 3,
      direction: "push",
      sync_timestamp: "2026-12-17T15:00:00Z",
      records_pulled: 0,
      records_pushed: 7,
      conflicts: 1,
      conflict_details: [],
      strategy_used: "HYBRID",
      payload_compressed: true,
      duration_ms: 14.2,
    },
  ]),
}));

vi.mock("../../../lib/api/telemetry", () => ({
  fetchLiveAlerts: vi.fn().mockResolvedValue([]),
  fetchTelemetryAlerts: vi.fn().mockResolvedValue([]),
  fetchLatestTelemetry: vi.fn().mockResolvedValue([]),
  subscribeAlertWebSocket: (_onAlert: unknown, onStatus?: (c: boolean) => void) => {
    onStatus?.(true);
    return () => {};
  },
}));

describe("Sprint 6 Territory GIS Map, Color-Coded Pins & 1,200+ Marker Clustering", () => {
  beforeEach(() => {
    latestGisMapProps = null;
    vi.clearAllMocks();
  });

  it("classifies AssetMarker color tiers strictly (Green=Active, Amber=Warning, Red=Fault/Outage)", () => {
    const base: MapAssetNode = {
      id: 1,
      asset_id: "AST-1",
      name: "Test",
      asset_type: "Transformer",
      manufacturer: "ABB",
      status: "Active",
      health_score: 93,
      substation_id: 1,
      latitude: 30.04,
      longitude: 31.23,
    };
    expect(resolveMapPinTier(base)).toBe("active");
    expect(
      resolveMapPinTier({ ...base, status: "Maintenance", health_score: 68 })
    ).toBe("warning");
    expect(resolveMapPinTier({ ...base, status: "Fault" })).toBe("fault");
    expect(
      resolveMapPinTier({ ...base, maxAlertSeverity: "CRITICAL", alertCount: 1 })
    ).toBe("fault");

    const greenIcon = buildAssetPinIcon("active", "Transformer", false, 0);
    const amberIcon = buildAssetPinIcon("warning", "Switch", false, 1);
    const redIcon = buildAssetPinIcon("fault", "Switch", true, 2);
    expect(String(greenIcon.options.html)).toContain("#2E7D32");
    expect(String(amberIcon.options.html)).toContain("#F57C00");
    expect(String(redIcon.options.html)).toContain("#D32F2F");
  });

  it("renders /map page with Mobile Sync telemetry, color filters, and 1,200+ clustered coordinates mode", async () => {
    const generated = generateTerritoryStressNodes(1200);
    expect(generated.length).toBe(1200);

    render(
      <DashboardProvider>
        <TerritoryGisMapPage />
      </DashboardProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("mock-sprint6-gismap")).toHaveAttribute(
        "data-node-count",
        "3"
      );
    });

    // Verify Mobile Sync telemetry strip displays pushed & conflict stats
    const syncBar = screen.getByTestId("mobile-sync-telemetry-bar");
    expect(syncBar).toHaveTextContent("Pushed:");
    expect(syncBar).toHaveTextContent("7");
    expect(syncBar).toHaveTextContent("Conflicts:");
    expect(syncBar).toHaveTextContent("1");

    // Enable 1,200+ Grid Cluster Stress Mode -> passes 1,203 coordinates smoothly to GisMap
    const t0 = performance.now();
    fireEvent.click(screen.getByTestId("toggle-1000-markers-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("mock-sprint6-gismap")).toHaveAttribute(
        "data-node-count",
        "1203"
      );
    });
    const renderElapsedMs = performance.now() - t0;
    expect(renderElapsedMs).toBeLessThan(1500);
    expect(latestGisMapProps?.nodes.length).toBe(1203);

    // Filter strictly to Fault / Outage (Red) pins
    fireEvent.click(screen.getByTestId("filter-tier-fault"));
    await waitFor(() => {
      const count = Number(
        screen.getByTestId("mock-sprint6-gismap").getAttribute("data-node-count")
      );
      expect(count).toBeGreaterThan(10);
      expect(count).toBeLessThan(200);
    });

    // Clicking a node opens the Territory Side Inspector
    fireEvent.click(screen.getByRole("button", { name: /All Pins/i }));
    fireEvent.click(await screen.findByTestId("cluster-node-AST-TRF-001"));
    expect(
      await screen.findByTestId("territory-node-inspector")
    ).toHaveTextContent("Cairo 220kV Transformer");
  });
});
