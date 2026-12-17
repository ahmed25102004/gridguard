"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Code2,
  Cpu,
  FileJson,
  Gauge,
  Radio,
  RefreshCw,
  ShieldAlert,
  Sliders,
  Thermometer,
  Upload,
  Wrench,
  X,
  Zap,
} from "lucide-react";
import {
  acknowledgeTelemetryAlert,
  fetchLatestTelemetry,
  fetchTelemetryAlerts,
  fetchTelemetryHistory,
  fetchTelemetryStatus,
  ingestTelemetryJson,
  subscribeTelemetryStream,
  TelemetryAlert,
  TelemetryReading,
  TelemetryStatus,
  uploadTelemetryJsonFile,
} from "../../lib/api/telemetry";
import { getLiveAlertKey, useDashboard } from "../layout/DashboardContext";

const SAMPLE_HARDWARE_JSON = `{
  "asset_id": "AST-TRF-001",
  "asset_type": "Transformer",
  "voltage_rms": 223.8,
  "current_a": 6.45,
  "power_w": 1412.5,
  "temperature_c": 54.2,
  "load_percent": 64.2,
  "frequency_hz": 50.01,
  "power_factor": 0.98
}`;

function buildSparklinePath(values: number[]): string {
  if (values.length === 0) return "";
  if (values.length === 1) return "M0 16 L100 16";
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  return values
    .map((v, idx) => {
      const x = (idx / (values.length - 1)) * 100;
      const y = 26 - ((v - min) / span) * 20;
      return `${idx === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`;
    })
    .join(" ");
}

