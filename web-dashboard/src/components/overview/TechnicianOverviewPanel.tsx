"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ClipboardList,
  Clock,
  Layers,
  RefreshCw,
  Sparkles,
  Wrench,
} from "lucide-react";
import {
  fetchWorkOrders,
  WorkOrder,
  WorkOrderPriority,
  WorkOrderStatus,
} from "../../lib/api/work_orders";
import { useDashboard } from "../layout/DashboardContext";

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

export function TechnicianOverviewPanel() {
  const { setActiveTab, toggleAssistant } = useDashboard();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [workOrders, setWorkOrders] = useState<WorkOrder[]>([]);

  const loadTasks = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const items = await fetchWorkOrders();
      setWorkOrders(items);
    } catch (err: unknown) {
      setError(
        err instanceof Error
          ? err.message
          : "Failed to load your assigned work orders."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadTasks();
  }, [loadTasks]);

  const counts = useMemo(() => {
    return {
      total: workOrders.length,
      pendingOrAssigned: workOrders.filter(
        (w) => w.status === "Assigned" || w.status === "Pending"
      ).length,
      inProgress: workOrders.filter((w) => w.status === "In Progress").length,
      completed: workOrders.filter(
        (w) => w.status === "Completed" || w.status === "Verified"
      ).length,
      highPriority: workOrders.filter(
        (w) =>
          (w.priority === "High" || w.priority === "Emergency") &&
          w.status !== "Completed" &&
          w.status !== "Verified"
      ).length,
    };
  }, [workOrders]);

  const recentOrders = useMemo(() => workOrders.slice(0, 6), [workOrders]);

  return (
    <div className="space-y-6" data-testid="technician-overview-panel">
      {/* Header + Quick Access */}
      <div className="p-5 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <h3 className="text-lg font-extrabold text-[#14243A]">
            Technician Field Dispatch Dashboard
          </h3>
          <p className="text-xs text-[#526174] mt-0.5">
            Track your assigned substation maintenance work orders, log inspection notes, and consult OEM manuals.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setActiveTab("work-orders")}
            data-testid="tech-quick-work-orders"
            className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white text-xs font-bold shadow-sm transition cursor-pointer"
          >
            <Wrench className="w-3.5 h-3.5" />
            <span>Open My Work Orders</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("inventory")}
            className="inline-flex items-center gap-1.5 px-3.5 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] hover:border-[#1769C2] text-xs font-bold text-[#14243A] transition cursor-pointer"
          >
            <Layers className="w-3.5 h-3.5 text-[#1769C2]" />
            <span>Asset Details</span>
          </button>
          <button
            type="button"
            onClick={toggleAssistant}
            data-testid="tech-quick-assistant"
            className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-[#123D78] hover:bg-[#14243A] text-white text-xs font-bold transition cursor-pointer"
          >
            <Sparkles className="w-3.5 h-3.5 text-[#93C5FD]" />
            <span>AI Maintenance Assistant</span>
          </button>
          <button
            type="button"
            onClick={() => void loadTasks()}
            disabled={loading}
            aria-label="Refresh assigned tasks"
            className="p-2.5 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-[#526174] hover:text-[#14243A] transition cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="p-4 rounded-2xl border border-[#FECACA] bg-[#FEF2F2] text-xs font-semibold text-[#B91C1C] flex items-center gap-2"
        >
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* 5 Live KPI Summary Cards */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3.5">
        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-4 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] shadow-sm text-left transition cursor-pointer space-y-1.5"
        >
          <div className="flex items-center justify-between text-xs font-bold text-[#526174]">
            <span>My Assigned WOs</span>
            <ClipboardList className="w-4 h-4 text-[#123D78]" />
          </div>
          <div className="text-2xl font-extrabold text-[#14243A]">
            {loading ? "—" : counts.total}
          </div>
          <div className="text-[11px] text-[#526174]">Total assigned to you</div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-4 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#D97706] shadow-sm text-left transition cursor-pointer space-y-1.5"
        >
          <div className="flex items-center justify-between text-xs font-bold text-[#526174]">
            <span>Pending / Ready</span>
            <Clock className="w-4 h-4 text-[#D97706]" />
          </div>
          <div className="text-2xl font-extrabold text-[#B45309]">
            {loading ? "—" : counts.pendingOrAssigned}
          </div>
          <div className="text-[11px] text-[#526174]">Ready to start or resume</div>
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
            {loading ? "—" : counts.inProgress}
          </div>
          <div className="text-[11px] text-[#526174]">Currently executing</div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-4 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#15803D] shadow-sm text-left transition cursor-pointer space-y-1.5"
        >
          <div className="flex items-center justify-between text-xs font-bold text-[#526174]">
            <span>Completed</span>
            <CheckCircle2 className="w-4 h-4 text-[#15803D]" />
          </div>
          <div className="text-2xl font-extrabold text-[#15803D]">
            {loading ? "—" : counts.completed}
          </div>
          <div className="text-[11px] text-[#526174]">Completed or verified</div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-4 rounded-2xl border border-[#FCA5A5] bg-[#FEF2F2]/60 hover:border-[#B91C1C] shadow-sm text-left transition cursor-pointer space-y-1.5 col-span-2 sm:col-span-1"
        >
          <div className="flex items-center justify-between text-xs font-bold text-[#B91C1C]">
            <span>High Priority Open</span>
            <AlertTriangle className="w-4 h-4 text-[#B91C1C]" />
          </div>
          <div className="text-2xl font-extrabold text-[#B91C1C]">
            {loading ? "—" : counts.highPriority}
          </div>
          <div className="text-[11px] text-[#526174]">High &amp; Emergency queue</div>
        </button>
      </div>

      {/* Recent Assigned Work Orders Table */}
      <div className="p-5 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-4">
        <div className="flex items-center justify-between border-b border-[#E5EBF3] pb-3">
          <h4 className="text-sm font-extrabold text-[#14243A] flex items-center gap-2">
            <Wrench className="w-4 h-4 text-[#123D78]" />
            <span>Recent Assigned Work Orders</span>
          </h4>
          <button
            type="button"
            onClick={() => setActiveTab("work-orders")}
            className="text-xs font-bold text-[#1769C2] hover:text-[#123D78] inline-flex items-center gap-1 cursor-pointer"
          >
            <span>Go to My Work Orders</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </div>

        {loading && workOrders.length === 0 ? (
          <div className="p-8 text-center text-xs text-[#526174]">
            Loading your assigned tasks...
          </div>
        ) : recentOrders.length === 0 ? (
          <div className="p-8 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] text-center text-xs text-[#526174]">
            No work orders are currently assigned to your account.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-[#DCE3EC] text-[#526174] text-[10px] uppercase tracking-wider">
                  <th className="py-2.5 pr-3">WO #</th>
                  <th className="py-2.5 px-2">Task &amp; Asset</th>
                  <th className="py-2.5 px-2">Priority</th>
                  <th className="py-2.5 px-2">Status</th>
                  <th className="py-2.5 pl-2 text-right">Due Date</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E5EBF3]">
                {recentOrders.map((wo) => (
                  <tr
                    key={wo.id}
                    onClick={() => setActiveTab("work-orders")}
                    className="hover:bg-[#F3F6FA] transition cursor-pointer"
                  >
                    <td className="py-3 pr-3 font-mono font-bold text-[#123D78] whitespace-nowrap">
                      #{wo.id}
                    </td>
                    <td className="py-3 px-2 max-w-[260px]">
                      <div className="font-bold text-[#14243A] truncate">
                        {wo.title}
                      </div>
                      <div className="text-[10px] font-mono text-[#526174]">
                        {wo.equipment_id || "General Substation Task"}
                      </div>
                    </td>
                    <td className="py-3 px-2 whitespace-nowrap">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                          PRIORITY_BADGE[wo.priority] ?? "bg-[#F3F6FA]"
                        }`}
                      >
                        {wo.priority}
                      </span>
                    </td>
                    <td className="py-3 px-2 whitespace-nowrap">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                          STATUS_BADGE[wo.status] ?? "bg-[#F3F6FA]"
                        }`}
                      >
                        {wo.status}
                      </span>
                    </td>
                    <td className="py-3 pl-2 text-right font-mono text-[10px] text-[#526174] whitespace-nowrap">
                      {wo.scheduled_date
                        ? new Date(wo.scheduled_date).toLocaleDateString()
                        : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
