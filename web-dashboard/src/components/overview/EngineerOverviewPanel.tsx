"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Clock,
  Layers,
  PlusCircle,
  Radio,
  RefreshCw,
  Sparkles,
  UserCheck,
  Wrench,
} from "lucide-react";
import { Asset, AssetType, fetchAssets } from "../../lib/api/assets";
import { fetchUsers, UserSummary } from "../../lib/api/auth";
import { fetchSubstations, SubstationItem } from "../../lib/api/substations";
import {
  fetchWorkOrders,
  WorkOrder,
  WorkOrderPriority,
  WorkOrderStatus,
} from "../../lib/api/work_orders";
import { useDashboard } from "../layout/DashboardContext";

const ASSET_TYPES: AssetType[] = [
  "Transformer",
  "Switch",
  "Cable",
  "Meter",
  "Pole",
];

const STATUS_BADGE: Record<WorkOrderStatus, string> = {
  Pending: "bg-[#FEF3C7] text-[#B45309] border-[#FCD34D]",
  Assigned: "bg-[#E8F1FB] text-[#123D78] border-[#93C5FD]",
  "In Progress": "bg-[#DBEAFE] text-[#1769C2] border-[#60A5FA]",
  Completed: "bg-[#DCFCE7] text-[#15803D] border-[#86EFAC]",
  Verified: "bg-[#ECFDF5] text-[#065F46] border-[#6EE7B7]",
};

const PRIORITY_BADGE: Record<WorkOrderPriority, string> = {
  Low: "bg-[#F3F6FA] text-[#526174]",
  Medium: "bg-[#E8F1FB] text-[#123D78]",
  High: "bg-[#FEF3C7] text-[#B45309]",
  Emergency: "bg-[#FEE2E2] text-[#B91C1C]",
};

