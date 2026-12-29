"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Download,
  FileText,
  Info,
  Play,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
} from "lucide-react";
import { AuthUser, getCurrentUser } from "../../lib/api/auth";
import { fetchSubstations, SubstationItem } from "../../lib/api/substations";
import {
  downloadDriftReport,
  DriftConfig,
  DriftFeatureMetric,
  DriftRunDetail,
  DriftRunSummary,
  DriftTrendPoint,
  fetchDriftConfig,
  fetchDriftRuns,
  fetchDriftTrend,
  fetchLatestDriftRun,
  triggerDriftRunNow,
} from "../../lib/api/drift";

const ASSET_TYPES = ["Transformer", "Switch", "Cable", "Meter", "Pole"] as const;
const HEATMAP_FEATURES = [
  { key: "temperature_c", label: "Temperature (°C)" },
  { key: "load_percent", label: "Load (%)" },
] as const;

const FEATURE_LABELS: Record<string, string> = {
  temperature_c: "Temperature (°C)",
  load_percent: "Load (%)",
  sf6_pressure_bar: "SF6 Gas Pressure (bar)",
  asset_type: "Asset Type Mix",
  weather_condition: "Weather Condition",
  failure_probability: "Failure Probability (Model Output)",
};

function statusBadge(status: string): string {
  if (status === "DRIFT") {
    return "bg-red-50 text-red-700 border-red-200";
  }
  if (status === "STABLE") {
    return "bg-emerald-50 text-emerald-700 border-emerald-200";
  }
  return "bg-slate-100 text-slate-600 border-slate-200";
}

function heatmapCellStyle(metric?: DriftFeatureMetric): string {
  if (!metric || metric.status === "INSUFFICIENT_DATA" || metric.ks_statistic == null) {
    return "bg-[#F3F6FA] text-[#64748B] border-[#E2E8F0]";
  }
  if (metric.drift_detected) {
    const d = metric.ks_statistic;
    if (d >= 0.35) return "bg-red-600 text-white border-red-700";
    if (d >= 0.2) return "bg-red-500 text-white border-red-600";
    return "bg-red-100 text-red-900 border-red-300";
  }
  return "bg-emerald-50 text-emerald-800 border-emerald-200";
}

function formatPValue(p?: number | null): string {
  if (p == null) return "—";
  if (p < 0.001) return p.toExponential(1);
  return p.toFixed(4);
}