export function TelemetryPanel({ userRole }: { userRole?: string | null }) {
  const {
    selectedSubstationId,
    requestCreateWorkOrder,
    wsConnected,
    activeLiveAlerts,
    acknowledgeLiveAlertItem,
  } = useDashboard();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [statusInfo, setStatusInfo] = useState<TelemetryStatus | null>(null);
  const [latestPerAsset, setLatestPerAsset] = useState<TelemetryReading[]>([]);
  const [selectedAssetCode, setSelectedAssetCode] = useState<string>("");
  const [history, setHistory] = useState<TelemetryReading[]>([]);
  const [alerts, setAlerts] = useState<TelemetryAlert[]>([]);
  const [sseConnected, setSseConnected] = useState(false);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);

  const [jsonModalOpen, setJsonModalOpen] = useState(false);
  const [jsonText, setJsonText] = useState(SAMPLE_HARDWARE_JSON);
  const [showGuide, setShowGuide] = useState(false);

  const canOperate =
    !userRole || ["Admin", "SuperAdmin", "Engineer"].includes(userRole);

  const loadSnapshot = useCallback(async () => {
    setError(null);
    try {
      const [st, latestList, histList, alertList] = await Promise.all([
        fetchTelemetryStatus(selectedSubstationId),
        fetchLatestTelemetry({ substation_id: selectedSubstationId, limit: 30 }),
        fetchTelemetryHistory({
          asset_code: selectedAssetCode || undefined,
          substation_id: selectedSubstationId,
          limit: 40,
        }),
        fetchTelemetryAlerts({ substation_id: selectedSubstationId, limit: 25 }),
      ]);
      setStatusInfo(st);
      setLatestPerAsset(latestList);
      setHistory(histList);
      setAlerts(alertList);
      if (!selectedAssetCode && latestList.length > 0) {
        setSelectedAssetCode(latestList[0].asset_code);
      }
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to load SCADA telemetry."
      );
    } finally {
      setLoading(false);
    }
  }, [selectedSubstationId, selectedAssetCode]);

  useEffect(() => {
    setLoading(true);
    void loadSnapshot();
  }, [loadSnapshot]);

  // Live SSE updates + gentle 5s backup sync
  useEffect(() => {
    const unsubscribe = subscribeTelemetryStream(
      (evt) => {
        const incoming = evt.reading;
        if (!incoming) return;
        if (
          selectedSubstationId &&
          incoming.substation_id &&
          incoming.substation_id !== selectedSubstationId
        ) {
          return;
        }
        setLatestPerAsset((prev) => {
          const rest = prev.filter(
            (r) => r.asset_code.toUpperCase() !== incoming.asset_code.toUpperCase()
          );
          return [incoming, ...rest];
        });
        setSelectedAssetCode((curr) => curr || incoming.asset_code);
        setHistory((prev) => {
          if (
            selectedAssetCode &&
            incoming.asset_code.toUpperCase() !== selectedAssetCode.toUpperCase()
          ) {
            return prev;
          }
          return [incoming, ...prev.filter((x) => x.id !== incoming.id)].slice(0, 40);
        });
        if (evt.alerts && evt.alerts.length > 0) {
          setAlerts((prev) => {
            const incomingIds = new Set(evt.alerts!.map((a) => a.id));
            return [...evt.alerts!, ...prev.filter((a) => !incomingIds.has(a.id))];
          });
        }
        setStatusInfo((prev) =>
          prev
            ? {
                ...prev,
                total_readings: prev.total_readings + 1,
                last_reading_at: incoming.recorded_at,
                active_alerts: prev.active_alerts + (evt.alerts?.length ?? 0),
              }
            : prev
        );
      },
      setSseConnected
    );

    const timer = setInterval(() => {
      void loadSnapshot();
    }, 5000);

    return () => {
      unsubscribe();
      clearInterval(timer);
    };
  }, [selectedSubstationId, selectedAssetCode, loadSnapshot]);

  const activeReading = useMemo(() => {
    if (selectedAssetCode) {
      const match = latestPerAsset.find(
        (r) => r.asset_code.toUpperCase() === selectedAssetCode.toUpperCase()
      );
      if (match) return match;
    }
    return latestPerAsset[0] ?? history[0] ?? null;
  }, [latestPerAsset, history, selectedAssetCode]);

  const tempSeries = useMemo(
    () =>
      [...history]
        .reverse()
        .map((r) => r.temperature_c)
        .filter((v): v is number => typeof v === "number"),
    [history]
  );

  const voltageSeries = useMemo(
    () =>
      [...history]
        .reverse()
        .map((r) => r.voltage_rms)
        .filter((v): v is number => typeof v === "number"),
    [history]
  );

  const loadSeries = useMemo(
    () =>
      [...history]
        .reverse()
        .map((r) => r.load_percent)
        .filter((v): v is number => typeof v === "number"),
    [history]
  );

  const handleFileUpload = async (file: File | null) => {
    if (!file) return;
    setUploading(true);
    setError(null);
    setFeedback(null);
    try {
      const res = await uploadTelemetryJsonFile(file);
      setFeedback(
        `Ingested ${res.ingested_count} JSON reading(s) from ${file.name}` +
          (res.alerts_triggered > 0
            ? ` · ${res.alerts_triggered} alert(s) triggered`
            : "")
      );
      if (res.readings[0]?.asset_code) {
        setSelectedAssetCode(res.readings[0].asset_code);
      }
      await loadSnapshot();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to import JSON file.");
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleManualJsonSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setUploading(true);
    setError(null);
    setFeedback(null);
    try {
      const parsed = JSON.parse(jsonText);
      const res = await ingestTelemetryJson(parsed);
      setFeedback(
        `Ingested ${res.ingested_count} JSON reading(s)` +
          (res.alerts_triggered > 0
            ? ` · ${res.alerts_triggered} alert(s) triggered`
            : "")
      );
      if (res.readings[0]?.asset_code) {
        setSelectedAssetCode(res.readings[0].asset_code);
      }
      setJsonModalOpen(false);
      await loadSnapshot();
    } catch (err: unknown) {
      setError(
        err instanceof SyntaxError
          ? "Invalid JSON syntax. Please check braces and quotes."
          : err instanceof Error
            ? err.message
            : "Failed to ingest telemetry JSON."
      );
    } finally {
      setUploading(false);
    }
  };

  const handleAcknowledge = async (alertId: number) => {
    try {
      await acknowledgeTelemetryAlert(alertId);
      setAlerts((prev) => prev.filter((a) => a.id !== alertId));
      await loadSnapshot();
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to acknowledge alert."
      );
    }
  };

  const isTempCritical =
    activeReading?.temperature_c != null && activeReading.temperature_c >= 85;
  const isTempWarn =
    activeReading?.temperature_c != null &&
    activeReading.temperature_c >= 75 &&
    activeReading.temperature_c < 85;

  return (
    <div className="space-y-6" data-testid="telemetry-panel">
      {/* Header & Live Stream Controls */}
      <div className="p-5 sm:p-6 rounded-3xl border border-[#DCE3EC] bg-white shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h3 className="text-lg font-extrabold text-[#14243A] flex items-center gap-2.5">
              <div className="w-9 h-9 rounded-xl bg-[#E8F5E9] text-[#2E7D32] flex items-center justify-center">
                <Activity className="w-5 h-5" />
              </div>
              <span>ESP32 &amp; PZEM-004T Live Hardware Telemetry</span>
            </h3>
            <p className="text-xs text-[#526174] mt-1">
              Receives live readings from ESP32 HTTP JSON, EMQX MQTT broker, or uploaded `.json` files.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`inline-flex items-center gap-1.5 text-[11px] font-mono font-bold px-3 py-1.5 rounded-full border ${
                wsConnected || sseConnected
                  ? "bg-[#DCFCE7] text-[#15803D] border-[#86EFAC]"
                  : "bg-[#E8F1FB] text-[#123D78] border-[#93C5FD]"
              }`}
            >
              <Radio className={`w-3.5 h-3.5 ${wsConnected || sseConnected ? "animate-pulse" : ""}`} />
              {wsConnected && sseConnected
                ? "WS + SSE Live"
                : wsConnected
                  ? "WS Live Connected"
                  : sseConnected
                    ? "Live SSE Connected"
                    : "Sync Polling Active"}
            </span>

            {statusInfo && (
              <span className="inline-flex items-center gap-1.5 text-[11px] font-mono font-bold px-3 py-1.5 rounded-full border border-[#DCE3EC] bg-[#F8FAFC] text-[#526174]">
                <Cpu className="w-3.5 h-3.5 text-[#1769C2]" />
                {statusInfo.total_readings} Packets · MQTT{" "}
                {statusInfo.mqtt_connected ? "Online" : "HTTP/JSON Ready"}
              </span>
            )}
          </div>
        </div>

        {/* Controls Strip */}
        <div className="flex flex-wrap items-center justify-between gap-3 pt-3 border-t border-[#E5EBF3]">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <label htmlFor="telemetry-asset-select" className="font-bold text-[#526174]">
              Active Device:
            </label>
            <select
              id="telemetry-asset-select"
              value={selectedAssetCode}
              onChange={(e) => setSelectedAssetCode(e.target.value)}
              className="px-3 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] font-mono font-bold text-[#14243A]"
            >
              {latestPerAsset.length === 0 ? (
                <option value="">Awaiting hardware signal...</option>
              ) : (
                latestPerAsset.map((r) => (
                  <option key={r.asset_code} value={r.asset_code}>
                    {r.asset_code} ({r.source})
                  </option>
                ))
              )}
            </select>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <input
              ref={fileInputRef}
              type="file"
              accept=".json,.ndjson,.jsonl"
              className="hidden"
              data-testid="telemetry-json-file-input"
              onChange={(e) => void handleFileUpload(e.target.files?.[0] ?? null)}
            />
            {canOperate && (
              <>
                <button
                  type="button"
                  disabled={uploading}
                  onClick={() => fileInputRef.current?.click()}
                  data-testid="upload-telemetry-json-btn"
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white text-xs font-bold shadow-sm transition cursor-pointer disabled:opacity-50"
                >
                  <Upload className="w-3.5 h-3.5" />
                  <span>{uploading ? "Uploading..." : "Upload JSON File"}</span>
                </button>
                <button
                  type="button"
                  onClick={() => setJsonModalOpen(true)}
                  data-testid="paste-telemetry-json-btn"
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] hover:border-[#1769C2] text-xs font-bold text-[#14243A] transition cursor-pointer"
                >
                  <FileJson className="w-3.5 h-3.5 text-[#1769C2]" />
                  <span>Paste / Test JSON</span>
                </button>
              </>
            )}
            <button
              type="button"
              onClick={() => setShowGuide((g) => !g)}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#526174] hover:text-[#14243A] transition cursor-pointer"
            >
              <Code2 className="w-3.5 h-3.5" />
              <span>Hardware Endpoint</span>
            </button>
            <button
              type="button"
              onClick={() => void loadSnapshot()}
              aria-label="Refresh telemetry"
              className="p-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-[#526174] hover:text-[#14243A] transition cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            </button>
          </div>
        </div>

        {/* Collapsible Hardware & JSON Bridge Instructions */}
        {showGuide && (
          <div className="p-4 rounded-2xl bg-[#0F172A] text-[#E2E8F0] text-[11px] font-mono space-y-2 border border-[#1E293B]">
            <div className="font-bold text-[#93C5FD]">
              ESP32 / Local JSON File Ingestion Setup:
            </div>
            <div>
              1. Direct HTTP POST: <span className="text-[#86EFAC]">POST http://&lt;PC_LAN_IP&gt;:8000/telemetry/ingest</span> with header{" "}
              <span className="text-[#FDE68A]">X-Device-Key: gridguard-esp32-dev-key-2026</span>
            </div>
            <div>
              2. Watch local `.json` file automatically:{" "}
              <span className="text-[#86EFAC]">python scripts/push_json_telemetry.py readings.json --watch</span>
            </div>
            <div>
              3. Or click <strong className="text-white">Upload JSON File</strong> above for single object, array, or NDJSON captures.
            </div>
          </div>
        )}
      </div>

      {error && (
        <div
          role="alert"
          className="p-4 rounded-2xl border border-[#FCA5A5] bg-[#FEE2E2] text-[#B91C1C] text-xs font-semibold flex items-center gap-2"
        >
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {feedback && (
        <div className="p-4 rounded-2xl border border-[#86EFAC] bg-[#DCFCE7] text-[#15803D] text-xs font-bold flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}

      {/* Empty State Prompt (No Fake Numbers) */}
      {!loading && !activeReading ? (
        <div className="p-10 rounded-3xl border border-dashed border-[#CBD5E1] bg-white text-center space-y-3">
          <Radio className="w-9 h-9 text-[#1769C2] mx-auto opacity-80" />
          <h4 className="text-sm font-extrabold text-[#14243A]">
            No Hardware Telemetry Received Yet
          </h4>
          <p className="text-xs text-[#526174] max-w-md mx-auto">
            Connect your ESP32 (PZEM-004T + DS18B20) to{" "}
            <code className="font-mono text-[#1769C2]">POST /telemetry/ingest</code>, or upload your JSON readings file to populate live gauges and charts immediately.
          </p>
          {canOperate && (
            <div className="flex justify-center gap-2 pt-1">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="px-4 py-2 rounded-xl bg-[#1769C2] text-white text-xs font-bold cursor-pointer"
              >
                Upload JSON File
              </button>
              <button
                type="button"
                onClick={() => setJsonModalOpen(true)}
                className="px-4 py-2 rounded-xl border border-[#DCE3EC] text-[#14243A] text-xs font-bold cursor-pointer"
              >
                Send Sample JSON
              </button>
            </div>
          )}
        </div>
      ) : (
        <>
          {/* Live 6 Hardware Metric Cards */}
          <div className="grid grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-4">
            <div className="p-4 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-1.5">
              <span className="text-xs text-[#526174] font-bold flex items-center gap-1.5">
                <Gauge className="w-4 h-4 text-[#1769C2]" /> Voltage (RMS)
              </span>
              <span className="text-2xl font-mono font-extrabold text-[#14243A] block">
                {activeReading?.voltage_rms != null
                  ? `${activeReading.voltage_rms.toFixed(1)} V`
                  : "—"}
              </span>
              <span className="text-[11px] font-mono text-[#15803D] font-bold">
                PZEM-004T Ch1
              </span>
            </div>

            <div className="p-4 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-1.5">
              <span className="text-xs text-[#526174] font-bold flex items-center gap-1.5">
                <Sliders className="w-4 h-4 text-[#4338CA]" /> Line Current
              </span>
              <span className="text-2xl font-mono font-extrabold text-[#14243A] block">
                {activeReading?.current_a != null
                  ? `${activeReading.current_a.toFixed(2)} A`
                  : "—"}
              </span>
              <span className="text-[11px] font-mono text-[#526174]">
                AC RMS Current
              </span>
            </div>

            <div className="p-4 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-1.5">
              <span className="text-xs text-[#526174] font-bold flex items-center gap-1.5">
                <Zap className="w-4 h-4 text-[#D97706]" /> Active Power
              </span>
              <span className="text-2xl font-mono font-extrabold text-[#14243A] block">
                {activeReading?.power_w != null
                  ? `${activeReading.power_w.toFixed(1)} W`
                  : "—"}
              </span>
              <span className="text-[11px] font-mono text-[#526174]">
                PF:{" "}
                {activeReading?.power_factor != null
                  ? activeReading.power_factor.toFixed(2)
                  : "—"}
              </span>
            </div>

            <div
              className={`p-4 rounded-2xl border shadow-sm space-y-1.5 ${
                isTempCritical
                  ? "border-[#FCA5A5] bg-[#FEF2F2]"
                  : isTempWarn
                    ? "border-[#FCD34D] bg-[#FFFBEB]"
                    : "border-[#DCE3EC] bg-white"
              }`}
            >
              <span className="text-xs text-[#526174] font-bold flex items-center gap-1.5">
                <Thermometer className="w-4 h-4 text-[#DC2626]" /> Top Oil Temp
              </span>
              <span
                className={`text-2xl font-mono font-extrabold block ${
                  isTempCritical
                    ? "text-[#B91C1C]"
                    : isTempWarn
                      ? "text-[#B45309]"
                      : "text-[#14243A]"
                }`}
              >
                {activeReading?.temperature_c != null
                  ? `${activeReading.temperature_c.toFixed(1)} °C`
                  : "—"}
              </span>
              <span className="text-[11px] font-mono text-[#526174]">
                DS18B20 · Alarm ≥ 85°C
              </span>
            </div>

            <div className="p-4 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-1.5">
              <span className="text-xs text-[#526174] font-bold flex items-center gap-1.5">
                <Zap className="w-4 h-4 text-[#EA580C]" /> Load Ratio
              </span>
              <span className="text-2xl font-mono font-extrabold text-[#EA580C] block">
                {activeReading?.load_percent != null
                  ? `${activeReading.load_percent.toFixed(1)} %`
                  : "—"}
              </span>
              <span className="text-[11px] font-mono text-[#526174]">
                Overload ≥ 100%
              </span>
            </div>

            <div className="p-4 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-1.5">
              <span className="text-xs text-[#526174] font-bold flex items-center gap-1.5">
                <Activity className="w-4 h-4 text-[#1769C2]" /> Frequency
              </span>
              <span className="text-2xl font-mono font-extrabold text-[#1769C2] block">
                {activeReading?.frequency_hz != null
                  ? `${activeReading.frequency_hz.toFixed(2)} Hz`
                  : "—"}
              </span>
              <span className="text-[11px] font-mono text-[#15803D] font-bold">
                {activeReading
                  ? new Date(activeReading.recorded_at).toLocaleTimeString()
                  : "—"}
              </span>
            </div>
          </div>

          {/* Real-Time Sparkline Charts */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="p-4 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-2">
              <div className="flex items-center justify-between text-xs font-bold text-[#14243A]">
                <span>Temperature Trend (°C)</span>
                <span className="font-mono text-[#DC2626]">
                  {tempSeries.length} pts
                </span>
              </div>
              <svg viewBox="0 0 100 30" className="w-full h-14 overflow-visible">
                <path
                  d={buildSparklinePath(tempSeries)}
                  fill="none"
                  stroke="#DC2626"
                  strokeWidth="2"
                  strokeLinecap="round"
                />
              </svg>
            </div>

            <div className="p-4 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-2">
              <div className="flex items-center justify-between text-xs font-bold text-[#14243A]">
                <span>Voltage Trend (V)</span>
                <span className="font-mono text-[#1769C2]">
                  {voltageSeries.length} pts
                </span>
              </div>
              <svg viewBox="0 0 100 30" className="w-full h-14 overflow-visible">
                <path
                  d={buildSparklinePath(voltageSeries)}
                  fill="none"
                  stroke="#1769C2"
                  strokeWidth="2"
                  strokeLinecap="round"
                />
              </svg>
            </div>

            <div className="p-4 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-2">
              <div className="flex items-center justify-between text-xs font-bold text-[#14243A]">
                <span>Load Percentage (%)</span>
                <span className="font-mono text-[#EA580C]">
                  {loadSeries.length} pts
                </span>
              </div>
              <svg viewBox="0 0 100 30" className="w-full h-14 overflow-visible">
                <path
                  d={buildSparklinePath(loadSeries)}
                  fill="none"
                  stroke="#EA580C"
                  strokeWidth="2"
                  strokeLinecap="round"
                />
              </svg>
            </div>
          </div>

          {/* Active SCADA Alerts Feed */}
          {(activeLiveAlerts.length > 0 || alerts.length > 0) && (
            <div className="p-5 rounded-3xl border border-[#FCA5A5] bg-[#FEF2F2]/60 space-y-3">
              <h4 className="text-sm font-extrabold text-[#B91C1C] flex items-center gap-2">
                <ShieldAlert className="w-4 h-4" />
                <span>
                  Active Hardware Threshold Alerts (
                  {activeLiveAlerts.length + alerts.length})
                </span>
              </h4>
              <div className="space-y-2">
                {activeLiveAlerts.slice(0, 4).map((alt) => (
                  <div
                    key={getLiveAlertKey(alt)}
                    className="p-3.5 rounded-2xl border border-[#EF4444] bg-white flex flex-wrap items-center justify-between gap-3 text-xs"
                  >
                    <div className="space-y-0.5">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-[#FEE2E2] text-[#B91C1C]">
                          {alt.severity} · WS LIVE
                        </span>
                        <span className="font-mono font-bold text-[#14243A]">
                          {alt.asset_id}
                        </span>
                        <span className="font-bold text-[#14243A]">{alt.title}</span>
                      </div>
                      <p className="text-[#526174]">{alt.message}</p>
                    </div>
                    {canOperate && (
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => requestCreateWorkOrder(alt.asset_id)}
                          className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-[#1769C2] text-white font-bold cursor-pointer"
                        >
                          <Wrench className="w-3 h-3" />
                          <span>Create WO</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => void acknowledgeLiveAlertItem(alt)}
                          className="px-3 py-1.5 rounded-xl border border-[#DCE3EC] text-[#14243A] font-bold cursor-pointer"
                        >
                          Acknowledge
                        </button>
                      </div>
                    )}
                  </div>
                ))}
                {alerts.slice(0, 6).map((alt) => (
                  <div
                    key={alt.id}
                    className="p-3.5 rounded-2xl border border-[#FCA5A5] bg-white flex flex-wrap items-center justify-between gap-3 text-xs"
                  >
                    <div className="space-y-0.5">
                      <div className="flex items-center gap-2">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                            alt.severity === "CRITICAL"
                              ? "bg-[#FEE2E2] text-[#B91C1C]"
                              : "bg-[#FEF3C7] text-[#B45309]"
                          }`}
                        >
                          {alt.severity}
                        </span>
                        <span className="font-mono font-bold text-[#14243A]">
                          {alt.asset_code}
                        </span>
                        <span className="font-bold text-[#14243A]">{alt.title}</span>
                      </div>
                      <p className="text-[#526174]">{alt.message}</p>
                    </div>
                    {canOperate && (
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => requestCreateWorkOrder(alt.asset_code)}
                          className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-[#1769C2] text-white font-bold cursor-pointer"
                        >
                          <Wrench className="w-3 h-3" />
                          <span>Create WO</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleAcknowledge(alt.id)}
                          className="px-3 py-1.5 rounded-xl border border-[#DCE3EC] text-[#14243A] font-bold cursor-pointer"
                        >
                          Acknowledge
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Recent Incoming Packets Stream Table */}
          <div className="p-5 rounded-3xl border border-[#DCE3EC] bg-white shadow-sm space-y-3">
            <div className="flex items-center justify-between">
              <h4 className="text-sm font-extrabold text-[#14243A]">
                Recent Incoming JSON Packets
              </h4>
              <span className="text-[11px] font-mono text-[#526174]">
                Showing latest {history.length}
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="bg-[#F8FAFC] border-b border-[#DCE3EC] text-[11px] uppercase text-[#526174]">
                    <th className="py-2.5 px-3">Time</th>
                    <th className="py-2.5 px-3">Device / Asset</th>
                    <th className="py-2.5 px-3">Source</th>
                    <th className="py-2.5 px-3">Voltage</th>
                    <th className="py-2.5 px-3">Current</th>
                    <th className="py-2.5 px-3">Oil Temp</th>
                    <th className="py-2.5 px-3">Load</th>
                    <th className="py-2.5 px-3">Freq</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#E5EBF3] font-mono">
                  {history.slice(0, 12).map((row) => (
                    <tr key={row.id} className="hover:bg-[#F8FAFC]">
                      <td className="py-2.5 px-3 text-[#526174]">
                        {new Date(row.recorded_at).toLocaleTimeString()}
                      </td>
                      <td className="py-2.5 px-3 font-bold text-[#123D78]">
                        {row.asset_code}
                      </td>
                      <td className="py-2.5 px-3">
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-sans font-bold bg-[#E8F1FB] text-[#123D78]">
                          {row.source}
                        </span>
                      </td>
                      <td className="py-2.5 px-3">
                        {row.voltage_rms != null ? `${row.voltage_rms.toFixed(1)} V` : "—"}
                      </td>
                      <td className="py-2.5 px-3">
                        {row.current_a != null ? `${row.current_a.toFixed(2)} A` : "—"}
                      </td>
                      <td
                        className={`py-2.5 px-3 font-bold ${
                          row.temperature_c != null && row.temperature_c >= 85
                            ? "text-[#B91C1C]"
                            : "text-[#14243A]"
                        }`}
                      >
                        {row.temperature_c != null ? `${row.temperature_c.toFixed(1)} °C` : "—"}
                      </td>
                      <td className="py-2.5 px-3">
                        {row.load_percent != null ? `${row.load_percent.toFixed(1)}%` : "—"}
                      </td>
                      <td className="py-2.5 px-3">
                        {row.frequency_hz != null ? `${row.frequency_hz.toFixed(2)} Hz` : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}

      {/* Paste / Test JSON Modal */}
      {jsonModalOpen && (
        <div
          onClick={() => setJsonModalOpen(false)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#14243A]/50 backdrop-blur-sm p-4"
        >
          <form
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => void handleManualJsonSubmit(e)}
            className="w-full max-w-lg rounded-3xl border border-[#DCE3EC] bg-white text-[#14243A] shadow-2xl overflow-hidden"
          >
            <div className="px-6 py-4 bg-[#123D78] text-white flex items-center justify-between">
              <div className="flex items-center gap-2">
                <FileJson className="w-4 h-4 text-[#93C5FD]" />
                <span className="font-extrabold text-sm">
                  Submit Hardware JSON Telemetry
                </span>
              </div>
              <button
                type="button"
                onClick={() => setJsonModalOpen(false)}
                className="p-1 rounded-lg hover:bg-white/15 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-6 space-y-4 text-xs">
              <p className="text-[#526174]">
                Paste a single JSON reading object or an array of readings exported from your ESP32 / PZEM-004T hardware.
              </p>
              <textarea
                rows={10}
                value={jsonText}
                onChange={(e) => setJsonText(e.target.value)}
                className="w-full p-3.5 rounded-2xl border border-[#DCE3EC] bg-[#F8FAFC] font-mono text-[11px] text-[#14243A] focus:bg-white focus:outline-none focus:border-[#1769C2]"
              />
              <div className="flex justify-end gap-2 pt-2 border-t border-[#E5EBF3]">
                <button
                  type="button"
                  onClick={() => setJsonModalOpen(false)}
                  className="px-4 py-2 rounded-xl border border-[#DCE3EC] font-bold text-[#526174] cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={uploading}
                  className="px-5 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white font-bold cursor-pointer disabled:opacity-50"
                >
                  {uploading ? "Sending..." : "Ingest JSON"}
                </button>
              </div>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