export function EngineerOverviewPanel() {
  const {
    selectedSubstationId,
    setActiveTab,
    toggleAssistant,
    requestCreateWorkOrder,
  } = useDashboard();

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [totalAssets, setTotalAssets] = useState(0);
  const [substations, setSubstations] = useState<SubstationItem[]>([]);
  const [workOrders, setWorkOrders] = useState<WorkOrder[]>([]);
  const [users, setUsers] = useState<UserSummary[]>([]);

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [assetsRes, subsRes, woRes, usersRes] = await Promise.all([
        fetchAssets({
          page: 1,
          limit: 500,
          substation_id: selectedSubstationId,
        }),
        fetchSubstations(),
        fetchWorkOrders({ substation_id: selectedSubstationId }),
        fetchUsers().catch(() => [] as UserSummary[]),
      ]);

      setAssets(assetsRes.items);
      setTotalAssets(assetsRes.total);
      setSubstations(
        selectedSubstationId
          ? subsRes.filter((s) => s.id === selectedSubstationId)
          : subsRes
      );
      setWorkOrders(woRes);
      setUsers(usersRes);
    } catch (err: unknown) {
      setError(
        err instanceof Error
          ? err.message
          : "Failed to load engineer workspace overview."
      );
    } finally {
      setLoading(false);
    }
  }, [selectedSubstationId]);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  const userLookup = useMemo(() => {
    const map = new Map<number, UserSummary>();
    users.forEach((u) => map.set(u.id, u));
    return map;
  }, [users]);

  const woCounts = useMemo(() => {
    return {
      total: workOrders.length,
      pending: workOrders.filter((w) => w.status === "Pending").length,
      assigned: workOrders.filter((w) => w.status === "Assigned").length,
      inProgress: workOrders.filter((w) => w.status === "In Progress").length,
      completed: workOrders.filter((w) => w.status === "Completed").length,
      verified: workOrders.filter((w) => w.status === "Verified").length,
    };
  }, [workOrders]);

  const assetTypeCounts = useMemo(() => {
    const counts: Record<AssetType, number> = {
      Transformer: 0,
      Switch: 0,
      Cable: 0,
      Meter: 0,
      Pole: 0,
    };
    assets.forEach((a) => {
      if (a.asset_type in counts) {
        counts[a.asset_type as AssetType] += 1;
      }
    });
    return counts;
  }, [assets]);

  const assetStatusCounts = useMemo(() => {
    return {
      active: assets.filter((a) => a.status === "Active").length,
      maintenance: assets.filter((a) => a.status === "Maintenance").length,
      fault: assets.filter((a) => a.status === "Fault").length,
    };
  }, [assets]);

  const recentOrders = useMemo(() => workOrders.slice(0, 8), [workOrders]);

  return (
    <div className="space-y-6" data-testid="engineer-overview-panel">
      {/* Header + Quick Actions */}
      <div className="p-5 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <h3 className="text-lg font-extrabold text-[#14243A]">
            Engineer Field &amp; Substation Overview
          </h3>
          <p className="text-xs text-[#526174] mt-0.5">
            Live work order execution, permitted substation equipment health, and quick dispatch actions.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => requestCreateWorkOrder()}
            data-testid="quick-create-wo-btn"
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white text-xs font-bold shadow-sm transition cursor-pointer"
          >
            <PlusCircle className="w-3.5 h-3.5" />
            <span>Create Work Order</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("inventory")}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] hover:border-[#1769C2] text-xs font-bold text-[#14243A] transition cursor-pointer"
          >
            <Layers className="w-3.5 h-3.5 text-[#1769C2]" />
            <span>View Assets</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("substations")}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] hover:border-[#1769C2] text-xs font-bold text-[#14243A] transition cursor-pointer"
          >
            <Radio className="w-3.5 h-3.5 text-[#123D78]" />
            <span>View Substations</span>
          </button>
          <button
            type="button"
            onClick={toggleAssistant}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#123D78] hover:bg-[#14243A] text-white text-xs font-bold transition cursor-pointer"
          >
            <Sparkles className="w-3.5 h-3.5 text-[#93C5FD]" />
            <span>Open AI Assistant</span>
          </button>
          <button
            type="button"
            onClick={loadOverview}
            disabled={loading}
            aria-label="Refresh overview"
            className="p-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-[#526174] hover:text-[#14243A] transition cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="p-4 rounded-2xl border border-[#FECACA] bg-[#FEF2F2] text-xs font-semibold text-[#B91C1C] flex items-center gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Work Orders Summary (5 Real State Machine Counters) */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3.5">
        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-4 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] shadow-sm text-left transition cursor-pointer space-y-1.5"
        >
          <div className="flex items-center justify-between text-xs font-bold text-[#526174]">
            <span>Total Work Orders</span>
            <Wrench className="w-4 h-4 text-[#123D78]" />
          </div>
          <div className="text-2xl font-extrabold text-[#14243A]">
            {loading ? "—" : woCounts.total}
          </div>
          <div className="text-[11px] text-[#526174]">
            {woCounts.verified} Verified &amp; Closed
          </div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-4 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#D97706] shadow-sm text-left transition cursor-pointer space-y-1.5"
        >
          <div className="flex items-center justify-between text-xs font-bold text-[#526174]">
            <span>Pending</span>
            <Clock className="w-4 h-4 text-[#D97706]" />
          </div>
          <div className="text-2xl font-extrabold text-[#B45309]">
            {loading ? "—" : woCounts.pending}
          </div>
          <div className="text-[11px] text-[#526174]">Awaiting technician assignment</div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-4 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#123D78] shadow-sm text-left transition cursor-pointer space-y-1.5"
        >
          <div className="flex items-center justify-between text-xs font-bold text-[#526174]">
            <span>Assigned</span>
            <UserCheck className="w-4 h-4 text-[#123D78]" />
          </div>
          <div className="text-2xl font-extrabold text-[#123D78]">
            {loading ? "—" : woCounts.assigned}
          </div>
          <div className="text-[11px] text-[#526174]">Dispatched to field crew</div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-4 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] shadow-sm text-left transition cursor-pointer space-y-1.5"
        >
          <div className="flex items-center justify-between text-xs font-bold text-[#526174]">
            <span>In Progress</span>
            <Activity className="w-4 h-4 text-[#1769C2]" />
          </div>
          <div className="text-2xl font-extrabold text-[#1769C2]">
            {loading ? "—" : woCounts.inProgress}
          </div>
          <div className="text-[11px] text-[#526174]">Active field execution</div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-4 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#15803D] shadow-sm text-left transition cursor-pointer space-y-1.5 col-span-2 sm:col-span-1"
        >
          <div className="flex items-center justify-between text-xs font-bold text-[#526174]">
            <span>Completed</span>
            <CheckCircle2 className="w-4 h-4 text-[#15803D]" />
          </div>
          <div className="text-2xl font-extrabold text-[#15803D]">
            {loading ? "—" : woCounts.completed}
          </div>
          <div className="text-[11px] text-[#526174]">Ready for engineer sign-off</div>
        </button>
      </div>

      {/* Substation Summary & Equipment Type Breakdown */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-5 p-5 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-4">
          <div className="flex items-center justify-between border-b border-[#E5EBF3] pb-3">
            <h4 className="text-sm font-extrabold text-[#14243A] flex items-center gap-2">
              <Radio className="w-4 h-4 text-[#1769C2]" />
              <span>Substation &amp; Fleet Summary</span>
            </h4>
            <button
              type="button"
              onClick={() => setActiveTab("substations")}
              className="text-xs font-bold text-[#1769C2] hover:text-[#123D78] inline-flex items-center gap-1 cursor-pointer"
            >
              <span>Inspect</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="grid grid-cols-2 gap-3 text-xs">
            <div className="p-3 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]">
              <span className="text-[11px] text-[#526174] font-semibold block">
                Permitted Substations
              </span>
              <span className="text-xl font-extrabold text-[#123D78]">
                {loading ? "—" : substations.length}
              </span>
            </div>
            <div className="p-3 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]">
              <span className="text-[11px] text-[#526174] font-semibold block">
                Assets in Scope
              </span>
              <span className="text-xl font-extrabold text-[#14243A]">
                {loading ? "—" : totalAssets}
              </span>
            </div>
          </div>

          <div className="space-y-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[#526174] block">
              Equipment Status Breakdown
            </span>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <div className="p-2.5 rounded-xl bg-[#DCFCE7]/60 border border-[#86EFAC] text-center">
                <span className="font-extrabold text-[#15803D] block">
                  {assetStatusCounts.active}
                </span>
                <span className="text-[10px] font-semibold text-[#15803D]">Active</span>
              </div>
              <div className="p-2.5 rounded-xl bg-[#FEF3C7]/70 border border-[#FCD34D] text-center">
                <span className="font-extrabold text-[#B45309] block">
                  {assetStatusCounts.maintenance}
                </span>
                <span className="text-[10px] font-semibold text-[#B45309]">Maintenance</span>
              </div>
              <div className="p-2.5 rounded-xl bg-[#FEE2E2]/80 border border-[#FCA5A5] text-center">
                <span className="font-extrabold text-[#B91C1C] block">
                  {assetStatusCounts.fault}
                </span>
                <span className="text-[10px] font-semibold text-[#B91C1C]">Fault</span>
              </div>
            </div>
          </div>

          <div className="space-y-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[#526174] block">
              Asset Categories
            </span>
            <div className="flex flex-wrap gap-2">
              {ASSET_TYPES.map((t) => (
                <span
                  key={t}
                  className="px-2.5 py-1 rounded-lg border border-[#DCE3EC] bg-[#F8FAFC] text-[11px] font-semibold text-[#14243A]"
                >
                  {t}: <strong className="text-[#123D78] font-mono">{assetTypeCounts[t]}</strong>
                </span>
              ))}
            </div>
          </div>
        </div>

        {/* Recent Work Orders Table */}
        <div className="lg:col-span-7 p-5 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-4">
          <div className="flex items-center justify-between border-b border-[#E5EBF3] pb-3">
            <h4 className="text-sm font-extrabold text-[#14243A] flex items-center gap-2">
              <Wrench className="w-4 h-4 text-[#123D78]" />
              <span>Recent Work Orders</span>
            </h4>
            <button
              type="button"
              onClick={() => setActiveTab("work-orders")}
              className="text-xs font-bold text-[#1769C2] hover:text-[#123D78] inline-flex items-center gap-1 cursor-pointer"
            >
              <span>Manage All Work Orders</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>

          {recentOrders.length === 0 ? (
            <div className="p-6 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] text-center text-xs text-[#526174] space-y-2">
              <p>No maintenance work orders found in your active substation scope.</p>
              <button
                type="button"
                onClick={() => requestCreateWorkOrder()}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#1769C2] text-white font-bold cursor-pointer"
              >
                <PlusCircle className="w-3.5 h-3.5" />
                <span>Create First Work Order</span>
              </button>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-[#DCE3EC] text-[#526174] text-[10px] uppercase tracking-wider">
                    <th className="py-2.5 pr-3">WO ID</th>
                    <th className="py-2.5 px-2">Title &amp; Asset</th>
                    <th className="py-2.5 px-2">Priority</th>
                    <th className="py-2.5 px-2">Technician</th>
                    <th className="py-2.5 px-2">Status</th>
                    <th className="py-2.5 pl-2 text-right">Due Date</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#E5EBF3]">
                  {recentOrders.map((wo) => {
                    const tech = wo.assigned_to_id
                      ? userLookup.get(wo.assigned_to_id)
                      : undefined;
                    return (
                      <tr
                        key={wo.id}
                        onClick={() => setActiveTab("work-orders")}
                        className="hover:bg-[#F3F6FA] transition cursor-pointer"
                      >
                        <td className="py-2.5 pr-3 font-mono font-bold text-[#123D78] whitespace-nowrap">
                          #{wo.id}
                        </td>
                        <td className="py-2.5 px-2 max-w-[200px]">
                          <div className="font-bold text-[#14243A] truncate">
                            {wo.title}
                          </div>
                          <div className="text-[10px] font-mono text-[#526174]">
                            {wo.equipment_id || "General Substation"}
                          </div>
                        </td>
                        <td className="py-2.5 px-2 whitespace-nowrap">
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                              PRIORITY_BADGE[wo.priority] ?? "bg-[#F3F6FA]"
                            }`}
                          >
                            {wo.priority}
                          </span>
                        </td>
                        <td className="py-2.5 px-2 text-[#14243A] whitespace-nowrap">
                          {tech
                            ? tech.full_name || tech.email
                            : wo.assigned_to_id
                              ? `User #${wo.assigned_to_id}`
                              : "Unassigned"}
                        </td>
                        <td className="py-2.5 px-2 whitespace-nowrap">
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                              STATUS_BADGE[wo.status] ?? "bg-[#F3F6FA]"
                            }`}
                          >
                            {wo.status}
                          </span>
                        </td>
                        <td className="py-2.5 pl-2 text-right font-mono text-[10px] text-[#526174] whitespace-nowrap">
                          {wo.scheduled_date
                            ? new Date(wo.scheduled_date).toLocaleDateString()
                            : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