function DriftTrendSvg({
  points,
  psiThreshold,
}: {
  points: DriftTrendPoint[];
  psiThreshold: number;
}) {
  if (!points.length) {
    return (
      <div className="h-52 flex items-center justify-center rounded-xl border border-dashed border-[#DCE3EC] bg-[#F8FAFC] text-xs text-[#526174]">
        No historical evaluations recorded yet. Run an evaluation to begin tracking longitudinal trends.
      </div>
    );
  }

  const width = 640;
  const height = 210;
  const padL = 44;
  const padR = 20;
  const padT = 18;
  const padB = 34;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const maxVal = Math.max(
    psiThreshold * 1.5,
    0.35,
    ...points.map((p) => Math.max(p.max_ks_statistic ?? 0, p.max_psi ?? 0))
  );

  const xFor = (i: number) =>
    points.length === 1 ? padL + plotW / 2 : padL + (i / (points.length - 1)) * plotW;
  const yFor = (v: number) => padT + plotH - (Math.min(v, maxVal) / maxVal) * plotH;

  const ksLine = points
    .map((p, i) => `${i === 0 ? "M" : "L"}${xFor(i).toFixed(1)},${yFor(p.max_ks_statistic ?? 0).toFixed(1)}`)
    .join(" ");
  const psiLine = points
    .map((p, i) => `${i === 0 ? "M" : "L"}${xFor(i).toFixed(1)},${yFor(p.max_psi ?? 0).toFixed(1)}`)
    .join(" ");
  const thrY = yFor(psiThreshold);

  return (
    <div className="space-y-2">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full h-52 overflow-visible"
        role="img"
        aria-label="Longitudinal KS and PSI drift trend"
      >
        {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
          const val = maxVal * frac;
          const y = yFor(val);
          return (
            <g key={frac}>
              <line
                x1={padL}
                y1={y}
                x2={width - padR}
                y2={y}
                stroke="#E5EBF3"
                strokeWidth="1"
              />
              <text
                x={padL - 8}
                y={y + 3}
                textAnchor="end"
                fontSize="10"
                fill="#64748B"
                fontFamily="monospace"
              >
                {val.toFixed(2)}
              </text>
            </g>
          );
        })}

        {/* PSI Alert Threshold Line */}
        <line
          x1={padL}
          y1={thrY}
          x2={width - padR}
          y2={thrY}
          stroke="#DC2626"
          strokeDasharray="5 4"
          strokeWidth="1.25"
        />
        <text
          x={width - padR}
          y={thrY - 4}
          textAnchor="end"
          fontSize="9.5"
          fill="#DC2626"
          fontFamily="monospace"
        >
          PSI limit ({psiThreshold.toFixed(2)})
        </text>

        {/* KS & PSI Lines */}
        <path d={ksLine} fill="none" stroke="#1769C2" strokeWidth="2.2" />
        <path d={psiLine} fill="none" stroke="#D97706" strokeWidth="2.2" />

        {points.map((p, i) => {
          const x = xFor(i);
          const yKs = yFor(p.max_ks_statistic ?? 0);
          const yPsi = yFor(p.max_psi ?? 0);
          const tsLabel = new Date(p.created_at).toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit",
          });
          return (
            <g key={p.id}>
              <circle cx={x} cy={yKs} r={p.status === "DRIFT" ? 4.5 : 3.2} fill={p.status === "DRIFT" ? "#DC2626" : "#1769C2"}>
                <title>{`${tsLabel} · ${p.status} · Max KS=${(p.max_ks_statistic ?? 0).toFixed(3)} · Warnings=${p.drifted_features_count}`}</title>
              </circle>
              <circle cx={x} cy={yPsi} r={3} fill="#D97706">
                <title>{`${tsLabel} · Max PSI=${(p.max_psi ?? 0).toFixed(3)}`}</title>
              </circle>
              {(i === 0 || i === points.length - 1 || i % Math.max(1, Math.floor(points.length / 5)) === 0) && (
                <text
                  x={x}
                  y={height - 8}
                  textAnchor="middle"
                  fontSize="9.5"
                  fill="#64748B"
                  fontFamily="monospace"
                >
                  {tsLabel}
                </text>
              )}
            </g>
          );
        })}
      </svg>

      <div className="flex flex-wrap items-center gap-4 text-[11px] text-[#526174]">
        <span className="inline-flex items-center gap-1.5">
          <span className="w-3 h-0.5 bg-[#1769C2] inline-block" /> Max KS Statistic (D)
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="w-3 h-0.5 bg-[#D97706] inline-block" /> Max Categorical PSI
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="w-2.5 h-2.5 rounded-full bg-[#DC2626] inline-block" /> DRIFT Run
        </span>
      </div>
    </div>
  );
}

