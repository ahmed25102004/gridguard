"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  FileSpreadsheet,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Upload,
} from "lucide-react";
import { useDashboard } from "../../components/layout/DashboardContext";
import {
  executeStationImport,
  fetchImportBatches,
  fetchStationDataQuality,
  ImportBatchSummary,
  ImportEntityType,
  ImportExecutionResult,
  ImportHeaderPreview,
  previewImportHeaders,
  rollbackImportBatch,
  StationDataQualityReport,
} from "../../lib/api/imports";

const ENTITY_OPTIONS: { id: ImportEntityType; label: string; desc: string }[] = [
  {
    id: "assets",
    label: "Asset Registry",
    desc: "Transformers, breakers, switchgear, ratings & serials",
  },
  {
    id: "telemetry",
    label: "Historical SCADA / Historian",
    desc: "Time-series voltage, current, oil temperature, load, SF6",
  },
  {
    id: "fault_logs",
    label: "Fault & Maintenance History",
    desc: "Historical outages, causes & corrective actions for ML Backtest",
  },
];

export default function DataOnboardingPage() {
  const { selectedSubstationId } = useDashboard();
  const [activeTab, setActiveTab] = useState<"wizard" | "quality">("wizard");

  // Import Wizard state
  const [entityType, setEntityType] = useState<ImportEntityType>("assets");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [tzOffset, setTzOffset] = useState<number>(2);
  const [preview, setPreview] = useState<ImportHeaderPreview | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [result, setResult] = useState<ImportExecutionResult | null>(null);
  const [batches, setBatches] = useState<ImportBatchSummary[]>([]);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Data Quality state
  const [quality, setQuality] = useState<StationDataQualityReport | null>(null);
  const [qualityLoading, setQualityLoading] = useState(false);

  const loadBatches = useCallback(async () => {
    try {
      const list = await fetchImportBatches();
      setBatches(list);
    } catch {
      // Ignore if role is not authorized for batches
    }
  }, []);

  const loadQuality = useCallback(async () => {
    setQualityLoading(true);
    try {
      const report = await fetchStationDataQuality(selectedSubstationId);
      setQuality(report);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load data quality report");
    } finally {
      setQualityLoading(false);
    }
  }, [selectedSubstationId]);

  useEffect(() => {
    loadBatches();
    loadQuality();
  }, [loadBatches, loadQuality]);

  async function handleFileSelect(file: File | null) {
    setSelectedFile(file);
    setPreview(null);
    setResult(null);
    setErrorMsg(null);
    if (!file) return;
    setBusy(true);
    try {
      const p = await previewImportHeaders(entityType, file);
      setPreview(p);
      setMapping(p.suggested_mapping);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to inspect file headers");
    } finally {
      setBusy(false);
    }
  }

  async function handleExecute(dryRun: boolean) {
    if (!selectedFile) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await executeStationImport({
        entityType,
        file: selectedFile,
        columnMapping: mapping,
        dryRun,
        substationId: selectedSubstationId,
        timezoneOffsetHours: tzOffset,
      });
      setResult(res);
      if (!dryRun) {
        await Promise.all([loadBatches(), loadQuality()]);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Import failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleRollback(batchId: string) {
    setBusy(true);
    setErrorMsg(null);
    try {
      await rollbackImportBatch(batchId);
      await Promise.all([loadBatches(), loadQuality()]);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Rollback failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-6">
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <span className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-[#1769C2]">
            <Database className="w-3.5 h-3.5" /> Station Data Onboarding & Quality
          </span>
          <h1 className="text-2xl font-extrabold text-[#14243A] mt-1">
            Power Station Import Wizard & Data Quality
          </h1>
          <p className="text-sm text-[#526174]">
            Upload real CSV/Excel station registries, SCADA historian exports, and fault logs with Dry-Run validation and atomic rollback.
          </p>
        </div>

        <div className="inline-flex rounded-xl border border-[#DCE3EC] bg-white p-1 shadow-sm">
          <button
            type="button"
            onClick={() => setActiveTab("wizard")}
            className={`px-4 py-2 rounded-lg text-sm font-bold transition ${
              activeTab === "wizard"
                ? "bg-[#123D78] text-white"
                : "text-[#526174] hover:text-[#14243A]"
            }`}
          >
            Import Wizard
          </button>
          <button
            type="button"
            onClick={() => {
              setActiveTab("quality");
              loadQuality();
            }}
            className={`px-4 py-2 rounded-lg text-sm font-bold transition ${
              activeTab === "quality"
                ? "bg-[#123D78] text-white"
                : "text-[#526174] hover:text-[#14243A]"
            }`}
          >
            Data Quality Dashboard
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {activeTab === "wizard" ? (
        <div className="space-y-6">
          {/* Step 1: Select Dataset Type & File */}
          <div className="rounded-2xl border border-[#DCE3EC] bg-white p-6 shadow-sm space-y-5">
            <h2 className="text-base font-bold text-[#14243A]">
              1. Select Station Dataset & Upload CSV / Excel (.xlsx)
            </h2>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              {ENTITY_OPTIONS.map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => {
                    setEntityType(opt.id);
                    setPreview(null);
                    setResult(null);
                    if (selectedFile) handleFileSelect(selectedFile);
                  }}
                  className={`text-left p-4 rounded-xl border transition ${
                    entityType === opt.id
                      ? "border-[#1769C2] bg-[#E8F1FB]/60 ring-2 ring-[#1769C2]/20"
                      : "border-[#DCE3EC] hover:border-[#1769C2]/50 bg-[#F8FAFC]"
                  }`}
                >
                  <div className="font-bold text-sm text-[#14243A]">{opt.label}</div>
                  <div className="text-xs text-[#526174] mt-1">{opt.desc}</div>
                </button>
              ))}
            </div>

            <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-4">
              <label className="flex-1 flex items-center justify-center gap-3 border-2 border-dashed border-[#B8CBE0] rounded-xl p-5 bg-[#F8FAFC] hover:bg-[#E8F1FB]/40 cursor-pointer transition">
                <FileSpreadsheet className="w-6 h-6 text-[#1769C2]" />
                <div className="text-sm">
                  <span className="font-bold text-[#123D78]">
                    {selectedFile ? selectedFile.name : "Choose CSV or Excel (.xlsx) file"}
                  </span>
                  <p className="text-xs text-[#526174]">Max 25MB · UTF-8 / Excel supported</p>
                </div>
                <input
                  type="file"
                  accept=".csv,.xlsx,.xlsm"
                  className="hidden"
                  onChange={(e) => handleFileSelect(e.target.files?.[0] || null)}
                />
              </label>

              <div className="w-full sm:w-52">
                <label className="block text-xs font-bold text-[#526174] mb-1">
                  Station Timezone (UTC Offset)
                </label>
                <input
                  type="number"
                  step="0.5"
                  value={tzOffset}
                  onChange={(e) => setTzOffset(Number(e.target.value))}
                  className="w-full px-3 py-2 rounded-xl border border-[#DCE3EC] text-sm"
                />
              </div>
            </div>
          </div>

          {/* Step 2: Column Mapping */}
          {preview && (
            <div className="rounded-2xl border border-[#DCE3EC] bg-white p-6 shadow-sm space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-base font-bold text-[#14243A]">
                    2. Column Mapping ({preview.total_rows} rows detected)
                  </h2>
                  <p className="text-xs text-[#526174]">
                    Auto-matched headers from <span className="font-mono">{preview.filename}</span>. Adjust any column before running Dry-Run validation.
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleExecute(true)}
                    className="px-4 py-2 rounded-xl border border-[#1769C2] text-[#1769C2] font-bold text-sm hover:bg-[#E8F1FB] disabled:opacity-50"
                  >
                    Run Dry-Run Validation
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleExecute(false)}
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#123D78] text-white font-bold text-sm hover:bg-[#0E2F5E] disabled:opacity-50"
                  >
                    <Upload className="w-4 h-4" /> Commit Import
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {preview.target_fields.map((field) => (
                  <div
                    key={field}
                    className="p-3 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] space-y-1"
                  >
                    <label className="block text-xs font-bold font-mono text-[#14243A]">
                      {field}
                    </label>
                    <select
                      value={mapping[field] || ""}
                      onChange={(e) =>
                        setMapping((prev) => ({ ...prev, [field]: e.target.value }))
                      }
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[#DCE3EC] bg-white text-xs"
                    >
                      <option value="">-- Unmapped --</option>
                      {preview.headers.map((h) => (
                        <option key={h} value={h}>
                          {h}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Step 3: Validation / Execution Report */}
          {result && (
            <div className="rounded-2xl border border-[#DCE3EC] bg-white p-6 shadow-sm space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="text-base font-bold text-[#14243A] flex items-center gap-2">
                  <ShieldCheck className="w-5 h-5 text-emerald-600" />
                  {result.dry_run ? "Dry-Run Validation Report" : "Committed Import Summary"} —{" "}
                  <span className="font-mono text-sm text-[#1769C2]">{result.batch_id}</span>
                </h2>
                <span
                  className={`px-3 py-1 rounded-full text-xs font-bold ${
                    result.dry_run
                      ? "bg-amber-100 text-amber-800"
                      : "bg-emerald-100 text-emerald-800"
                  }`}
                >
                  {result.status}
                </span>
              </div>

              <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
                <div className="p-3 rounded-xl bg-[#F8FAFC] border border-[#DCE3EC]">
                  <div className="text-xs text-[#526174]">Total Rows</div>
                  <div className="text-xl font-extrabold text-[#14243A]">{result.total_rows}</div>
                </div>
                <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200">
                  <div className="text-xs text-emerald-700">Valid Rows</div>
                  <div className="text-xl font-extrabold text-emerald-800">{result.valid_rows}</div>
                </div>
                <div className="p-3 rounded-xl bg-red-50 border border-red-200">
                  <div className="text-xs text-red-700">Rejected Rows</div>
                  <div className="text-xl font-extrabold text-red-800">{result.rejected_rows}</div>
                </div>
                <div className="p-3 rounded-xl bg-blue-50 border border-blue-200">
                  <div className="text-xs text-blue-700">Inserted</div>
                  <div className="text-xl font-extrabold text-blue-800">{result.inserted_count}</div>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
                  <div className="text-xs text-slate-600">Duplicates Skipped</div>
                  <div className="text-xl font-extrabold text-slate-800">
                    {result.skipped_duplicates}
                  </div>
                </div>
              </div>

              {result.errors.length > 0 && (
                <div className="rounded-xl border border-red-200 bg-red-50/60 p-4 space-y-2">
                  <div className="text-xs font-bold text-red-800">
                    Rejected Row Details ({result.errors.length})
                  </div>
                  <div className="max-h-48 overflow-y-auto space-y-1 text-xs font-mono text-red-700">
                    {result.errors.map((e, i) => (
                      <div key={i}>
                        Row {e.row}: {e.error}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Import Batch History with Atomic Rollback */}
          <div className="rounded-2xl border border-[#DCE3EC] bg-white p-6 shadow-sm space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold text-[#14243A]">
                Import Batch History & Atomic Rollback
              </h2>
              <button
                type="button"
                onClick={loadBatches}
                className="inline-flex items-center gap-1 text-xs font-bold text-[#1769C2]"
              >
                <RefreshCw className="w-3.5 h-3.5" /> Refresh
              </button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs text-left">
                <thead>
                  <tr className="border-b border-[#DCE3EC] text-[#526174]">
                    <th className="py-2 pr-3">Batch ID</th>
                    <th className="py-2 pr-3">Type</th>
                    <th className="py-2 pr-3">File</th>
                    <th className="py-2 pr-3">Inserted / Skipped / Rejected</th>
                    <th className="py-2 pr-3">Status</th>
                    <th className="py-2 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#EEF2F6]">
                  {batches.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-6 text-center text-[#526174]">
                        No committed station imports yet.
                      </td>
                    </tr>
                  ) : (
                    batches.map((b) => (
                      <tr key={b.batch_id}>
                        <td className="py-2.5 pr-3 font-mono font-bold text-[#123D78]">
                          {b.batch_id}
                        </td>
                        <td className="py-2.5 pr-3 uppercase font-semibold">{b.entity_type}</td>
                        <td className="py-2.5 pr-3">{b.filename}</td>
                        <td className="py-2.5 pr-3 font-mono">
                          {b.inserted_count} / {b.skipped_duplicates} / {b.rejected_rows}
                        </td>
                        <td className="py-2.5 pr-3">
                          <span
                            className={`px-2 py-0.5 rounded-full font-bold ${
                              b.status === "COMMITTED"
                                ? "bg-emerald-100 text-emerald-800"
                                : "bg-slate-200 text-slate-700"
                            }`}
                          >
                            {b.status}
                          </span>
                        </td>
                        <td className="py-2.5 text-right">
                          {b.status === "COMMITTED" && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleRollback(b.batch_id)}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-red-200 text-red-700 hover:bg-red-50 font-bold"
                            >
                              <RotateCcw className="w-3 h-3" /> Rollback
                            </button>
                          )}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      ) : (
        /* Data Quality Dashboard */
        <div className="space-y-6">
          <div className="flex justify-end">
            <button
              type="button"
              onClick={loadQuality}
              disabled={qualityLoading}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-[#DCE3EC] bg-white text-xs font-bold text-[#123D78]"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${qualityLoading ? "animate-spin" : ""}`} />
              Refresh Quality Audit
            </button>
          </div>

          {quality && (
            <>
              <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
                <div className="rounded-2xl border border-[#DCE3EC] bg-white p-4 shadow-sm">
                  <div className="text-xs font-semibold text-[#526174]">Overall Quality Score</div>
                  <div className="text-2xl font-extrabold text-[#123D78] mt-1">
                    {quality.overall_quality_score}%
                  </div>
                </div>
                <div className="rounded-2xl border border-[#DCE3EC] bg-white p-4 shadow-sm">
                  <div className="text-xs font-semibold text-[#526174]">Avg Completeness</div>
                  <div className="text-2xl font-extrabold text-emerald-700 mt-1">
                    {quality.avg_completeness_pct}%
                  </div>
                </div>
                <div className="rounded-2xl border border-[#DCE3EC] bg-white p-4 shadow-sm">
                  <div className="text-xs font-semibold text-[#526174]">Out-of-Range Readings</div>
                  <div className="text-2xl font-extrabold text-amber-700 mt-1">
                    {quality.total_out_of_range}
                  </div>
                </div>
                <div className="rounded-2xl border border-[#DCE3EC] bg-white p-4 shadow-sm">
                  <div className="text-xs font-semibold text-[#526174]">Time Gaps (&gt;{quality.gap_threshold_minutes}m)</div>
                  <div className="text-2xl font-extrabold text-red-700 mt-1">
                    {quality.total_time_gaps}
                  </div>
                </div>
                <div className="rounded-2xl border border-[#DCE3EC] bg-white p-4 shadow-sm">
                  <div className="text-xs font-semibold text-[#526174]">Duplicate Timestamps</div>
                  <div className="text-2xl font-extrabold text-slate-700 mt-1">
                    {quality.total_duplicates}
                  </div>
                </div>
              </div>

              <div className="rounded-2xl border border-[#DCE3EC] bg-white p-6 shadow-sm overflow-x-auto">
                <h2 className="text-base font-bold text-[#14243A] mb-3">
                  Per-Asset Data Completeness & Integrity ({quality.total_assets} Assets)
                </h2>
                <table className="w-full text-xs text-left">
                  <thead>
                    <tr className="border-b border-[#DCE3EC] text-[#526174]">
                      <th className="py-2 pr-3">Asset</th>
                      <th className="py-2 pr-3">Type</th>
                      <th className="py-2 pr-3">Readings</th>
                      <th className="py-2 pr-3">Completeness</th>
                      <th className="py-2 pr-3">Out-of-Range</th>
                      <th className="py-2 pr-3">Gaps</th>
                      <th className="py-2 pr-3">Duplicates</th>
                      <th className="py-2">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#EEF2F6]">
                    {quality.assets.map((a) => (
                      <tr key={a.asset_code}>
                        <td className="py-2.5 pr-3">
                          <div className="font-bold text-[#14243A]">{a.asset_code}</div>
                          <div className="text-[11px] text-[#526174]">{a.asset_name}</div>
                        </td>
                        <td className="py-2.5 pr-3">{a.asset_type}</td>
                        <td className="py-2.5 pr-3 font-mono">{a.reading_count}</td>
                        <td className="py-2.5 pr-3 w-40">
                          <div className="flex items-center gap-2">
                            <div className="flex-1 h-2 bg-slate-100 rounded-full overflow-hidden">
                              <div
                                className={`h-full rounded-full ${
                                  a.completeness_pct >= 90
                                    ? "bg-emerald-500"
                                    : a.completeness_pct >= 60
                                    ? "bg-amber-500"
                                    : "bg-red-500"
                                }`}
                                style={{ width: `${a.completeness_pct}%` }}
                              />
                            </div>
                            <span className="font-mono font-bold">{a.completeness_pct}%</span>
                          </div>
                        </td>
                        <td className="py-2.5 pr-3 font-mono">{a.out_of_range_count}</td>
                        <td className="py-2.5 pr-3 font-mono">{a.time_gap_count}</td>
                        <td className="py-2.5 pr-3 font-mono">{a.duplicate_count}</td>
                        <td className="py-2.5">
                          <span
                            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full font-bold ${
                              a.quality_status === "HEALTHY"
                                ? "bg-emerald-100 text-emerald-800"
                                : a.quality_status === "WARNING"
                                ? "bg-amber-100 text-amber-800"
                                : a.quality_status === "CRITICAL"
                                ? "bg-red-100 text-red-800"
                                : "bg-slate-100 text-slate-600"
                            }`}
                          >
                            {a.quality_status === "HEALTHY" && (
                              <CheckCircle2 className="w-3 h-3" />
                            )}
                            {a.quality_status}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
