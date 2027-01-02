"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
  Wrench,
} from "lucide-react";
import {
  acknowledgeTelemetryAlert,
  fetchLiveAlerts,
  fetchTelemetryAlerts,
  LiveAlertPayload,
  TelemetryAlert,
} from "../../lib/api/telemetry";
import { getLiveAlertKey, useDashboard } from "../layout/DashboardContext";
import { LiveAlertCard } from "./LiveAlertToastBanner";

export function AlertsPanel({ userRole }: { userRole?: string | null }) {
  const {
    selectedSubstationId,
    requestCreateWorkOrder,
    wsConnected,
    liveAlerts,
    acknowledgeLiveAlertItem,
    openAssistantWithContext,
    refreshLiveAlerts,
  } = useDashboard();
  const [alerts, setAlerts] = useState<TelemetryAlert[]>([]);
  const [allLiveAlerts, setAllLiveAlerts] = useState<LiveAlertPayload[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [includeAck, setIncludeAck] = useState(false);

  const canOperate =
    !userRole || ["Admin", "SuperAdmin", "Engineer"].includes(userRole);

  const loadAlerts = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [items, liveItems] = await Promise.all([
        fetchTelemetryAlerts({
          substation_id: selectedSubstationId,
          include_acknowledged: includeAck,
        }),
        fetchLiveAlerts({
          substation_id: selectedSubstationId,
          include_acknowledged: includeAck,
          limit: 50,
        }).catch(() => [] as LiveAlertPayload[]),
      ]);
      setAlerts(items);
      setAllLiveAlerts(liveItems);
      await refreshLiveAlerts();
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to load SCADA alerts."
      );
    } finally {
      setLoading(false);
    }
  }, [selectedSubstationId, includeAck, refreshLiveAlerts]);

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

  const handleAckLive = async (alt: LiveAlertPayload) => {
    try {
      await acknowledgeLiveAlertItem(alt);
      setAllLiveAlerts((prev) =>
        prev.map((item) =>
          getLiveAlertKey(item) === getLiveAlertKey(alt)
            ? { ...item, acknowledged: true, status: "ACKNOWLEDGED" }
            : item
        )
      );
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to acknowledge live alert."
      );
    }
  };

  const mergedLiveAlerts = React.useMemo(() => {
    const byKey = new Map<string, LiveAlertPayload>();
    for (const item of allLiveAlerts) {
      byKey.set(getLiveAlertKey(item), item);
    }
    for (const wsItem of liveAlerts) {
      byKey.set(getLiveAlertKey(wsItem), wsItem);
    }
    return Array.from(byKey.values()).filter((item) => {
      if (!includeAck && (item.acknowledged || item.status === "ACKNOWLEDGED")) {
        return false;
      }
      if (
        selectedSubstationId !== undefined &&
        item.substation_id !== undefined &&
        item.substation_id !== null &&
        item.substation_id !== selectedSubstationId
      ) {
        return false;
      }
      return true;
    });
  }, [allLiveAlerts, liveAlerts, includeAck, selectedSubstationId]);

  const totalVisibleCount = mergedLiveAlerts.length + alerts.length;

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
          <span
            data-testid="alerts-ws-status-pill"
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold border ${
              wsConnected
                ? "bg-[#DCFCE7] text-[#15803D] border-[#86EFAC]"
                : "bg-[#FEF3C7] text-[#B45309] border-[#FCD34D]"
            }`}
          >
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                wsConnected ? "bg-[#15803D] animate-pulse" : "bg-[#B45309]"
              }`}
            />
            {wsConnected ? "WS Live Connected" : "WS Reconnecting"}
          </span>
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

      {loading && totalVisibleCount === 0 ? (
        <div className="p-10 rounded-2xl border border-[#DCE3EC] bg-white text-center text-xs text-[#526174]">
          Loading telemetry alerts...
        </div>
      ) : totalVisibleCount === 0 ? (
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
          {mergedLiveAlerts.map((alt) => (
            <LiveAlertCard
              key={getLiveAlertKey(alt)}
              alert={alt}
              canOperate={canOperate}
              variant="panel"
              onAcknowledge={(item) => void handleAckLive(item)}
              onCreateWorkOrder={(assetId) => requestCreateWorkOrder(assetId)}
              onAskAssistant={(item) => {
                const unitLabel = item.unit ? ` ${item.unit}` : "";
                openAssistantWithContext({
                  label: `${item.asset_id} (${item.rule_code})`,
                  contextQuery: `${item.asset_id} ${item.metric_name} ${item.title}`,
                  autoAskQuery: `Equipment ${item.asset_id} triggered ${item.severity} alert "${item.title}" (${item.metric_name} = ${item.metric_value}${unitLabel}, threshold ${item.threshold}${unitLabel}). What troubleshooting steps do OEM manuals specify?`,
                });
              }}
            />
          ))}
          {alerts.map((alt) => {
            const isDriftWarning =
              alt.rule_code.startsWith("DATA_DRIFT_") ||
              alt.rule_code === "CONCEPT_DRIFT";
            return (
              <div
                key={alt.id}
                className={`p-5 rounded-2xl border flex flex-col sm:flex-row sm:items-center justify-between gap-4 bg-white ${
                  alt.acknowledged
                    ? "border-[#DCE3EC] opacity-75"
                    : isDriftWarning
                      ? "border-[#C4B5FD] bg-[#F5F3FF]/50"
                      : alt.severity === "CRITICAL"
                        ? "border-[#FCA5A5] bg-[#FEF2F2]/40"
                        : "border-[#FCD34D] bg-[#FFFBEB]/40"
                }`}
              >
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`px-2.5 py-0.5 rounded-full text-[10px] font-bold ${
                        isDriftWarning
                          ? "bg-[#EDE9FE] text-[#6D28D9]"
                          : alt.severity === "CRITICAL"
                            ? "bg-[#FEE2E2] text-[#B91C1C]"
                            : "bg-[#FEF3C7] text-[#B45309]"
                      }`}
                    >
                      {isDriftWarning ? "DRIFT WARNING" : alt.severity}
                    </span>
                    <span className="text-xs font-mono font-bold text-[#123D78]">
                      {alt.asset_code}
                    </span>
                    <span className="text-xs font-bold text-[#14243A]">
                      {alt.title}
                    </span>
                  </div>
                  <p className="text-xs text-[#526174]">{alt.message}</p>
                  {isDriftWarning && (
                    <p className="text-[11px] text-[#6D28D9] font-medium flex items-center gap-1">
                      <TrendingUp className="w-3 h-3 shrink-0" />
                      <span>
                        Statistical data/model drift notice — indicates a telemetry distribution shift, not an immediate physical equipment fault.
                      </span>
                    </p>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  <span className="text-[11px] font-mono text-[#526174] flex items-center gap-1">
                    <Clock className="w-3.5 h-3.5" />
                    {new Date(alt.triggered_at).toLocaleString()}
                  </span>
                  {isDriftWarning && canOperate && (
                    <Link
                      href="/drift-monitoring"
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-[#6D28D9] hover:bg-[#5B21B6] text-white text-xs font-bold"
                    >
                      <TrendingUp className="w-3.5 h-3.5" />
                      <span>Open Drift Dashboard</span>
                    </Link>
                  )}
                  {!alt.acknowledged && canOperate && (
                    <>
                      {!isDriftWarning && (
                        <button
                          type="button"
                          onClick={() => requestCreateWorkOrder(alt.asset_code)}
                          className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-[#1769C2] text-white text-xs font-bold cursor-pointer"
                        >
                          <Wrench className="w-3.5 h-3.5" />
                          <span>Create WO</span>
                        </button>
                      )}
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
            );
          })}
        </div>
      )}
    </div>
  );
}
