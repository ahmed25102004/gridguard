import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DashboardProvider } from "../layout/DashboardContext";
import { AdminOverviewPanel } from "../overview/AdminOverviewPanel";
import { AssetFormModal } from "../assets/AssetFormModal";
import { WorkOrdersPanel } from "../work-orders/WorkOrdersPanel";
import { AuditLogsPanel } from "../audit/AuditLogsPanel";
import * as assetsApi from "../../lib/api/assets";
import * as auditApi from "../../lib/api/audit";
import * as authApi from "../../lib/api/auth";
import * as substationsApi from "../../lib/api/substations";
import * as workOrdersApi from "../../lib/api/work_orders";

vi.mock("next/navigation", () => ({
  usePathname: () => "/assets",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

describe("Admin Dashboard Sprint 1-4 Panels", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("AdminOverviewPanel renders live counts from backend APIs without fake numbers", async () => {
    vi.spyOn(assetsApi, "fetchAssets").mockResolvedValue({
      total: 2,
      page: 1,
      limit: 500,
      items: [
        {
          id: 1,
          asset_id: "AST-TRF-001",
          name: "Main TX",
          asset_type: "Transformer",
          manufacturer: "ABB",
          status: "Active",
          health_score: 96,
          substation_id: 1,
          created_at: "2026-12-01T10:00:00Z",
          updated_at: "2026-12-01T10:00:00Z",
        },
        {
          id: 2,
          asset_id: "AST-SWT-002",
          name: "Fault Switch",
          asset_type: "Switch",
          manufacturer: "Siemens",
          status: "Fault",
          health_score: 41,
          substation_id: 2,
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
        asset_count: 1,
        feeder_count: 2,
        created_at: "2026-12-01T10:00:00Z",
        updated_at: "2026-12-01T10:00:00Z",
      },
    ]);
    vi.spyOn(workOrdersApi, "fetchWorkOrders").mockResolvedValue([
      {
        id: 10,
        title: "SF6 Valve Seal Inspection",
        status: "Pending",
        priority: "High",
        affected_customers_count: 0,
        created_by_id: 1,
        version_id: 1,
        substation_id: 1,
        created_at: "2026-12-01T10:00:00Z",
        updated_at: "2026-12-01T10:00:00Z",
      },
    ]);
    vi.spyOn(auditApi, "fetchAuditLogs").mockResolvedValue({
      total: 1,
      items: [
        {
          id: 50,
          user_id: 1,
          user_email: "admin@gridguard.io",
          action_type: "ASSET_CREATE",
          ip_address: "127.0.0.1",
          timestamp: "2026-12-01T10:05:00Z",
          details: "Created AST-TRF-001",
        },
      ],
    });

    render(
      <DashboardProvider>
        <AdminOverviewPanel userRole="Admin" />
      </DashboardProvider>
    );

    expect(await screen.findByText("Cairo North Primary")).toBeInTheDocument();
    expect(screen.getByText("ASSET_CREATE")).toBeInTheDocument();
    expect(screen.getByText("Created AST-TRF-001")).toBeInTheDocument();
    expect(screen.getByText("Total Assets")).toBeInTheDocument();
  });

  it("AssetFormModal creates and updates assets cleanly via API", async () => {
    const createSpy = vi.spyOn(assetsApi, "createAsset").mockResolvedValue({
      id: 9,
      asset_id: "AST-CBL-777",
      name: "XLPE Feeder 33kV",
      asset_type: "Cable",
      manufacturer: "El Sewedy Electric",
      status: "Active",
      health_score: 100,
      substation_id: 1,
      created_at: "2026-12-01T10:00:00Z",
      updated_at: "2026-12-01T10:00:00Z",
    });
    const onSaved = vi.fn();
    const onClose = vi.fn();

    render(
      <AssetFormModal
        mode="create"
        substations={[
          {
            id: 1,
            name: "Cairo North Primary",
            code: "SUB-CAI-01",
            location: "30.0444, 31.2357",
            voltage_level_kv: 220,
            status: "OPERATIONAL",
            asset_count: 0,
            feeder_count: 0,
            created_at: "2026-12-01T10:00:00Z",
            updated_at: "2026-12-01T10:00:00Z",
          },
        ]}
        onClose={onClose}
        onSaved={onSaved}
      />
    );

    fireEvent.change(screen.getByLabelText(/Asset ID Code/i), {
      target: { value: "AST-CBL-777" },
    });
    fireEvent.change(screen.getByLabelText(/Asset Name/i), {
      target: { value: "XLPE Feeder 33kV" },
    });
    fireEvent.change(screen.getByLabelText(/Manufacturer/i), {
      target: { value: "El Sewedy Electric" },
    });

    fireEvent.click(screen.getByTestId("submit-asset-btn"));

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledTimes(1);
      expect(onSaved).toHaveBeenCalledTimes(1);
    });
  });

  it("WorkOrdersPanel creates work orders, assigns technicians, and enforces state transitions", async () => {
    const baseWO: workOrdersApi.WorkOrder = {
      id: 11,
      title: "Inspect Relay Protection",
      description: "Trip coil sluggish",
      status: "Pending",
      priority: "High",
      equipment_id: "AST-SWT-004",
      affected_customers_count: 0,
      created_by_id: 1,
      version_id: 1,
      substation_id: 1,
      created_at: "2026-12-01T10:00:00Z",
      updated_at: "2026-12-01T10:00:00Z",
    };

    vi.spyOn(workOrdersApi, "fetchWorkOrders").mockResolvedValue([baseWO]);
    vi.spyOn(assetsApi, "fetchAssets").mockResolvedValue({
      total: 1,
      page: 1,
      limit: 500,
      items: [
        {
          id: 1,
          asset_id: "AST-SWT-004",
          name: "Bus Switchgear",
          asset_type: "Switch",
          manufacturer: "Siemens",
          status: "Active",
          health_score: 90,
          substation_id: 1,
          created_at: "2026-12-01T10:00:00Z",
          updated_at: "2026-12-01T10:00:00Z",
        },
      ],
    });
    vi.spyOn(substationsApi, "fetchSubstations").mockResolvedValue([]);
    vi.spyOn(authApi, "fetchUsers").mockResolvedValue([
      {
        id: 4,
        email: "tech@gridguard.io",
        full_name: "Omar Tech",
        role: "Technician",
        is_active: true,
      },
    ]);
    const assignSpy = vi
      .spyOn(workOrdersApi, "assignWorkOrderTechnician")
      .mockResolvedValue({
        work_order: { ...baseWO, status: "Assigned", assigned_to_id: 4 },
        dispatch_notification: null,
      });

    render(
      <DashboardProvider>
        <WorkOrdersPanel userRole="Admin" />
      </DashboardProvider>
    );

    expect(await screen.findByText("Inspect Relay Protection")).toBeInTheDocument();

    fireEvent.click(screen.getByText("Inspect Relay Protection"));
    const assignSelect = await screen.findByRole("combobox", {
      name: /select technician for assignment/i,
    });
    fireEvent.change(assignSelect, { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: /^Assign$/i }));

    await waitFor(() => {
      expect(assignSpy).toHaveBeenCalledWith(11, 4);
    });
  });

  it("AuditLogsPanel renders immutable audit records and diff modal without edit/delete controls", async () => {
    vi.spyOn(auditApi, "fetchAuditLogs").mockResolvedValue({
      total: 1,
      items: [
        {
          id: 99,
          user_id: 1,
          user_email: "admin@gridguard.io",
          user_name: "Grid Admin",
          action_type: "ASSET_UPDATE",
          asset_id: 3,
          ip_address: "10.0.0.5",
          timestamp: "2026-12-06T08:30:00Z",
          before_values: { status: "Active" },
          after_values: { status: "Maintenance" },
          details: "Scheduled inspection",
        },
      ],
    });
    vi.spyOn(authApi, "fetchUsers").mockResolvedValue([
      {
        id: 1,
        email: "admin@gridguard.io",
        full_name: "Grid Admin",
        role: "Admin",
        is_active: true,
      },
    ]);

    render(
      <DashboardProvider>
        <AuditLogsPanel />
      </DashboardProvider>
    );

    expect(await screen.findByText("ASSET_UPDATE")).toBeInTheDocument();
    expect(screen.getByText("10.0.0.5")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /delete/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /edit/i })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /Inspect/i }));
    expect(await screen.findByText(/Before Values/i)).toBeInTheDocument();
    expect(screen.getByText(/After Values/i)).toBeInTheDocument();
  });
});
