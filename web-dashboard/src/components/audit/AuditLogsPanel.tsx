"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  Eye,
  History,
  Lock,
  RefreshCw,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import { getAssistantHistory, QALogItem } from "../../lib/api/assistant";
import { AuditLogItem, fetchAuditLogs } from "../../lib/api/audit";
import { fetchUsers, UserSummary } from "../../lib/api/auth";
import { ApiError } from "../../lib/api/client";
import { useDashboard } from "../layout/DashboardContext";

const ACTION_TYPES = [
  "ALL",
  "AUTH_LOGIN",
  "AUTH_REGISTER",
  "AUTH_LOGOUT",
  "ASSET_CREATE",
  "ASSET_UPDATE",
  "ASSET_DELETE",
  "WORK_ORDER_CREATE",
  "WORK_ORDER_ASSIGN",
  "WORK_ORDER_STATUS_UPDATE",
];

export function AuditLogsPanel() {
  const { selectedSubstationId } = useDashboard();
  const [subView, setSubView] = useState<"system" | "ai">("system");

  // System Audit Logs State
  const [logs, setLogs] = useState<AuditLogItem[]>([]);
  const [total, setTotal] = useState(0);
  const [users, setUsers] = useState<UserSummary[]>([]);
  const [search, setSearch] = useState("");
  const [userFilter, setUserFilter] = useState<string>("ALL");
  const [actionFilter, setActionFilter] = useState<string>("ALL");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedLog, setSelectedLog] = useState<AuditLogItem | null>(null);

  // AI QALog Compliance State
  const [qaLogs, setQaLogs] = useState<QALogItem[]>([]);
  const [loadingQa, setLoadingQa] = useState(false);

  const loadAuditLogs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [res, usersRes] = await Promise.all([
        fetchAuditLogs({
          search: search || undefined,
          user_id: userFilter !== "ALL" ? Number(userFilter) : undefined,
          action_type: actionFilter !== "ALL" ? actionFilter : undefined,
          substation_id: selectedSubstationId,
          date_from: dateFrom || undefined,
          date_to: dateTo || undefined,
          limit: 100,
        }),
        fetchUsers().catch(() => [] as UserSummary[]),
      ]);
      setLogs(res.items);
      setTotal(res.total);
      setUsers(usersRes);
    } catch (err: unknown) {
      setError(
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : "Failed to load audit logs."
      );
    } finally {
      setLoading(false);
    }
  }, [search, userFilter, actionFilter, selectedSubstationId, dateFrom, dateTo]);

  const loadQaLogs = useCallback(async () => {
    setLoadingQa(true);
    try {
      const items = await getAssistantHistory(undefined, 50);
      setQaLogs(items);
    } catch {
      setQaLogs([]);
    } finally {
      setLoadingQa(false);
    }
  }, []);

  useEffect(() => {
    if (subView === "system") {
      void loadAuditLogs();
    } else {
      void loadQaLogs();
    }
  }, [subView, loadAuditLogs, loadQaLogs]);

  return (
    <div className="space-y-5" data-testid="audit-logs-panel">
      {/* Header + Append-only Compliance Pill */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-lg font-extrabold text-[#14243A]">
            Platform Audit Logs
          </h3>
          <p className="text-xs text-[#526174]">
            Immutable audit trail recording operator actions, asset mutations, IPs, and before/after snapshots.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <span className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#E8F1FB] text-[#123D78] text-[11px] font-bold">
            <Lock className="w-3.5 h-3.5" />
            Append-Only · Read-Only
          </span>
          <button
            type="button"
            onClick={() =>
              subView === "system" ? void loadAuditLogs() : void loadQaLogs()
            }
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#14243A] cursor-pointer"
          >
            <RefreshCw
              className={`w-3.5 h-3.5 ${loading || loadingQa ? "animate-spin" : ""}`}
            />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* Sub-view Switcher: Platform Operations vs AI Q&A Audit Logs */}
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => setSubView("system")}
          className={`inline-flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-bold border transition cursor-pointer ${
            subView === "system"
              ? "bg-[#123D78] border-[#123D78] text-white"
              : "bg-white border-[#DCE3EC] text-[#14243A]"
          }`}
        >
          <History className="w-3.5 h-3.5" />
          <span>System Operations Audit ({total})</span>
        </button>

        <button
          type="button"
          onClick={() => setSubView("ai")}
          className={`inline-flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-bold border transition cursor-pointer ${
            subView === "ai"
              ? "bg-[#123D78] border-[#123D78] text-white"
              : "bg-white border-[#DCE3EC] text-[#14243A]"
          }`}
        >
          <Sparkles className="w-3.5 h-3.5" />
          <span>AI Assistant Q&amp;A Trail</span>
        </button>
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

      {subView === "system" ? (
        <>
          {/* Filters */}
          <div className="p-4 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 text-xs">
            <div className="relative lg:col-span-2">
              <Search className="w-3.5 h-3.5 text-[#526174] absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search action, user email, IP, or asset ID..."
                aria-label="Search audit logs"
                className="w-full pl-9 pr-3 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] focus:bg-white focus:outline-none focus:border-[#1769C2]"
              />
            </div>

            <select
              value={userFilter}
              onChange={(e) => setUserFilter(e.target.value)}
              aria-label="Filter audit logs by user"
              className="px-3 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] font-bold text-[#14243A]"
            >
              <option value="ALL">All Users</option>
              {users.map((u) => (
                <option key={u.id} value={u.id}>
                  #{u.id} · {u.full_name || u.email}
                </option>
              ))}
            </select>

            <select
              value={actionFilter}
              onChange={(e) => setActionFilter(e.target.value)}
              aria-label="Filter audit logs by action type"
              className="px-3 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] font-bold text-[#14243A]"
            >
              {ACTION_TYPES.map((act) => (
                <option key={act} value={act}>
                  {act === "ALL" ? "All Actions" : act}
                </option>
              ))}
            </select>

            <div className="flex items-center gap-1.5">
              <input
                type="date"
                value={dateFrom}
                onChange={(e) => setDateFrom(e.target.value)}
                aria-label="Audit date from"
                className="w-1/2 px-2 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] text-[11px] text-[#14243A]"
              />
              <input
                type="date"
                value={dateTo}
                onChange={(e) => setDateTo(e.target.value)}
                aria-label="Audit date to"
                className="w-1/2 px-2 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] text-[11px] text-[#14243A]"
              />
            </div>
          </div>

          {/* Audit Logs Table */}
          <div className="rounded-2xl border border-[#DCE3EC] bg-white shadow-sm overflow-hidden">
            {loading && logs.length === 0 ? (
              <div className="p-12 text-center text-xs text-[#526174]">
                Loading immutable audit logs...
              </div>
            ) : logs.length === 0 ? (
              <div className="p-12 text-center text-xs text-[#526174]">
                No audit events match your filter criteria.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-[#F8FAFC] border-b border-[#DCE3EC] text-[#526174] text-[11px] uppercase tracking-wider">
                      <th className="py-3.5 px-4">Timestamp</th>
                      <th className="py-3.5 px-4">User</th>
                      <th className="py-3.5 px-4">Action Type</th>
                      <th className="py-3.5 px-4">Asset / Ref</th>
                      <th className="py-3.5 px-4">IP Address</th>
                      <th className="py-3.5 px-4 text-right">Details</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E5EBF3]">
                    {logs.map((item) => (
                      <tr
                        key={item.id}
                        onClick={() => setSelectedLog(item)}
                        className="hover:bg-[#F3F6FA] transition cursor-pointer"
                      >
                        <td className="py-3 px-4 font-mono text-[11px] text-[#526174] whitespace-nowrap">
                          {new Date(item.timestamp).toLocaleString()}
                        </td>
                        <td className="py-3 px-4">
                          <div className="font-bold text-[#14243A]">
                            {item.user_name || item.user_email || "System"}
                          </div>
                          <div className="text-[10px] font-mono text-[#526174]">
                            User ID: {item.user_id ?? "—"}
                          </div>
                        </td>
                        <td className="py-3 px-4">
                          <span className="px-2.5 py-0.5 rounded-md bg-[#E8F1FB] text-[#123D78] font-mono text-[11px] font-bold">
                            {item.action_type}
                          </span>
                        </td>
                        <td className="py-3 px-4 font-mono text-[11px] text-[#14243A]">
                          {item.asset_id
                            ? `Asset #${item.asset_id}`
                            : item.work_order_id
                              ? `WO #${item.work_order_id}`
                              : "—"}
                        </td>
                        <td className="py-3 px-4 font-mono text-[11px] text-[#526174]">
                          {item.ip_address || "—"}
                        </td>
                        <td className="py-3 px-4 text-right">
                          <button
                            type="button"
                            onClick={() => setSelectedLog(item)}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[#1769C2] hover:bg-[#E8F1FB] font-bold cursor-pointer"
                          >
                            <Eye className="w-3.5 h-3.5" />
                            <span>Inspect</span>
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      ) : (
        <div className="rounded-2xl border border-[#DCE3EC] bg-white shadow-sm overflow-hidden">
          {loadingQa ? (
            <div className="p-12 text-center text-xs text-[#526174]">
              Loading AI Q&amp;A audit history...
            </div>
          ) : qaLogs.length === 0 ? (
            <div className="p-12 text-center text-xs text-[#526174]">
              No AI Assistant queries logged yet.
            </div>
          ) : (
            <div className="divide-y divide-[#E5EBF3]">
              {qaLogs.map((qa) => (
                <div key={qa.id} className="p-4 space-y-1.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="px-2 py-0.5 rounded bg-[#E8F1FB] text-[#123D78] font-mono text-[10px] font-bold">
                        User #{qa.user_id}
                      </span>
                      <span
                        className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                          qa.is_grounded
                            ? "bg-[#DCFCE7] text-[#15803D]"
                            : "bg-[#FEF3C7] text-[#B45309]"
                        }`}
                      >
                        {qa.is_grounded ? "Grounded" : "Fallback Refusal"} (
                        {(qa.max_similarity * 100).toFixed(0)}%)
                      </span>
                    </div>
                    <span className="text-[11px] font-mono text-[#526174]">
                      {new Date(qa.timestamp).toLocaleString()}
                    </span>
                  </div>
                  <div className="font-bold text-[#14243A]">{qa.query}</div>
                  <p className="text-[11px] text-[#526174] line-clamp-2">
                    {qa.ai_response}
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Read-only Before / After Detail Modal */}
      {selectedLog && (
        <div
          onClick={() => setSelectedLog(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#14243A]/50 backdrop-blur-sm p-4"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            data-testid="audit-detail-modal"
            className="w-full max-w-2xl rounded-3xl border border-[#DCE3EC] bg-white text-[#14243A] shadow-2xl overflow-hidden"
          >
            <div className="px-6 py-4 bg-[#123D78] text-white flex items-center justify-between">
              <div>
                <span className="text-[11px] font-mono text-[#93C5FD]">
                  Audit Record #{selectedLog.id}
                </span>
                <h4 className="text-sm font-extrabold">
                  {selectedLog.action_type}
                </h4>
              </div>
              <button
                type="button"
                onClick={() => setSelectedLog(null)}
                aria-label="Close audit detail"
                className="p-1 rounded-lg hover:bg-white/15 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 space-y-4 text-xs max-h-[80vh] overflow-y-auto">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div className="p-3 rounded-xl bg-[#F3F6FA]">
                  <span className="text-[#526174] block">User ID</span>
                  <span className="font-bold text-[#14243A]">
                    {selectedLog.user_id ?? "—"}
                  </span>
                </div>
                <div className="p-3 rounded-xl bg-[#F3F6FA]">
                  <span className="text-[#526174] block">Asset ID</span>
                  <span className="font-bold text-[#14243A]">
                    {selectedLog.asset_id ?? "—"}
                  </span>
                </div>
                <div className="p-3 rounded-xl bg-[#F3F6FA]">
                  <span className="text-[#526174] block">IP Address</span>
                  <span className="font-mono font-bold text-[#14243A]">
                    {selectedLog.ip_address || "—"}
                  </span>
                </div>
                <div className="p-3 rounded-xl bg-[#F3F6FA]">
                  <span className="text-[#526174] block">Timestamp</span>
                  <span className="font-mono font-bold text-[#14243A]">
                    {new Date(selectedLog.timestamp).toLocaleString()}
                  </span>
                </div>
              </div>

              {selectedLog.details && (
                <div className="p-3 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]">
                  <span className="text-[#526174] font-bold block mb-1">
                    Operation Summary
                  </span>
                  <p className="text-[#14243A] font-medium">
                    {selectedLog.details}
                  </p>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="p-3.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]">
                  <span className="text-[11px] font-bold text-[#B45309] block mb-1.5">
                    Before Values
                  </span>
                  <pre className="text-[11px] font-mono text-[#14243A] whitespace-pre-wrap break-all">
                    {selectedLog.before_values
                      ? JSON.stringify(selectedLog.before_values, null, 2)
                      : "None"}
                  </pre>
                </div>

                <div className="p-3.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]">
                  <span className="text-[11px] font-bold text-[#15803D] block mb-1.5">
                    After Values
                  </span>
                  <pre className="text-[11px] font-mono text-[#14243A] whitespace-pre-wrap break-all">
                    {selectedLog.after_values
                      ? JSON.stringify(selectedLog.after_values, null, 2)
                      : "None"}
                  </pre>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
