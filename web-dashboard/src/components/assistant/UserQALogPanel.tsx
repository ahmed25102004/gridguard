"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Clock,
  MessageSquareText,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { getAssistantHistory, QALogItem } from "../../lib/api/assistant";
import { ApiError } from "../../lib/api/client";
import { useDashboard } from "../layout/DashboardContext";
import { CitationBadge } from "./CitationBadge";

export function UserQALogPanel() {
  const { toggleAssistant } = useDashboard();
  const [logs, setLogs] = useState<QALogItem[]>([]);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadHistory = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const items = await getAssistantHistory(undefined, 100);
      setLogs(items);
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 401) {
        setError("Your session has expired. Redirecting to sign in...");
      } else {
        setError(
          err instanceof ApiError
            ? err.detail
            : err instanceof Error
              ? err.message
              : "Failed to load your AI query history."
        );
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadHistory();
  }, [loadHistory]);

  const filteredLogs = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return logs;
    return logs.filter(
      (item) =>
        item.query.toLowerCase().includes(q) ||
        item.ai_response.toLowerCase().includes(q) ||
        item.citations.some((c) =>
          c.document_name.toLowerCase().includes(q)
        )
    );
  }, [logs, search]);

  return (
    <div className="space-y-5" data-testid="user-qalog-panel">
      <div className="p-5 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm flex flex-wrap items-center justify-between gap-4">
        <div>
          <h3 className="text-lg font-extrabold text-[#14243A] flex items-center gap-2">
            <MessageSquareText className="w-5 h-5 text-[#1769C2]" />
            <span>My AI Technical Q&amp;A History (QALog)</span>
          </h3>
          <p className="text-xs text-[#526174] mt-0.5">
            Personal archived inquiries, answers, groundedness metrics, and clickable OEM manual citations.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={toggleAssistant}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white text-xs font-bold transition cursor-pointer"
          >
            <Sparkles className="w-3.5 h-3.5" />
            <span>Ask New Question</span>
          </button>
          <button
            type="button"
            onClick={loadHistory}
            disabled={loading}
            className="p-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-[#526174] hover:text-[#14243A] transition cursor-pointer disabled:opacity-50"
            aria-label="Refresh Q&A history"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* Search Bar */}
      <div className="relative">
        <Search className="w-4 h-4 text-[#526174] absolute left-3.5 top-1/2 -translate-y-1/2" />
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search your past queries, answers, or cited OEM manual filename..."
          className="w-full pl-10 pr-4 py-2.5 rounded-2xl border border-[#DCE3EC] bg-white text-xs text-[#14243A] focus:outline-none focus:border-[#1769C2]"
        />
      </div>

      {error && (
        <div className="p-4 rounded-2xl border border-[#FECACA] bg-[#FEF2F2] text-xs font-semibold text-[#B91C1C] flex items-center gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {loading ? (
        <div className="p-10 rounded-2xl border border-[#DCE3EC] bg-white text-center text-xs text-[#526174]">
          Loading your AI Maintenance Assistant history...
        </div>
      ) : error ? null : filteredLogs.length === 0 ? (
        <div className="p-10 rounded-2xl border border-[#DCE3EC] bg-white text-center text-xs text-[#526174] space-y-2">
          <p>
            {logs.length === 0
              ? "You have not submitted any AI Assistant queries yet."
              : "No Q&A records match your search filter."}
          </p>
        </div>
      ) : (
        <div className="space-y-3.5">
          {filteredLogs.map((item) => (
            <div
              key={item.id}
              className="p-5 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm space-y-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E5EBF3] pb-2.5">
                <div className="flex items-center gap-2 text-xs">
                  <span className="font-mono font-bold text-[#123D78]">
                    QA #{item.id}
                  </span>
                  {(() => {
                    const status =
                      item.verification_status ??
                      (item.is_grounded
                        ? "Verified Manual Answer"
                        : "Insufficient Evidence");
                    const isVerified = status === "Verified Manual Answer";
                    const cls = isVerified
                      ? "bg-[#DCFCE7] text-[#15803D]"
                      : status === "Partially Supported"
                        ? "bg-[#DBEAFE] text-[#1D4ED8]"
                        : status === "General Knowledge Answer"
                          ? "bg-[#EDE9FE] text-[#6D28D9]"
                          : status === "Retrieval Failed"
                            ? "bg-[#FEE2E2] text-[#B91C1C]"
                            : "bg-[#FEF3C7] text-[#B45309]";
                    return (
                      <span
                        className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold ${cls}`}
                        title={item.status_reason || undefined}
                      >
                        <ShieldCheck className="w-3 h-3" />
                        {status}
                      </span>
                    );
                  })()}
                  {item.latency_ms !== null && item.latency_ms !== undefined && (
                    <span className="font-mono text-[10px] text-[#526174]">
                      {item.latency_ms} ms
                    </span>
                  )}
                </div>

                <span className="inline-flex items-center gap-1 text-[11px] font-mono text-[#526174]">
                  <Clock className="w-3 h-3" />
                  {new Date(item.timestamp).toLocaleString()}
                </span>
              </div>

              <div>
                <span className="text-[10px] font-bold uppercase tracking-wider text-[#526174] block mb-0.5">
                  Question
                </span>
                <p className="text-xs font-bold text-[#14243A]">{item.query}</p>
              </div>

              <div>
                <span className="text-[10px] font-bold uppercase tracking-wider text-[#526174] block mb-0.5">
                  Assistant Response
                </span>
                <p className="text-xs text-[#14243A] whitespace-pre-wrap leading-relaxed bg-[#F8FAFC] p-3.5 rounded-xl border border-[#E5EBF3]">
                  {item.ai_response}
                </p>
              </div>

              {item.citations && item.citations.length > 0 && (
                <div className="pt-1 flex flex-wrap items-center gap-2">
                  <span className="text-[10px] font-bold uppercase tracking-wider text-[#526174]">
                    Verified Citations:
                  </span>
                  {item.citations.map((cit, idx) => (
                    <CitationBadge
                      key={`${item.id}-${cit.document_name}-${cit.page_num}-${idx}`}
                      citation={cit}
                      theme="light"
                    />
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
