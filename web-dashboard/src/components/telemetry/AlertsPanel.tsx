"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  RefreshCw,
  ShieldAlert,
  Wrench,
} from "lucide-react";
import {
  acknowledgeTelemetryAlert,
  fetchTelemetryAlerts,
  TelemetryAlert,
} from "../../lib/api/telemetry";
import { useDashboard } from "../layout/DashboardContext";

export function AlertsPanel({ userRole }: { userRole?: string | null }) {
  const { selectedSubstationId, requestCreateWorkOrder } = useDashboard();
  const [alerts, setAlerts] = useState<TelemetryAlert[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [includeAck, setIncludeAck] = useState(false);

  const canOperate =
    !userRole || ["Admin", "SuperAdmin", "Engineer"].includes(userRole);

  const loadAlerts = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const items = await fetchTelemetryAlerts({
        substation_id: selectedSubstationId,
        include_acknowledged: includeAck,
      });
      setAlerts(items);
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to load SCADA alerts."
      );
    } finally {
      setLoading(false);
    }
  }, [selectedSubstationId, includeAck]);

  useEffect(() => {
    void loadAlerts();
  }, [loadAlerts]);

  const handleAck = async (id: number) => {
    try {
      await acknowledgeTelemetryAlert(id);
      await loadAlerts();
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to acknowledge alert."
      );
    }
  };

  return (
    <div className="space-y-5" data-testid="alerts-panel">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-lg font-extrabold text-[#14243A] flex items-center gap-2">
            <ShieldAlert className="w-5 h-5 text-[#DC2626]" />
            <span>SCADA Hardware Threshold &amp; Fault Alerts</span>
          </h3>
          <p className="text-xs text-[#526174]">
            Automatically triggered when incoming ESP32, JSON, or MQTT sensor packets exceed safe operating limits.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <label className="inline-flex items-center gap-1.5 text-xs font-bold text-[#526174] cursor-pointer">
            <input
              type="checkbox"
              checked={includeAck}
              onChange={(e) => setIncludeAck(e.target.checked)}
              className="accent-[#1769C2]"
            />
            <span>Show Acknowledged</span>
          </label>
          <button
            type="button"
            onClick={() => void loadAlerts()}
            className="p-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-[#526174] cursor-pointer"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="p-4 rounded-2xl border border-[#FCA5A5] bg-[#FEE2E2] text-[#B91C1C] text-xs font-semibold">
          {error}
        </div>
      )}

      {loading && alerts.length === 0 ? (
        <div className="p-10 rounded-2xl border border-[#DCE3EC] bg-white text-center text-xs text-[#526174]">
          Loading telemetry alerts...
        </div>
      ) : alerts.length === 0 ? (
        <div className="p-10 rounded-2xl border border-[#DCE3EC] bg-white text-center space-y-2">
          <CheckCircle2 className="w-8 h-8 text-[#15803D] mx-auto" />
          <p className="text-xs font-bold text-[#14243A]">
            No active threshold alerts
          </p>
          <p className="text-xs text-[#526174]">
            All incoming hardware telemetry readings are within safe operating thresholds.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {alerts.map((alt) => (
            <div
              key={alt.id}
              className={`p-5 rounded-2xl border flex flex-col sm:flex-row sm:items-center justify-between gap-4 bg-white ${
                alt.acknowledged
                  ? "border-[#DCE3EC] opacity-75"
                  : alt.severity === "CRITICAL"
                    ? "border-[#FCA5A5] bg-[#FEF2F2]/40"
                    : "border-[#FCD34D] bg-[#FFFBEB]/40"
              }`}
            >
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`px-2.5 py-0.5 rounded-full text-[10px] font-bold ${
                      alt.severity === "CRITICAL"
                        ? "bg-[#FEE2E2] text-[#B91C1C]"
                        : "bg-[#FEF3C7] text-[#B45309]"
                    }`}
                  >
                    {alt.severity}
                  </span>
                  <span className="text-xs font-mono font-bold text-[#123D78]">
                    {alt.asset_code}
                  </span>
                  <span className="text-xs font-bold text-[#14243A]">
                    {alt.title}
                  </span>
                </div>
                <p className="text-xs text-[#526174]">{alt.message}</p>
              </div>

              <div className="flex flex-wrap items-center gap-2 shrink-0">
                <span className="text-[11px] font-mono text-[#526174] flex items-center gap-1">
                  <Clock className="w-3.5 h-3.5" />
                  {new Date(alt.triggered_at).toLocaleString()}
                </span>
                {!alt.acknowledged && canOperate && (
                  <>
                    <button
                      type="button"
                      onClick={() => requestCreateWorkOrder(alt.asset_code)}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-[#1769C2] text-white text-xs font-bold cursor-pointer"
                    >
                      <Wrench className="w-3.5 h-3.5" />
                      <span>Create WO</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleAck(alt.id)}
                      className="px-3 py-1.5 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#14243A] cursor-pointer"
                    >
                      Acknowledge
                    </button>
                  </>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
