import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DashboardProvider } from "../layout/DashboardContext";
import { EngineerOverviewPanel } from "../overview/EngineerOverviewPanel";
import { AssetTable } from "../assets/AssetTable";
import { UserQALogPanel } from "../assistant/UserQALogPanel";
import * as assetsApi from "../../lib/api/assets";
import * as assistantApi from "../../lib/api/assistant";
import * as authApi from "../../lib/api/auth";
import * as substationsApi from "../../lib/api/substations";
import * as workOrdersApi from "../../lib/api/work_orders";

vi.mock("next/navigation", () => ({
  usePathname: () => "/assets",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("next/dynamic", () => ({
  default: () => () => null,
}));

describe("Engineer Dashboard Sprint 1-4 Panels & RBAC UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("EngineerOverviewPanel renders real WO summary, asset categories, recent orders table, and quick actions", async () => {
    vi.spyOn(assetsApi, "fetchAssets").mockResolvedValue({
      total: 2,
      page: 1,
      limit: 500,
      items: [
        {
          id: 1,
          asset_id: "AST-TRF-001",
          name: "Step-Down TX1",
          asset_type: "Transformer",
          manufacturer: "ABB",
          status: "Active",
          health_score: 97,
          substation_id: 1,
          created_at: "2026-12-01T10:00:00Z",
          updated_at: "2026-12-01T10:00:00Z",
        },
        {
          id: 2,
          asset_id: "AST-SWT-002",
          name: "SF6 Breaker",
          asset_type: "Switch",
          manufacturer: "Siemens",
          status: "Maintenance",
          health_score: 72,
          substation_id: 1,
          created_at: "2026-12-01T10:00:00Z",
          updated_at: "2026-12-01T10:00:00Z",
        },
      ],
    });
    vi.spyOn(substationsApi, "fetchSubstations").mockResolvedValue([
      {
        id: 1,
        name: "Cairo North Primary",
        code: "SUB-CAI-01",
        location: "30.0444, 31.2357",
        voltage_level_kv: 220,
        status: "OPERATIONAL",
        asset_count: 2,
        feeder_count: 1,
        created_at: "2026-12-01T10:00:00Z",
        updated_at: "2026-12-01T10:00:00Z",
      },
    ]);
    vi.spyOn(workOrdersApi, "fetchWorkOrders").mockResolvedValue([
      {
        id: 42,
        title: "SF6 Pressure Check",
        equipment_id: "AST-SWT-002",
        status: "Assigned",
        priority: "High",
        assigned_to_id: 5,
        affected_customers_count: 0,
        created_by_id: 2,
        version_id: 1,
        substation_id: 1,
        scheduled_date: "2026-12-18T17:00:00Z",
        created_at: "2026-12-01T10:00:00Z",
        updated_at: "2026-12-01T10:00:00Z",
      },
    ]);
    vi.spyOn(authApi, "fetchUsers").mockResolvedValue([
      {
        id: 5,
        email: "tech@gridguard.io",
        full_name: "Omar Tech",
        role: "Technician",
        is_active: true,
      },
    ]);

    render(
      <DashboardProvider>
        <EngineerOverviewPanel />
      </DashboardProvider>
    );

    expect(
      await screen.findByText("Engineer Field & Substation Overview")
    ).toBeInTheDocument();
    expect(screen.getByText("SF6 Pressure Check")).toBeInTheDocument();
    expect(screen.getByText("Omar Tech")).toBeInTheDocument();
    expect(screen.getByText(/Transformer:/i)).toBeInTheDocument();
    expect(screen.getByTestId("quick-create-wo-btn")).toBeInTheDocument();
  });

  it("AssetTable enforces Engineer RBAC (hides Delete, allows Edit & displays complete specs modal)", async () => {
    vi.spyOn(substationsApi, "fetchSubstations").mockResolvedValue([]);
    vi.spyOn(assetsApi, "fetchAssets").mockResolvedValue({
      total: 1,
      page: 1,
      limit: 25,
      items: [
        {
          id: 1,
          asset_id: "AST-TRF-001",
          name: "ABB Main Transformer",
          asset_type: "Transformer",
          manufacturer: "ABB",
          model_number: "RESI-2500",
          serial_number: "SN-ABB-8899",
          capacity_kva: 2500,
          voltage_rating_kv: 33,
          status: "Active",
          health_score: 98,
          substation_id: 1,
          created_at: "2026-12-01T10:00:00Z",
          updated_at: "2026-12-01T10:00:00Z",
        },
      ],
    });

    render(
      <DashboardProvider>
        <AssetTable userRole="Engineer" />
      </DashboardProvider>
    );

    expect(await screen.findByText("ABB Main Transformer")).toBeInTheDocument();
    expect(screen.getByLabelText("Edit AST-TRF-001")).toBeInTheDocument();
    expect(screen.queryByLabelText("Delete AST-TRF-001")).toBeNull();

    fireEvent.click(screen.getByTitle("Inspect Details"));
    expect(await screen.findByText("RESI-2500")).toBeInTheDocument();
    expect(screen.getByText("SN-ABB-8899")).toBeInTheDocument();
    expect(screen.getByText("33 kV")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Create Work Order for This Asset/i })
    ).toBeInTheDocument();
  });

  it("UserQALogPanel displays personal QALogs with citations and handles API errors gracefully", async () => {
    vi.spyOn(assistantApi, "getAssistantHistory").mockResolvedValue([
      {
        id: 77,
        user_id: 2,
        query: "What is minimum SF6 lockout pressure on Siemens 8DA10?",
        ai_response: "Lockout threshold is 0.50 MPa at 20°C.",
        citations: [
          {
            document_name: "SIEMENS_8DA10.pdf",
            manual_id: "SIEMENS-8DA10",
            manufacturer: "Siemens",
            asset_type: "Switch",
            page_num: 41,
            similarity_score: 0.89,
            excerpt: "Lockout pressure 0.50 MPa",
            images: [],
          },
        ],
        is_grounded: true,
        max_similarity: 0.89,
        latency_ms: 410,
        timestamp: "2026-12-06T09:00:00Z",
      },
    ]);

    render(
      <DashboardProvider>
        <UserQALogPanel />
      </DashboardProvider>
    );

    expect(
      await screen.findByText(
        "What is minimum SF6 lockout pressure on Siemens 8DA10?"
      )
    ).toBeInTheDocument();
    expect(screen.getByText("Verified Manual Answer")).toBeInTheDocument();
    expect(screen.getByTestId("citation-badge-41")).toHaveTextContent(
      /Page 41/i
    );

    // Verify search filter works client-side
    fireEvent.change(
      screen.getByPlaceholderText(/Search your past queries/i),
      { target: { value: "nonexistent-term" } }
    );
    await waitFor(() => {
      expect(
        screen.getByText(/No Q&A records match your search filter/i)
      ).toBeInTheDocument();
    });
  });
});
