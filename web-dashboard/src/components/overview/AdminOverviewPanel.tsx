"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertOctagon,
  ArrowRight,
  CheckCircle2,
  ClipboardList,
  History,
  Layers,
  Radio,
  RefreshCw,
  Wrench,
} from "lucide-react";
import { Asset, fetchAssets } from "../../lib/api/assets";
import { AuditLogItem, fetchAuditLogs } from "../../lib/api/audit";
import { fetchSubstations, SubstationItem } from "../../lib/api/substations";
import { fetchWorkOrders, WorkOrder } from "../../lib/api/work_orders";
import { useDashboard } from "../layout/DashboardContext";

export function AdminOverviewPanel({
  userRole,
}: {
  userRole?: string | null;
}) {
  const { selectedSubstationId, setActiveTab } = useDashboard();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [totalAssets, setTotalAssets] = useState(0);
  const [substations, setSubstations] = useState<SubstationItem[]>([]);
  const [workOrders, setWorkOrders] = useState<WorkOrder[]>([]);
  const [recentAudits, setRecentAudits] = useState<AuditLogItem[]>([]);

  const isAdmin = userRole === "Admin" || userRole === "SuperAdmin";

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [assetsRes, subsRes, woRes] = await Promise.all([
        fetchAssets({
          page: 1,
          limit: 500,
          substation_id: selectedSubstationId,
        }),
        fetchSubstations(),
        fetchWorkOrders({ substation_id: selectedSubstationId }),
      ]);

      setAssets(assetsRes.items);
      setTotalAssets(assetsRes.total);
      setSubstations(
        selectedSubstationId
          ? subsRes.filter((s) => s.id === selectedSubstationId)
          : subsRes
      );
      setWorkOrders(woRes);

      if (isAdmin) {
        try {
          const auditsRes = await fetchAuditLogs({
            limit: 6,
            substation_id: selectedSubstationId,
          });
          setRecentAudits(auditsRes.items);
        } catch {
          setRecentAudits([]);
        }
      } else {
        setRecentAudits([]);
      }
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to load platform overview."
      );
    } finally {
      setLoading(false);
    }
  }, [selectedSubstationId, isAdmin]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const activeAssets = assets.filter((a) => a.status === "Active").length;
  const maintenanceAssets = assets.filter((a) => a.status === "Maintenance").length;
  const faultAssets = assets.filter((a) => a.status === "Fault").length;

  const openWOs = workOrders.filter(
    (w) => w.status === "Pending" || w.status === "Assigned"
  ).length;
  const inProgressWOs = workOrders.filter(
    (w) => w.status === "In Progress"
  ).length;
  const completedWOs = workOrders.filter(
    (w) => w.status === "Completed" || w.status === "Verified"
  ).length;

  return (
    <div className="space-y-6" data-testid="admin-overview-panel">
      {/* Header Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-lg font-extrabold text-[#14243A]">
            Operations &amp; Governance Summary
          </h3>
          <p className="text-xs text-[#526174]">
            Live metrics synchronized directly from substations, assets, work orders, and audit records.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadOverview()}
          disabled={loading}
          className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#14243A] transition cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
          <span>Refresh Live Data</span>
        </button>
      </div>

      {error && (
        <div
          role="alert"
          className="p-4 rounded-2xl border border-[#FCA5A5] bg-[#FEE2E2] text-[#B91C1C] text-xs font-semibold flex items-center gap-2"
        >
          <AlertOctagon className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Real KPI Summary Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
        <button
          type="button"
          onClick={() => setActiveTab("inventory")}
          className="p-5 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] shadow-sm text-left transition cursor-pointer space-y-2"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-[#526174]">Total Assets</span>
            <Layers className="w-4 h-4 text-[#1769C2]" />
          </div>
          <div className="text-2xl font-extrabold text-[#14243A]">
            {loading ? "—" : totalAssets}
          </div>
          <div className="text-[11px] text-[#526174]">
            {activeAssets} Active · {maintenanceAssets} Maint ·{" "}
            <span className={faultAssets > 0 ? "text-[#B91C1C] font-bold" : ""}>
              {faultAssets} Fault
            </span>
          </div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("substations")}
          className="p-5 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] shadow-sm text-left transition cursor-pointer space-y-2"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-[#526174]">Substations</span>
            <Radio className="w-4 h-4 text-[#123D78]" />
          </div>
          <div className="text-2xl font-extrabold text-[#14243A]">
            {loading ? "—" : substations.length}
          </div>
          <div className="text-[11px] text-[#526174]">
            Authorized active zones
          </div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-5 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] shadow-sm text-left transition cursor-pointer space-y-2"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-[#526174]">Open Work Orders</span>
            <ClipboardList className="w-4 h-4 text-[#B45309]" />
          </div>
          <div className="text-2xl font-extrabold text-[#B45309]">
            {loading ? "—" : openWOs}
          </div>
          <div className="text-[11px] text-[#526174]">Pending &amp; Assigned</div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-5 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] shadow-sm text-left transition cursor-pointer space-y-2"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-[#526174]">In Progress</span>
            <Wrench className="w-4 h-4 text-[#1769C2]" />
          </div>
          <div className="text-2xl font-extrabold text-[#1769C2]">
            {loading ? "—" : inProgressWOs}
          </div>
          <div className="text-[11px] text-[#526174]">Active field execution</div>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("work-orders")}
          className="p-5 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] shadow-sm text-left transition cursor-pointer space-y-2"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-[#526174]">Completed</span>
            <CheckCircle2 className="w-4 h-4 text-[#15803D]" />
          </div>
          <div className="text-2xl font-extrabold text-[#15803D]">
            {loading ? "—" : completedWOs}
          </div>
          <div className="text-[11px] text-[#526174]">Completed &amp; Verified</div>
        </button>
      </div>

      {/* Substations Snapshot + Recent Real Operations Feed */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-5 p-5 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-4">
          <div className="flex items-center justify-between border-b border-[#E5EBF3] pb-3">
            <h4 className="text-sm font-extrabold text-[#14243A] flex items-center gap-2">
              <Radio className="w-4 h-4 text-[#1769C2]" />
              <span>Substations Breakdown</span>
            </h4>
            <button
              type="button"
              onClick={() => setActiveTab("substations")}
              className="text-xs font-bold text-[#1769C2] hover:text-[#123D78] inline-flex items-center gap-1 cursor-pointer"
            >
              <span>Inspect All</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          </div>

          {substations.length === 0 ? (
            <p className="text-xs text-[#526174] py-4">
              No substations found in current scope.
            </p>
          ) : (
            <div className="space-y-3">
              {substations.map((sub) => (
                <div
                  key={sub.id}
                  className="p-3.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] flex items-center justify-between gap-3"
                >
                  <div className="min-w-0">
                    <div className="text-xs font-extrabold text-[#14243A] truncate">
                      {sub.name}
                    </div>
                    <div className="text-[11px] text-[#526174] font-mono">
                      {sub.code} · {sub.voltage_level_kv} kV · {sub.feeder_count} Feeders
                    </div>
                  </div>
                  <div className="text-right shrink-0">
                    <span className="block text-sm font-extrabold text-[#123D78]">
                      {sub.asset_count}
                    </span>
                    <span className="text-[10px] text-[#526174] font-semibold">
                      Assets
                    </span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="lg:col-span-7 p-5 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-4">
          <div className="flex items-center justify-between border-b border-[#E5EBF3] pb-3">
            <h4 className="text-sm font-extrabold text-[#14243A] flex items-center gap-2">
              <History className="w-4 h-4 text-[#123D78]" />
              <span>Recent System Operations</span>
            </h4>
            {isAdmin && (
              <button
                type="button"
                onClick={() => setActiveTab("audit")}
                className="text-xs font-bold text-[#1769C2] hover:text-[#123D78] inline-flex items-center gap-1 cursor-pointer"
              >
                <span>Open Full Audit Trail</span>
                <ArrowRight className="w-3.5 h-3.5" />
              </button>
            )}
          </div>

          {!isAdmin ? (
            <div className="p-4 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] text-xs text-[#526174]">
              Platform-wide Audit Logs are restricted to Administrator accounts.
            </div>
          ) : recentAudits.length === 0 ? (
            <div className="p-4 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] text-xs text-[#526174] flex items-center gap-2">
              <Activity className="w-4 h-4 text-[#1769C2]" />
              <span>
                No audit operations recorded yet. Create or update an asset, work order, or sign-in event to populate live audit history.
              </span>
            </div>
          ) : (
            <div className="space-y-2.5">
              {recentAudits.map((log) => (
                <div
                  key={log.id}
                  className="p-3 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] flex flex-wrap items-center justify-between gap-2 text-xs"
                >
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex items-center gap-2">
                      <span className="px-2 py-0.5 rounded-md bg-[#E8F1FB] text-[#123D78] font-mono text-[10px] font-bold">
                        {log.action_type}
                      </span>
                      <span className="font-bold text-[#14243A] truncate">
                        {log.user_name || log.user_email || `User #${log.user_id ?? "—"}`}
                      </span>
                    </div>
                    {log.details && (
                      <p className="text-[11px] text-[#526174] truncate">
                        {log.details}
                      </p>
                    )}
                  </div>
                  <div className="text-right text-[10px] font-mono text-[#526174] shrink-0">
                    <div>{new Date(log.timestamp).toLocaleString()}</div>
                    {log.ip_address && <div>IP: {log.ip_address}</div>}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