export default function DriftMonitoringPage() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [substations, setSubstations] = useState<SubstationItem[]>([]);
  const [scopeChoice, setScopeChoice] = useState<string>("fleet");

  const [config, setConfig] = useState<DriftConfig | null>(null);
  const [latestRun, setLatestRun] = useState<DriftRunDetail | null>(null);
  const [runs, setRuns] = useState<DriftRunSummary[]>([]);
  const [trend, setTrend] = useState<DriftTrendPoint[]>([]);

  const [loading, setLoading] = useState(true);
  const [runningNow, setRunningNow] = useState(false);
  const [downloadingFmt, setDownloadingFmt] = useState<"png" | "pdf" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const isAdmin = user?.role === "Admin" || user?.role === "SuperAdmin";
  const canAccess = isAdmin || user?.role === "Engineer";
  const lockedSubstationId =
    !isAdmin && user?.substation_id != null ? user.substation_id : null;

  useEffect(() => {
    let active = true;
    Promise.all([
      getCurrentUser().catch(() => null),
      fetchSubstations().catch(() => [] as SubstationItem[]),
    ]).then(([me, subs]) => {
      if (!active) return;
      setUser(me);
      setSubstations(subs);
      if (me && me.role === "Engineer" && me.substation_id != null) {
        setScopeChoice(`sub:${me.substation_id}`);
      }
    });
    return () => {
      active = false;
    };
  }, []);

  const parsedScope = useMemo<{
    scope_type: "fleet" | "substation";
    substation_id?: number;
  }>(() => {
    if (lockedSubstationId !== null) {
      return { scope_type: "substation", substation_id: lockedSubstationId };
    }
    if (scopeChoice.startsWith("sub:")) {
      return { scope_type: "substation", substation_id: Number(scopeChoice.slice(4)) };
    }
    return { scope_type: "fleet" };
  }, [scopeChoice, lockedSubstationId]);

  const loadData = useCallback(async () => {
    if (!canAccess) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [cfg, latest, history, trendPts] = await Promise.all([
        fetchDriftConfig(),
        fetchLatestDriftRun(parsedScope),
        fetchDriftRuns({ ...parsedScope, limit: 20 }),
        fetchDriftTrend({ ...parsedScope, limit: 40 }),
      ]);
      setConfig(cfg);
      setLatestRun(latest);
      setRuns(history);
      setTrend(trendPts);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load drift metrics.");
    } finally {
      setLoading(false);
    }
  }, [canAccess, parsedScope]);

  useEffect(() => {
    if (user) {
      void loadData();
    }
  }, [user, loadData]);

  const handleRunNow = async () => {
    setRunningNow(true);
    setError(null);
    setBanner(null);
    try {
      const run = await triggerDriftRunNow(parsedScope);
      setBanner(
        `Evaluation ${run.report_id} completed in ${run.evaluation_ms.toFixed(1)} ms — status: ${run.status} (${run.n_readings} readings, ${run.drifted_features_count} warning(s)).`
      );
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Drift evaluation failed.");
    } finally {
      setRunningNow(false);
    }
  };

  const handleDownload = async (fmt: "png" | "pdf", runId?: number) => {
    setDownloadingFmt(fmt);
    setError(null);
    try {
      await downloadDriftReport(fmt, { ...parsedScope, run_id: runId });
    } catch (err) {
      setError(err instanceof Error ? err.message : `Failed to export ${fmt.toUpperCase()} report.`);
    } finally {
      setDownloadingFmt(null);
    }
  };

  const globalMetrics = useMemo(
    () => (latestRun?.feature_metrics || []).filter((m) => !m.asset_type),
    [latestRun]
  );

  const heatmapLookup = useMemo(() => {
    const map = new Map<string, DriftFeatureMetric>();
    for (const m of latestRun?.feature_metrics || []) {
      if (m.asset_type) {
        map.set(`${m.feature}::${m.asset_type}`, m);
      }
    }
    return map;
  }, [latestRun]);

  if (user && !canAccess) {
    return (
      <div className="max-w-3xl mx-auto mt-10 p-8 rounded-3xl border border-[#DCE3EC] bg-white text-center space-y-3">
        <ShieldAlert className="w-10 h-10 text-amber-600 mx-auto" />
        <h1 className="text-lg font-extrabold text-[#14243A]">
          Restricted to Admin &amp; Substation Engineers
        </h1>
        <p className="text-xs text-[#526174]">
          Data &amp; Concept Drift analytics are managed by engineering and platform admin roles. Active DriftWarning alerts remain visible in the SCADA Alerts feed.
        </p>
      </div>
    );
  }

  return (
    <div className="max-w-7xl mx-auto space-y-6" data-testid="drift-monitoring-page">
      {/* Header & Controls */}
      <div className="flex flex-wrap items-center justify-between gap-4 bg-white rounded-3xl border border-[#DCE3EC] p-5 shadow-sm">
        <div>
          <div className="flex items-center gap-2 text-[11px] font-bold uppercase tracking-wider text-[#1769C2]">
            <TrendingUp className="w-3.5 h-3.5" />
            <span>Statistical Telemetry &amp; Model Integrity</span>
          </div>
          <h1 className="text-xl font-extrabold text-[#14243A] mt-0.5">
            Data &amp; Concept Drift Monitoring
          </h1>
          <p className="text-xs text-[#526174] mt-1">
            Kolmogorov-Smirnov two-sample tests (continuous &amp; prediction outputs), Population Stability Index (categorical), and closed Work-Order Brier tracking against the 50,000-record baseline.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={lockedSubstationId !== null ? `sub:${lockedSubstationId}` : scopeChoice}
            disabled={lockedSubstationId !== null}
            onChange={(e) => setScopeChoice(e.target.value)}
            aria-label="Drift evaluation scope"
            className="px-3 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] text-xs font-bold text-[#14243A]"
          >
            {lockedSubstationId === null && (
              <option value="fleet">Fleet-wide (All Substations)</option>
            )}
            {substations.map((s) => (
              <option key={s.id} value={`sub:${s.id}`}>
                {s.name} ({s.code})
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => void loadData()}
            disabled={loading}
            className="p-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-[#526174] cursor-pointer"
            title="Refresh"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          </button>

          <button
            type="button"
            disabled={!latestRun || downloadingFmt !== null}
            onClick={() => void handleDownload("png")}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#14243A] cursor-pointer disabled:opacity-50"
          >
            <Download className="w-3.5 h-3.5" />
            <span>{downloadingFmt === "png" ? "Rendering..." : "PNG Report"}</span>
          </button>

          <button
            type="button"
            disabled={!latestRun || downloadingFmt !== null}
            onClick={() => void handleDownload("pdf")}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#14243A] cursor-pointer disabled:opacity-50"
          >
            <FileText className="w-3.5 h-3.5" />
            <span>{downloadingFmt === "pdf" ? "Rendering..." : "PDF Report"}</span>
          </button>

          <button
            type="button"
            disabled={runningNow}
            onClick={() => void handleRunNow()}
            data-testid="drift-run-now-btn"
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white text-xs font-bold shadow-sm cursor-pointer disabled:opacity-50"
          >
            <Play className="w-3.5 h-3.5" />
            <span>{runningNow ? "Evaluating..." : "Run Now"}</span>
          </button>
        </div>
      </div>

      {banner && (
        <div className="p-3.5 rounded-2xl border border-emerald-200 bg-emerald-50 text-emerald-800 text-xs font-semibold flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{banner}</span>
        </div>
      )}

      {error && (
        <div className="p-3.5 rounded-2xl border border-red-200 bg-red-50 text-red-700 text-xs font-semibold flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm">
          <div className="text-[10px] font-bold uppercase tracking-wider text-[#526174]">
            Overall Drift Status
          </div>
          <div className="mt-2 flex items-center gap-2">
            <span
              className={`px-2.5 py-1 rounded-full text-xs font-extrabold border ${statusBadge(
                latestRun?.status || "INSUFFICIENT_DATA"
              )}`}
            >
              {latestRun ? latestRun.status : "NO RUNS YET"}
            </span>
          </div>
          <p className="text-[11px] text-[#526174] mt-2 font-mono">
            Window: {latestRun?.n_readings ?? 0} readings · {latestRun ? `${latestRun.evaluation_ms.toFixed(1)} ms` : "—"}
          </p>
        </div>

        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm">
          <div className="text-[10px] font-bold uppercase tracking-wider text-[#526174]">
            Active Drift Warnings
          </div>
          <div className="text-2xl font-extrabold text-[#14243A] mt-1 font-mono">
            {latestRun?.drifted_features_count ?? 0}
          </div>
          <p className="text-[11px] text-[#526174] mt-1 font-mono">
            p &lt; {config?.ks_pvalue_threshold ?? 0.01} or PSI &gt; {config?.psi_threshold ?? 0.2}
          </p>
        </div>

        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm">
          <div className="text-[10px] font-bold uppercase tracking-wider text-[#526174]">
            Max KS Statistic (D)
          </div>
          <div className="text-2xl font-extrabold text-[#14243A] mt-1 font-mono">
            {latestRun?.max_ks_statistic != null ? latestRun.max_ks_statistic.toFixed(3) : "—"}
          </div>
          <p className="text-[11px] text-[#526174] mt-1 font-mono">
            Pred Drift: {latestRun?.prediction_drift_status || "—"}
          </p>
        </div>

        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm">
          <div className="text-[10px] font-bold uppercase tracking-wider text-[#526174]">
            Max Categorical PSI
          </div>
          <div className="text-2xl font-extrabold text-[#14243A] mt-1 font-mono">
            {latestRun?.max_psi != null ? latestRun.max_psi.toFixed(3) : "—"}
          </div>
          <p className="text-[11px] text-[#526174] mt-1 font-mono">
            Buffer: {config?.buffered_readings ?? 0}/{config?.window_size ?? 500} · {config?.window_minutes ?? 15}m
          </p>
        </div>

        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm">
          <div className="text-[10px] font-bold uppercase tracking-wider text-[#526174]">
            Concept Drift (Brier)
          </div>
          <div className="mt-2">
            <span
              className={`px-2.5 py-0.5 rounded-full text-[11px] font-extrabold border ${statusBadge(
                latestRun?.concept_drift_status || "INSUFFICIENT_LABELS"
              )}`}
            >
              {latestRun?.concept_drift_status || "INSUFFICIENT_LABELS"}
            </span>
          </div>
          <p className="text-[11px] text-[#526174] mt-2 font-mono">
            Labels: {latestRun?.concept_n_labels ?? 0}/{config?.min_labels ?? 30}
            {latestRun?.concept_brier_delta != null
              ? ` · Δ=${latestRun.concept_brier_delta >= 0 ? "+" : ""}${latestRun.concept_brier_delta.toFixed(3)}`
              : ""}
          </p>
        </div>
      </div>

      {/* Heatmap + Longitudinal Trend */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-5 shadow-sm space-y-4">
          <div>
            <h2 className="text-sm font-extrabold text-[#14243A] flex items-center gap-2">
              <BarChart3 className="w-4 h-4 text-[#1769C2]" />
              <span>Feature × Asset-Type KS Heatmap (Stratified)</span>
            </h2>
            <p className="text-xs text-[#526174] mt-0.5">
              Compares each asset class against matching rows in the 50,000-record baseline to eliminate fleet-composition bias.
            </p>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-xs border-separate border-spacing-1.5">
              <thead>
                <tr className="text-[10px] uppercase text-[#526174]">
                  <th className="text-left py-1 pr-2">Feature</th>
                  {ASSET_TYPES.map((a) => (
                    <th key={a} className="text-center py-1 px-1">
                      {a}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {HEATMAP_FEATURES.map((feat) => (
                  <tr key={feat.key}>
                    <td className="font-bold text-[#14243A] pr-2 whitespace-nowrap">
                      {feat.label}
                    </td>
                    {ASSET_TYPES.map((asset) => {
                      const m = heatmapLookup.get(`${feat.key}::${asset}`);
                      return (
                        <td
                          key={asset}
                          title={m?.message || `No ${asset} readings in window`}
                          className={`rounded-xl border p-2.5 text-center font-mono transition ${heatmapCellStyle(
                            m
                          )}`}
                        >
                          <div className="text-xs font-extrabold">
                            {m && m.ks_statistic != null ? m.ks_statistic.toFixed(2) : "—"}
                          </div>
                          <div className="text-[9px] opacity-80">
                            {m
                              ? m.status === "INSUFFICIENT_DATA"
                                ? `n=${m.n_current}`
                                : `p=${formatPValue(m.p_value)}`
                              : "n=0"}
                          </div>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {latestRun?.notes && latestRun.notes.length > 0 && (
            <div className="p-3 rounded-xl bg-[#F8FAFC] border border-[#E2E8F0] text-[11px] text-[#526174] space-y-1">
              {latestRun.notes.map((n, idx) => (
                <div key={idx} className="flex items-start gap-1.5">
                  <Info className="w-3.5 h-3.5 text-[#1769C2] shrink-0 mt-0.5" />
                  <span>{n}</span>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-5 shadow-sm space-y-4">
          <div>
            <h2 className="text-sm font-extrabold text-[#14243A] flex items-center gap-2">
              <Activity className="w-4 h-4 text-[#1769C2]" />
              <span>Longitudinal Drift Trend</span>
            </h2>
            <p className="text-xs text-[#526174] mt-0.5">
              Tracks maximum KS statistic and categorical PSI across persisted evaluation windows.
            </p>
          </div>
          <DriftTrendSvg
            points={trend}
            psiThreshold={config?.psi_threshold ?? 0.2}
          />
        </div>
      </div>

      {/* Feature Metrics Breakdown Table */}
      <div className="bg-white rounded-2xl border border-[#DCE3EC] p-5 shadow-sm space-y-3">
        <h2 className="text-sm font-extrabold text-[#14243A]">
          Global Feature, Categorical PSI &amp; Prediction Shift Details
        </h2>
        {globalMetrics.length === 0 ? (
          <p className="text-xs text-[#526174]">
            No evaluation metrics yet. Click <strong>Run Now</strong> to evaluate the current telemetry window.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead>
                <tr className="border-b border-[#EDF2F7] text-[10px] uppercase text-[#526174]">
                  <th className="py-2 pr-3">Feature</th>
                  <th className="py-2 pr-3">Test</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Samples (Live / Ref)</th>
                  <th className="py-2 pr-3">KS D / p-value</th>
                  <th className="py-2 pr-3">PSI</th>
                  <th className="py-2 pr-3">Mean (Live vs Ref)</th>
                  <th className="py-2">Baseline Source</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#EDF2F7]">
                {globalMetrics.map((m) => (
                  <tr key={m.id}>
                    <td className="py-2.5 pr-3 font-bold text-[#14243A]">
                      {FEATURE_LABELS[m.feature] || m.feature}
                    </td>
                    <td className="py-2.5 pr-3 font-mono uppercase text-[11px]">{m.test}</td>
                    <td className="py-2.5 pr-3">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${statusBadge(
                          m.status
                        )}`}
                      >
                        {m.status}
                      </span>
                    </td>
                    <td className="py-2.5 pr-3 font-mono">
                      {m.n_current.toLocaleString()} / {m.n_reference.toLocaleString()}
                    </td>
                    <td className="py-2.5 pr-3 font-mono">
                      {m.ks_statistic != null
                        ? `${m.ks_statistic.toFixed(3)} (p=${formatPValue(m.p_value)})`
                        : "—"}
                    </td>
                    <td className="py-2.5 pr-3 font-mono">
                      {m.psi != null ? m.psi.toFixed(3) : "—"}
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-[11px]">
                      {m.current_mean != null && m.reference_mean != null
                        ? `${m.current_mean.toFixed(2)} vs ${m.reference_mean.toFixed(2)}`
                        : "—"}
                    </td>
                    <td className="py-2.5">
                      {m.baseline_source === "synthetic_reference" ? (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-50 text-amber-800 border border-amber-200">
                          Synthetic Reference
                        </span>
                      ) : (
                        <span className="text-[11px] text-[#526174]">50k Benchmark CSV</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Historical Runs Table */}
      <div className="bg-white rounded-2xl border border-[#DCE3EC] p-5 shadow-sm space-y-3">
        <h2 className="text-sm font-extrabold text-[#14243A]">
          Historical Drift Evaluations ({runs.length})
        </h2>
        {runs.length === 0 ? (
          <p className="text-xs text-[#526174]">No historical drift runs stored yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead>
                <tr className="border-b border-[#EDF2F7] text-[10px] uppercase text-[#526174]">
                  <th className="py-2 pr-3">Report ID</th>
                  <th className="py-2 pr-3">Timestamp</th>
                  <th className="py-2 pr-3">Scope</th>
                  <th className="py-2 pr-3">Trigger</th>
                  <th className="py-2 pr-3">Readings</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Max KS / PSI</th>
                  <th className="py-2 text-right">Export</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#EDF2F7]">
                {runs.map((r) => (
                  <tr key={r.id}>
                    <td className="py-2 pr-3 font-mono font-bold text-[#123D78]">{r.report_id}</td>
                    <td className="py-2 pr-3 font-mono text-[11px]">
                      {new Date(r.created_at).toLocaleString()}
                    </td>
                    <td className="py-2 pr-3">{r.scope_label || r.scope_type}</td>
                    <td className="py-2 pr-3 font-mono text-[11px]">{r.trigger_source}</td>
                    <td className="py-2 pr-3 font-mono">{r.n_readings}</td>
                    <td className="py-2 pr-3">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${statusBadge(
                          r.status
                        )}`}
                      >
                        {r.status}
                      </span>
                    </td>
                    <td className="py-2 pr-3 font-mono text-[11px]">
                      {r.max_ks_statistic != null ? r.max_ks_statistic.toFixed(3) : "—"} /{" "}
                      {r.max_psi != null ? r.max_psi.toFixed(3) : "—"}
                    </td>
                    <td className="py-2 text-right space-x-1.5 whitespace-nowrap">
                      <button
                        type="button"
                        onClick={() => void handleDownload("png", r.id)}
                        className="px-2 py-1 rounded-lg border border-[#DCE3EC] hover:border-[#1769C2] text-[10px] font-bold cursor-pointer"
                      >
                        PNG
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDownload("pdf", r.id)}
                        className="px-2 py-1 rounded-lg border border-[#DCE3EC] hover:border-[#1769C2] text-[10px] font-bold cursor-pointer"
                      >
                        PDF
                      </button>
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
