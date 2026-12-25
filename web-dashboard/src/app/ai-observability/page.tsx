"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Cpu,
  Database,
  Gauge,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  Zap,
} from "lucide-react";
import {
  clearRagCache,
  deleteManual,
  fetchRagHealth,
  fetchRagObservability,
  linkAssetManual,
  ProviderObservabilityStats,
  RagHealthReport,
  RagObservabilityDashboard,
} from "../../lib/api/assistant";
import { getCurrentUser } from "../../lib/api/auth";

const PROVIDER_META: Record<
  string,
  { label: string; tier: string; accent: string }
> = {
  gemini: {
    label: "Google Gemini",
    tier: "Primary Cloud LLM",
    accent: "text-[#1769C2]",
  },
  openai: {
    label: "OpenAI GPT-4o",
    tier: "Secondary Fallback",
    accent: "text-[#0F766E]",
  },
  ollama: {
    label: "Local Ollama (Llama 3)",
    tier: "Offline Edge Fallback",
    accent: "text-[#6D28D9]",
  },
};

function circuitBadgeClasses(state: string): string {
  if (state === "CLOSED") {
    return "bg-emerald-50 text-emerald-700 border-emerald-200";
  }
  if (state === "HALF_OPEN") {
    return "bg-amber-50 text-amber-700 border-amber-200";
  }
  return "bg-red-50 text-red-700 border-red-200";
}

function formatTs(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  } catch {
    return iso;
  }
}

