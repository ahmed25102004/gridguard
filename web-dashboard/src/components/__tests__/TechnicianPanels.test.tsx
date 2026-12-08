import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DashboardProvider } from "../layout/DashboardContext";
import { TechnicianOverviewPanel } from "../overview/TechnicianOverviewPanel";
import { WorkOrdersPanel } from "../work-orders/WorkOrdersPanel";
import { AssetTable } from "../assets/AssetTable";
import * as assetsApi from "../../lib/api/assets";
import * as substationsApi from "../../lib/api/substations";
import * as workOrdersApi from "../../lib/api/work_orders";

vi.mock("next/navigation", () => ({
  usePathname: () => "/assets",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

describe("Technician Dashboard Sprint 1-4 UI & Permissions", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("TechnicianOverviewPanel displays assigned tasks, live counts, and quick actions", async () => {
    vi.spyOn(workOrdersApi, "fetchWorkOrders").mockResolvedValue([
      {
        id: 101,
        title: "Inspect SF6 Density Gauge",
        equipment_id: "AST-SWT-010",
        status: "In Progress",
        priority: "Emergency",
        affected_customers_count: 0,
        created_by_id: 2,
        assigned_to_id: 5,
        version_id: 1,
        created_at: "2026-12-06T09:00:00Z",
        updated_at: "2026-12-06T09:05:00Z",
      },
    ]);

    render(
      <DashboardProvider>
        <TechnicianOverviewPanel />
      </DashboardProvider>
    );

    expect(
      await screen.findByText("Technician Field Dispatch Dashboard")
    ).toBeInTheDocument();
    expect(
      await screen.findByText("Inspect SF6 Density Gauge")
    ).toBeInTheDocument();
    expect(screen.getByTestId("tech-quick-work-orders")).toBeInTheDocument();
    expect(screen.getByTestId("tech-quick-assistant")).toBeInTheDocument();
  });

  it("WorkOrdersPanel for Technician shows My Work Orders, asset specs with map link, Pause, notes validation, and Mark Completed confirmation", async () => {
    const activeWO: workOrdersApi.WorkOrder = {
      id: 202,
      title: "Tighten Bushings on Main TX",
      description: "Inspect LV bushings and log torque values.",
      equipment_id: "AST-TRF-001",
      substation_id: 1,
      status: "In Progress",
      priority: "High",
      affected_customers_count: 0,
      created_by_id: 2,
      assigned_to_id: 5,
      version_id: 1,
      created_at: "2026-12-06T08:00:00Z",
      updated_at: "2026-12-06T08:30:00Z",
    };

    vi.spyOn(workOrdersApi, "fetchWorkOrders").mockResolvedValue([activeWO]);
    vi.spyOn(assetsApi, "fetchAssets").mockResolvedValue({
      total: 1,
      page: 1,
      limit: 200,
      items: [
        {
          id: 1,
          asset_id: "AST-TRF-001",
          name: "Step-Down Transformer",
          asset_type: "Transformer",
          manufacturer: "ABB",
          model_number: "RESI-2500",
          voltage_rating_kv: 33,
          capacity_kva: 2500,
          status: "Maintenance",
          health_score: 78,
          substation_id: 1,
          location: {
            id: 1,
            latitude: 30.0444,
            longitude: 31.2357,
          },
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T00:00:00Z",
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
        asset_count: 1,
        feeder_count: 1,
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
      },
    ]);

    const statusSpy = vi
      .spyOn(workOrdersApi, "updateWorkOrderStatus")
      .mockResolvedValue({
        ...activeWO,
        status: "Completed",
        resolution_notes: "LV bushings torqued to 45 Nm.",
      });

    render(
      <DashboardProvider>
        <WorkOrdersPanel userRole="Technician" />
      </DashboardProvider>
    );

    expect(await screen.findByText("My Work Orders")).toBeInTheDocument();
    expect(screen.queryByTestId("open-create-wo-btn")).toBeNull();

    fireEvent.click(screen.getByText("Tighten Bushings on Main TX"));
    expect(await screen.findByText(/Open Location Map/i)).toBeInTheDocument();
    expect(screen.getByText(/Pause/i)).toBeInTheDocument();

    // Clicking Mark Completed with empty notes prompts validation
    fireEvent.click(screen.getByRole("button", { name: /Mark Completed/i }));
    expect(
      await screen.findByText(/Please enter maintenance & inspection notes/i)
    ).toBeInTheDocument();

    // Enter valid execution notes, click Mark Completed, then Confirm
    fireEvent.change(
      screen.getByLabelText(/Work Execution & Inspection Notes/i),
      { target: { value: "LV bushings torqued to 45 Nm." } }
    );
    fireEvent.click(screen.getByRole("button", { name: /Mark Completed/i }));
    fireEvent.click(await screen.findByTestId("confirm-complete-wo-btn"));

    await waitFor(() => {
      expect(statusSpy).toHaveBeenCalledWith(
        202,
        "Completed",
        "LV bushings torqued to 45 Nm."
      );
    });
  });

  it("AssetTable enforces strict read-only view for Technician (hides Edit & Delete)", async () => {
    vi.spyOn(substationsApi, "fetchSubstations").mockResolvedValue([]);
    vi.spyOn(assetsApi, "fetchAssets").mockResolvedValue({
      total: 1,
      page: 1,
      limit: 25,
      items: [
        {
          id: 9,
          asset_id: "AST-CBL-009",
          name: "33kV XLPE Feeder",
          asset_type: "Cable",
          manufacturer: "El Sewedy",
          status: "Active",
          health_score: 95,
          substation_id: 1,
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T00:00:00Z",
        },
      ],
    });

    render(
      <DashboardProvider>
        <AssetTable userRole="Technician" />
      </DashboardProvider>
    );

    expect(await screen.findByText("33kV XLPE Feeder")).toBeInTheDocument();
    expect(screen.queryByLabelText("Edit AST-CBL-009")).toBeNull();
    expect(screen.queryByLabelText("Delete AST-CBL-009")).toBeNull();
  });
});