export default function AiObservabilityPage() {
  const [data, setData] = useState<RagObservabilityDashboard | null>(null);
  const [ragHealth, setRagHealth] = useState<RagHealthReport | null>(null);
  const [linkingAssetId, setLinkingAssetId] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [bannerMsg, setBannerMsg] = useState<string | null>(null);
  const [userRole, setUserRole] = useState<string | null>(null);

  const canClearCache =
    userRole === "Admin" ||
    userRole === "SuperAdmin" ||
    userRole === "Engineer";

  const loadMetrics = useCallback(async (isSilent = false) => {
    if (!isSilent) setRefreshing(true);
    try {
      const [snapshot, healthSnap] = await Promise.all([
        fetchRagObservability(),
        fetchRagHealth().catch(() => null),
      ]);
      setData(snapshot);
      if (healthSnap) setRagHealth(healthSnap);
      setError(null);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to fetch RAG observability metrics."
      );
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    getCurrentUser()
      .then((u) => setUserRole(u.role))
      .catch(() => setUserRole(null));
    loadMetrics(false);
  }, [loadMetrics]);

  useEffect(() => {
    if (!autoRefresh) return;
    const timer = setInterval(() => {
      loadMetrics(true);
    }, 10000);
    return () => clearInterval(timer);
  }, [autoRefresh, loadMetrics]);

  const handleClearCache = async () => {
    if (!canClearCache || clearing) return;
    setClearing(true);
    setBannerMsg(null);
    try {
      const res = await clearRagCache();
      setBannerMsg(
        `Semantic query cache cleared (${res.entries_removed} entries removed).`
      );
      await loadMetrics(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to clear semantic cache."
      );
    } finally {
      setClearing(false);
    }
  };

  const orderedProviders = useMemo(() => {
    if (!data?.llm_providers) return [];
    const preferredOrder = ["gemini", "openai", "ollama"];
    const entries: Array<[string, ProviderObservabilityStats]> = [];
    for (const key of preferredOrder) {
      if (data.llm_providers[key]) {
        entries.push([key, data.llm_providers[key]]);
      }
    }
    for (const [key, val] of Object.entries(data.llm_providers)) {
      if (!preferredOrder.includes(key)) {
        entries.push([key, val]);
      }
    }
    return entries;
  }, [data]);

  const tokenTotals = useMemo(() => {
    let prompt = 0;
    let completion = 0;
    let total = 0;
    for (const [, stats] of orderedProviders) {
      prompt += stats.prompt_tokens || 0;
      completion += stats.completion_tokens || 0;
      total += stats.total_tokens || 0;
    }
    return { prompt, completion, total };
  }, [orderedProviders]);

  const hitRatePct = data
    ? `${(data.semantic_cache.hit_rate * 100).toFixed(1)}%`
    : "0.0%";

  return (
    <div className="space-y-6">
      {/* Header Strip */}
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4 bg-white rounded-2xl border border-[#DCE3EC] p-5 shadow-sm">
        <div className="flex items-start gap-3">
          <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-[#123D78] to-[#1769C2] flex items-center justify-center text-white shadow-sm shrink-0">
            <Gauge className="w-5 h-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-[10px] font-bold uppercase tracking-wider text-[#1769C2]">
                Sprint 6 &bull; RAG Resilience &amp; Telemetry
              </span>
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">
                <CheckCircle2 className="w-3 h-3" />
                {data?.semantic_cache.backend?.toUpperCase() || "REDIS"} CACHE
              </span>
            </div>
            <h1 className="text-xl font-extrabold text-[#14243A] mt-0.5">
              AI RAG Cache &amp; Multi-Provider Observability
            </h1>
            <p className="text-xs text-[#526174] mt-0.5">
              Live cosine semantic cache (&gt; 0.96), automatic &lt;500ms circuit
              breaker failover (Gemini &rarr; OpenAI GPT-4o &rarr; Local Ollama),
              latency, and token telemetry.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setAutoRefresh((v) => !v)}
            className={`px-3 py-2 rounded-xl text-xs font-bold border transition cursor-pointer ${
              autoRefresh
                ? "bg-[#E8F1FB] border-[#1769C2] text-[#123D78]"
                : "bg-white border-[#DCE3EC] text-[#526174]"
            }`}
          >
            Auto-Refresh (10s): {autoRefresh ? "ON" : "OFF"}
          </button>

          <button
            type="button"
            onClick={() => loadMetrics(false)}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-bold bg-white border border-[#DCE3EC] text-[#14243A] hover:border-[#1769C2] transition cursor-pointer disabled:opacity-50"
          >
            <RefreshCw
              className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`}
            />
            Refresh
          </button>

          {canClearCache && (
            <button
              type="button"
              onClick={handleClearCache}
              disabled={clearing}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-bold bg-red-600 text-white hover:bg-red-700 transition cursor-pointer disabled:opacity-50"
            >
              <Trash2 className="w-3.5 h-3.5" />
              {clearing ? "Clearing..." : "Clear Cache"}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="rounded-2xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-semibold text-red-700 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {bannerMsg && (
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-semibold text-emerald-700 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{bannerMsg}</span>
        </div>
      )}

      {/* Top 4 KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm">
          <div className="flex items-center justify-between text-[#526174]">
            <span className="text-[11px] font-bold uppercase tracking-wider">
              Semantic Cache Hit Rate
            </span>
            <Database className="w-4 h-4 text-[#1769C2]" />
          </div>
          <div className="text-2xl font-extrabold text-[#14243A] mt-2 font-mono">
            {loading ? "..." : hitRatePct}
          </div>
          <p className="text-[11px] text-[#526174] mt-1 font-mono">
            Hits: {data?.semantic_cache.cache_hits ?? 0} &bull; Misses:{" "}
            {data?.semantic_cache.cache_misses ?? 0} &bull; &gt;
            {data?.semantic_cache.similarity_threshold ?? 0.96}
          </p>
        </div>

        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm">
          <div className="flex items-center justify-between text-[#526174]">
            <span className="text-[11px] font-bold uppercase tracking-wider">
              Avg Cache Lookup
            </span>
            <Zap className="w-4 h-4 text-amber-500" />
          </div>
          <div className="text-2xl font-extrabold text-[#14243A] mt-2 font-mono">
            {loading
              ? "..."
              : `${(data?.semantic_cache.avg_lookup_ms ?? 0).toFixed(2)} ms`}
          </div>
          <p className="text-[11px] text-[#526174] mt-1 font-mono">
            Stored Entries: {data?.semantic_cache.entries_stored ?? 0} &bull;
            TTL: {data?.semantic_cache.ttl_seconds ?? 3600}s
          </p>
        </div>

        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm">
          <div className="flex items-center justify-between text-[#526174]">
            <span className="text-[11px] font-bold uppercase tracking-wider">
              Failover Transitions
            </span>
            <ShieldAlert className="w-4 h-4 text-red-500" />
          </div>
          <div className="text-2xl font-extrabold text-[#14243A] mt-2 font-mono">
            {loading ? "..." : data?.total_fallback_events ?? 0}
          </div>
          <p className="text-[11px] text-[#526174] mt-1 font-mono">
            Circuit SLA: &lt;500ms &bull; Store:{" "}
            {data?.telemetry_backend ?? "memory"}
          </p>
        </div>

        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm">
          <div className="flex items-center justify-between text-[#526174]">
            <span className="text-[11px] font-bold uppercase tracking-wider">
              LLM Token Usage
            </span>
            <Sparkles className="w-4 h-4 text-violet-600" />
          </div>
          <div className="text-2xl font-extrabold text-[#14243A] mt-2 font-mono">
            {loading ? "..." : tokenTotals.total.toLocaleString()}
          </div>
          <p className="text-[11px] text-[#526174] mt-1 font-mono">
            Prompt: {tokenTotals.prompt.toLocaleString()} &bull; Completion:{" "}
            {tokenTotals.completion.toLocaleString()}
          </p>
        </div>
      </div>

      {/* Multi-Provider Failover Chain Cards */}
      <div>
        <div className="flex items-center justify-between mb-3">
          <h2 className="text-sm font-extrabold text-[#14243A] flex items-center gap-2">
            <Cpu className="w-4 h-4 text-[#1769C2]" />
            Multi-Provider Failover Chain &amp; Circuit Breakers
          </h2>
          <span className="text-[11px] font-mono text-[#526174]">
            Gemini &rarr; OpenAI GPT-4o &rarr; Local Ollama (Llama 3)
          </span>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          {orderedProviders.map(([key, stats]) => {
            const meta = PROVIDER_META[key] || {
              label: key.toUpperCase(),
              tier: "Configured Provider",
              accent: "text-[#14243A]",
            };
            const cbState = stats.circuit_breaker?.state || "CLOSED";
            return (
              <div
                key={key}
                className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm space-y-3"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <span className="text-[10px] font-bold uppercase tracking-wider text-[#526174]">
                      {meta.tier}
                    </span>
                    <h3 className={`text-sm font-extrabold ${meta.accent}`}>
                      {meta.label}
                    </h3>
                    <p className="text-[11px] font-mono text-[#526174]">
                      Model: {stats.model}
                    </p>
                  </div>
                  <span
                    className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[10px] font-extrabold border font-mono ${circuitBadgeClasses(
                      cbState
                    )}`}
                  >
                    <ShieldCheck className="w-3 h-3" />
                    {cbState}
                  </span>
                </div>

                <div className="grid grid-cols-3 gap-2 pt-2 border-t border-[#EDF2F7] text-center">
                  <div className="rounded-xl bg-[#F8FAFC] p-2">
                    <div className="text-[10px] text-[#526174] font-semibold">
                      Avg Latency
                    </div>
                    <div className="text-xs font-extrabold font-mono text-[#14243A] mt-0.5">
                      {stats.avg_latency_ms.toFixed(1)} ms
                    </div>
                  </div>
                  <div className="rounded-xl bg-[#F8FAFC] p-2">
                    <div className="text-[10px] text-[#526174] font-semibold">
                      Success / Fail
                    </div>
                    <div className="text-xs font-extrabold font-mono text-[#14243A] mt-0.5">
                      <span className="text-emerald-600">{stats.successes}</span>{" "}
                      / <span className="text-red-600">{stats.failures}</span>
                    </div>
                  </div>
                  <div className="rounded-xl bg-[#F8FAFC] p-2">
                    <div className="text-[10px] text-[#526174] font-semibold">
                      Tokens
                    </div>
                    <div className="text-xs font-extrabold font-mono text-[#14243A] mt-0.5">
                      {stats.total_tokens.toLocaleString()}
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-between text-[11px] font-mono text-[#526174]">
                  <span>Circuit Trips: {stats.circuit_breaker?.trip_count ?? 0}</span>
                  <span>Fast-Skips: {stats.circuit_skips}</span>
                </div>

                {stats.circuit_breaker?.last_error && (
                  <p className="text-[11px] text-red-600 bg-red-50 border border-red-100 rounded-xl px-2.5 py-1.5 truncate">
                    Last Error: {stats.circuit_breaker.last_error}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {/* Recent Fallback Transitions & Provider Invocations */}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        {/* Fallback Events */}
        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm">
          <h2 className="text-sm font-extrabold text-[#14243A] mb-3 flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-amber-500" />
            Recent Failover Events
          </h2>
          {!data?.recent_fallbacks?.length ? (
            <div className="text-xs text-[#526174] py-8 text-center bg-[#F8FAFC] rounded-xl border border-dashed border-[#DCE3EC]">
              No failover events recorded yet — primary provider operating
              normally.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs text-left">
                <thead>
                  <tr className="border-b border-[#EDF2F7] text-[10px] uppercase text-[#526174]">
                    <th className="py-2 pr-3">Time</th>
                    <th className="py-2 pr-3">Transition</th>
                    <th className="py-2 pr-3">HTTP</th>
                    <th className="py-2 pr-3">Switchover</th>
                    <th className="py-2">Reason</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#EDF2F7]">
                  {data.recent_fallbacks
                    .slice()
                    .reverse()
                    .map((ev, idx) => (
                      <tr key={`${ev.timestamp}-${idx}`}>
                        <td className="py-2 pr-3 font-mono text-[11px] text-[#526174]">
                          {formatTs(ev.timestamp)}
                        </td>
                        <td className="py-2 pr-3 font-bold text-[#14243A] whitespace-nowrap">
                          <span className="inline-flex items-center gap-1">
                            {ev.from_provider}
                            <ArrowRight className="w-3 h-3 text-[#1769C2]" />
                            {ev.to_provider}
                          </span>
                        </td>
                        <td className="py-2 pr-3 font-mono font-bold text-red-600">
                          {ev.status_code ?? "ERR"}
                        </td>
                        <td className="py-2 pr-3 font-mono text-emerald-700 font-bold">
                          {ev.switchover_ms.toFixed(2)} ms
                        </td>
                        <td className="py-2 text-[#526174] max-w-[180px] truncate">
                          {ev.reason}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Recent Provider Invocations */}
        <div className="bg-white rounded-2xl border border-[#DCE3EC] p-4 shadow-sm">
          <h2 className="text-sm font-extrabold text-[#14243A] mb-3 flex items-center gap-2">
            <Activity className="w-4 h-4 text-[#1769C2]" />
            Recent LLM Invocations
          </h2>
          {!data?.recent_invocations?.length ? (
            <div className="text-xs text-[#526174] py-8 text-center bg-[#F8FAFC] rounded-xl border border-dashed border-[#DCE3EC]">
              No LLM synthesis calls recorded yet. Ask the AI Assistant to see
              live telemetry.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs text-left">
                <thead>
                  <tr className="border-b border-[#EDF2F7] text-[10px] uppercase text-[#526174]">
                    <th className="py-2 pr-3">Time</th>
                    <th className="py-2 pr-3">Provider / Model</th>
                    <th className="py-2 pr-3">Status</th>
                    <th className="py-2 pr-3">Latency</th>
                    <th className="py-2">Tokens</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#EDF2F7]">
                  {data.recent_invocations
                    .slice()
                    .reverse()
                    .map((inv, idx) => (
                      <tr key={`${inv.timestamp}-${idx}`}>
                        <td className="py-2 pr-3 font-mono text-[11px] text-[#526174]">
                          {formatTs(inv.timestamp)}
                        </td>
                        <td className="py-2 pr-3 font-bold text-[#14243A]">
                          {inv.provider}{" "}
                          <span className="font-mono font-normal text-[11px] text-[#526174]">
                            ({inv.model})
                          </span>
                        </td>
                        <td className="py-2 pr-3">
                          {inv.success ? (
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">
                              OK
                            </span>
                          ) : (
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-red-50 text-red-700 border border-red-200">
                              {inv.status_code ?? "FAIL"}
                            </span>
                          )}
                        </td>
                        <td className="py-2 pr-3 font-mono text-[#14243A]">
                          {inv.latency_ms.toFixed(1)} ms
                        </td>
                        <td className="py-2 font-mono text-[#526174]">
                          {inv.total_tokens.toLocaleString()}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* Operator RAG Health & Asset-Manual Linkage Diagnostics */}
      {ragHealth && (
        <div
          data-testid="rag-health-section"
          className="bg-white rounded-2xl border border-[#DCE3EC] p-5 shadow-sm space-y-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-extrabold text-[#14243A] flex items-center gap-2">
                <Database className="w-4 h-4 text-[#1769C2]" />
                RAG Index Health &amp; Asset-to-Manual Linkage
              </h2>
              <p className="text-xs text-[#526174]">
                Embedding parity:{" "}
                <span className="font-mono font-bold">
                  {ragHealth.embedding_config.query_model} ({ragHealth.embedding_config.query_dimension}d)
                </span>{" "}
                · {ragHealth.embedding_config.dimension_match ? "Verified Match" : "MISMATCH"} ·{" "}
                {ragHealth.total_chunks_in_store.toLocaleString()} indexed chunks
              </p>
            </div>
            <span
              className={`px-3 py-1 rounded-full text-xs font-bold border ${
                ragHealth.status === "healthy"
                  ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                  : "bg-amber-50 text-amber-800 border-amber-200"
              }`}
            >
              {ragHealth.status.toUpperCase()} · {ragHealth.manuals_indexed}/{ragHealth.manuals_total} Manuals Indexed
            </span>
          </div>

          {ragHealth.warnings.length > 0 && (
            <div className="p-3 rounded-xl border border-amber-200 bg-amber-50 text-xs text-amber-900 space-y-1">
              {ragHealth.warnings.map((w, i) => (
                <div key={i} className="flex items-center gap-1.5">
                  <AlertTriangle className="w-3.5 h-3.5 text-amber-600 shrink-0" />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}

          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead>
                <tr className="border-b border-[#EDF2F7] text-[10px] uppercase text-[#526174]">
                  <th className="py-2 pr-3">Manual ID</th>
                  <th className="py-2 pr-3">Manufacturer</th>
                  <th className="py-2 pr-3">Category</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Pages</th>
                  <th className="py-2 pr-3">Chunks (Embedded)</th>
                  <th className="py-2 pr-3">Linked Assets</th>
                  <th className="py-2 pr-3">Last Error</th>
                  {canClearCache && <th className="py-2 text-right">Action</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-[#EDF2F7]">
                {ragHealth.manuals.map((m) => (
                  <tr key={m.manual_id}>
                    <td className="py-2 pr-3 font-mono font-bold text-[#123D78]">{m.manual_id}</td>
                    <td className="py-2 pr-3 font-semibold">{m.manufacturer}</td>
                    <td className="py-2 pr-3 uppercase text-[11px]">{m.asset_category}</td>
                    <td className="py-2 pr-3">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                          m.status === "indexed"
                            ? "bg-emerald-100 text-emerald-800"
                            : m.status === "failed"
                              ? "bg-red-100 text-red-800"
                              : "bg-sky-100 text-sky-800"
                        }`}
                      >
                        {m.status}
                      </span>
                    </td>
                    <td className="py-2 pr-3 font-mono">{m.page_count}</td>
                    <td className="py-2 pr-3 font-mono">
                      {m.embedded_chunk_count}/{m.chunk_count}
                    </td>
                    <td className="py-2 pr-3 font-mono text-[11px]">
                      {m.linked_assets?.length
                        ? m.linked_assets.map((a) => a.asset_id).join(", ")
                        : "—"}
                    </td>
                    <td className="py-2 pr-3 text-red-600 max-w-[200px] truncate">
                      {m.last_error || "—"}
                    </td>
                    {canClearCache && (
                      <td className="py-2 text-right">
                        <button
                          type="button"
                          onClick={async () => {
                            if (!window.confirm(`Delete manual '${m.manual_id}' and all its indexed chunks?`)) return;
                            try {
                              await deleteManual(m.manual_id);
                              setBannerMsg(`Deleted manual '${m.manual_id}'.`);
                              await loadMetrics(true);
                            } catch (err) {
                              setError(err instanceof Error ? err.message : "Delete failed");
                            }
                          }}
                          className="inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-red-200 text-red-600 hover:bg-red-50 text-[11px] font-bold cursor-pointer"
                        >
                          <Trash2 className="w-3 h-3" /> Delete
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {ragHealth.unlinked_assets && ragHealth.unlinked_assets.length > 0 && canClearCache && (
            <div className="pt-3 border-t border-[#EDF2F7] space-y-2">
              <div className="text-xs font-bold text-[#14243A]">
                Unlinked Assets ({ragHealth.unlinked_assets.length}) — Link an Asset to an Indexed Manual
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2">
                {ragHealth.unlinked_assets.slice(0, 9).map((a) => (
                  <div
                    key={a.id}
                    className="p-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] flex items-center justify-between gap-2 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="font-mono font-bold text-[#14243A] truncate">{a.asset_id}</div>
                      <div className="text-[10px] text-[#526174] truncate">
                        {a.manufacturer} · {a.asset_type}
                      </div>
                    </div>
                    <select
                      disabled={linkingAssetId === a.id}
                      defaultValue=""
                      onChange={async (e) => {
                        const mid = e.target.value;
                        if (!mid) return;
                        setLinkingAssetId(a.id);
                        try {
                          await linkAssetManual(a.id, mid);
                          setBannerMsg(`Linked ${a.asset_id} to manual ${mid}.`);
                          await loadMetrics(true);
                        } catch (err) {
                          setError(err instanceof Error ? err.message : "Link failed");
                        } finally {
                          setLinkingAssetId(null);
                        }
                      }}
                      className="px-2 py-1 rounded-lg border border-[#DCE3EC] bg-white text-[11px] max-w-[140px]"
                    >
                      <option value="">Link manual...</option>
                      {ragHealth.manuals
                        .filter((m) => m.status === "indexed")
                        .map((m) => (
                          <option key={m.manual_id} value={m.manual_id}>
                            {m.manual_id}
                          </option>
                        ))}
                    </select>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
