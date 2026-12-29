"use client";

import React, { useState, useEffect, useCallback, useMemo } from "react";
import {
  Asset,
  AssetStatus,
  fetchAssets,
  deleteAsset,
} from "../../lib/api/assets";
import { fetchSubstations, SubstationItem } from "../../lib/api/substations";
import {
  acknowledgeLiveAlert,
  acknowledgeTelemetryAlert,
  fetchLatestTelemetry,
  fetchLiveAlerts,
  fetchTelemetryAlerts,
  LiveAlertPayload,
  subscribeAlertWebSocket,
  TelemetryAlert,
  TelemetryReading,
} from "../../lib/api/telemetry";
import { fetchWorkOrders, WorkOrder } from "../../lib/api/work_orders";
import { downloadAssetInspectionBrief } from "../../lib/api/assistant";
import { useDashboard } from "../layout/DashboardContext";
import { AssetFormModal } from "./AssetFormModal";
import {
  RefreshCw,
  AlertTriangle,
  Trash2,
  Eye,
  Pencil,
  SlidersHorizontal,
  ChevronLeft,
  ChevronRight,
  Zap,
  MapPin,
  ShieldAlert,
  LayoutGrid,
  Table as TableIcon,
  Sparkles,
  Gauge,
  Activity,
  X,
  Wrench,
  Calendar,
  Hash,
  Search,
  ArrowUpDown,
  BellRing,
  Compass,
  Download,
  FileText,
  Thermometer,
  CheckCircle2,
  Radio,
} from "lucide-react";

type SortKey =
  | "health_asc"
  | "health_desc"
  | "asset_id_asc"
  | "capacity_desc"
  | "status_priority";

interface AssetUnifiedAlert {
  key: string;
  source: "live" | "telemetry";
  liveRef?: string | number;
  telemetryAlertId?: number;
  assetCode: string;
  ruleCode: string;
  severity: "CRITICAL" | "WARNING" | "INFO";
  title: string;
  metricName?: string | null;
  metricValue?: number | null;
  threshold?: number | null;
  unit?: string | null;
  triggeredAt: string;
}

function normalizeSeverity(raw?: string | null): "CRITICAL" | "WARNING" | "INFO" {
  const up = (raw || "").toUpperCase();
  if (up === "CRITICAL") return "CRITICAL";
  if (up === "WARNING") return "WARNING";
  return "INFO";
}

function statusSortRank(status: AssetStatus): number {
  if (status === "Fault") return 0;
  if (status === "Maintenance") return 1;
  if (status === "Active") return 2;
  return 3;
}

function csvEscape(val: unknown): string {
  const s = val === null || val === undefined ? "" : String(val);
  if (s.includes(",") || s.includes('"') || s.includes("\n")) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
}

function toUnifiedLiveAlert(alert: LiveAlertPayload): AssetUnifiedAlert {
  const ref = alert.alert_uid ?? alert.alert_id ?? alert.event_id;
  return {
    key: `live:${alert.asset_id}:${alert.rule_code}:${ref}`,
    source: "live",
    liveRef: ref,
    assetCode: alert.asset_id,
    ruleCode: alert.rule_code,
    severity: normalizeSeverity(alert.severity),
    title: alert.title,
    metricName: alert.metric_name,
    metricValue: alert.metric_value,
    threshold: alert.threshold,
    unit: alert.unit,
    triggeredAt: alert.triggered_at,
  };
}

function toUnifiedTelemetryAlert(alert: TelemetryAlert): AssetUnifiedAlert {
  return {
    key: `tel:${alert.asset_code}:${alert.rule_code}:${alert.id}`,
    source: "telemetry",
    telemetryAlertId: alert.id,
    assetCode: alert.asset_code,
    ruleCode: alert.rule_code,
    severity: normalizeSeverity(alert.severity),
    title: alert.title,
    metricName: alert.metric_name,
    metricValue: alert.metric_value,
    triggeredAt: alert.triggered_at,
  };
}

export function AssetTable({
  refreshKey = 0,
  onAssetsMutated,
  userRole,
  statusFilter: controlledStatusFilter,
  onStatusFilterChange,
}: {
  refreshKey?: number;
  onAssetsMutated?: () => void;
  userRole?: string | null;
  statusFilter?: string;
  onStatusFilterChange?: (next: string) => void;
}) {
  const {
    searchQuery: globalSearch,
    setSearchQuery,
    selectedSubstationId,
    setSelectedSubstationId,
    openAssistantWithContext,
    requestCreateWorkOrder,
    focusAssetOnGisMap,
  } = useDashboard();

  const canModifyAssets =
    !userRole || ["Admin", "SuperAdmin", "Engineer"].includes(userRole);
  const canDeleteAssets =
    !userRole || ["Admin", "SuperAdmin"].includes(userRole);

  const [assets, setAssets] = useState<Asset[]>([]);
  const [substations, setSubstations] = useState<SubstationItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [limit, setLimit] = useState(25);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<"table" | "cards">("table");
  const [sortBy, setSortBy] = useState<SortKey>("status_priority");

  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [internalStatusFilter, setInternalStatusFilter] = useState<string>("ALL");
  const [typeFilter, setTypeFilter] = useState<string>("ALL");

  const statusFilter =
    controlledStatusFilter !== undefined
      ? controlledStatusFilter
      : internalStatusFilter;

  const updateStatusFilter = (next: string) => {
    if (onStatusFilterChange) {
      onStatusFilterChange(next);
    } else {
      setInternalStatusFilter(next);
    }
    setPage(1);
  };

  const substationFilterValue = selectedSubstationId
    ? String(selectedSubstationId)
    : "ALL";

  const [selectedAsset, setSelectedAsset] = useState<Asset | null>(null);
  const [exportingBriefFmt, setExportingBriefFmt] = useState<"pdf" | "markdown" | null>(null);
  const [briefError, setBriefError] = useState<string | null>(null);
  const [assetWorkOrders, setAssetWorkOrders] = useState<WorkOrder[]>([]);
  const [loadingAssetWOs, setLoadingAssetWOs] = useState(false);
  const [assetTelemetry, setAssetTelemetry] = useState<TelemetryReading | null>(null);
  const [editingAsset, setEditingAsset] = useState<Asset | null>(null);
  const [isDeleting, setIsDeleting] = useState<number | null>(null);

  // Live alerts state (API + real-time WebSocket)
  const [activeAlerts, setActiveAlerts] = useState<AssetUnifiedAlert[]>([]);
  const [wsConnected, setWsConnected] = useState(false);
  const [ackBusyKey, setAckBusyKey] = useState<string | null>(null);
  const inFlightWsAlertsRef = React.useRef<AssetUnifiedAlert[]>([]);
  const inFlightWsAckedKeysRef = React.useRef<Set<string>>(new Set());

  // Fetch linked work orders & live telemetry when an asset is inspected
  useEffect(() => {
    if (!selectedAsset) {
      setAssetWorkOrders([]);
      setAssetTelemetry(null);
      return;
    }
    let active = true;
    setLoadingAssetWOs(true);
    fetchWorkOrders({ equipment_id: selectedAsset.asset_id })
      .then((list) => {
        if (active) setAssetWorkOrders(list);
      })
      .catch(() => {
        if (active) setAssetWorkOrders([]);
      })
      .finally(() => {
        if (active) setLoadingAssetWOs(false);
      });
    fetchLatestTelemetry({ asset_code: selectedAsset.asset_id, limit: 1 })
      .then((items) => {
        if (active) setAssetTelemetry(items[0] ?? null);
      })
      .catch(() => {
        if (active) setAssetTelemetry(null);
      });
    return () => {
      active = false;
    };
  }, [selectedAsset]);

  // Reset pagination when global substation changes
  useEffect(() => {
    setPage(1);
  }, [selectedSubstationId, statusFilter]);

  useEffect(() => {
    fetchSubstations()
      .then((list) => setSubstations(list))
      .catch(() => {});
  }, []);

  // Load initial active alerts and listen to WebSocket alert events
  const loadAlerts = useCallback(async () => {
    inFlightWsAlertsRef.current = [];
    inFlightWsAckedKeysRef.current.clear();

    const [liveRes, telRes] = await Promise.allSettled([
      fetchLiveAlerts({
        substation_id: selectedSubstationId,
        include_acknowledged: false,
        limit: 100,
      }),
      fetchTelemetryAlerts({
        substation_id: selectedSubstationId,
        include_acknowledged: false,
        limit: 100,
      }),
    ]);

    const dedup = new Map<string, AssetUnifiedAlert>();
    if (liveRes.status === "fulfilled") {
      for (const a of liveRes.value) {
        if (a.acknowledged || a.status === "ACKNOWLEDGED" || a.status === "RESOLVED") {
          continue;
        }
        const u = toUnifiedLiveAlert(a);
        const k = `${u.assetCode}:${u.ruleCode}`;
        if (!inFlightWsAckedKeysRef.current.has(k)) {
          dedup.set(k, u);
        }
      }
    }
    if (telRes.status === "fulfilled") {
      for (const a of telRes.value) {
        if (a.acknowledged) continue;
        const u = toUnifiedTelemetryAlert(a);
        const k = `${u.assetCode}:${u.ruleCode}`;
        if (!dedup.has(k) && !inFlightWsAckedKeysRef.current.has(k)) {
          dedup.set(k, u);
        }
      }
    }
    // Preserve any real-time WebSocket alerts that arrived while HTTP fetch was in flight
    for (const wsAlert of inFlightWsAlertsRef.current) {
      const k = `${wsAlert.assetCode}:${wsAlert.ruleCode}`;
      if (!inFlightWsAckedKeysRef.current.has(k)) {
        dedup.set(k, wsAlert);
      }
    }
    setActiveAlerts(Array.from(dedup.values()));
  }, [selectedSubstationId]);

  useEffect(() => {
    void loadAlerts();
  }, [loadAlerts, refreshKey]);

  useEffect(() => {
    const unsubscribe = subscribeAlertWebSocket(
      (payload) => {
        if (
          selectedSubstationId !== undefined &&
          payload.substation_id !== undefined &&
          payload.substation_id !== null &&
          payload.substation_id !== selectedSubstationId
        ) {
          return;
        }
        const dedupKey = `${payload.asset_id}:${payload.rule_code}`;
        if (
          payload.event_type === "ALERT_ACKNOWLEDGED" ||
          payload.acknowledged ||
          payload.status === "ACKNOWLEDGED" ||
          payload.status === "RESOLVED"
        ) {
          inFlightWsAckedKeysRef.current.add(dedupKey);
          setActiveAlerts((prev) =>
            prev.filter(
              (a) =>
                !(
                  a.assetCode === payload.asset_id &&
                  a.ruleCode === payload.rule_code
                ) &&
                String(a.liveRef ?? "") !==
                  String(payload.alert_uid ?? payload.alert_id ?? "")
            )
          );
          return;
        }
        const incoming = toUnifiedLiveAlert(payload);
        inFlightWsAckedKeysRef.current.delete(dedupKey);
        inFlightWsAlertsRef.current.push(incoming);
        setActiveAlerts((prev) => [
          incoming,
          ...prev.filter(
            (a) =>
              !(
                a.assetCode === incoming.assetCode &&
                a.ruleCode === incoming.ruleCode
              )
          ),
        ]);
      },
      (connected) => setWsConnected(connected)
    );
    return unsubscribe;
  }, [selectedSubstationId]);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(globalSearch);
      setPage(1);
    }, 250);
    return () => clearTimeout(timer);
  }, [globalSearch]);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchAssets({
        page,
        limit,
        search: debouncedSearch,
        status: statusFilter !== "ALL" ? statusFilter : undefined,
        asset_type: typeFilter !== "ALL" ? typeFilter : undefined,
        substation_id: selectedSubstationId,
      });
      setAssets(res.items);
      setTotal(res.total);
    } catch (err) {
      console.error("Failed to fetch assets", err);
      setError(
        err instanceof Error ? err.message : "Failed to load asset inventory."
      );
    } finally {
      setLoading(false);
    }
  }, [page, limit, debouncedSearch, statusFilter, typeFilter, selectedSubstationId]);

  useEffect(() => {
    loadData();
  }, [loadData, refreshKey]);

  const alertsByAssetCode = useMemo(() => {
    const map: Record<string, AssetUnifiedAlert[]> = {};
    for (const alert of activeAlerts) {
      if (!map[alert.assetCode]) map[alert.assetCode] = [];
      map[alert.assetCode].push(alert);
    }
    return map;
  }, [activeAlerts]);

  const sortedAssets = useMemo(() => {
    const list = [...assets];
    list.sort((a, b) => {
      switch (sortBy) {
        case "health_asc":
          return a.health_score - b.health_score;
        case "health_desc":
          return b.health_score - a.health_score;
        case "asset_id_asc":
          return a.asset_id.localeCompare(b.asset_id);
        case "capacity_desc":
          return (b.capacity_kva ?? -1) - (a.capacity_kva ?? -1);
        case "status_priority":
        default: {
          const alertDiff =
            (alertsByAssetCode[b.asset_id]?.length ?? 0) -
            (alertsByAssetCode[a.asset_id]?.length ?? 0);
          if (alertDiff !== 0) return alertDiff;
          const rankDiff = statusSortRank(a.status) - statusSortRank(b.status);
          if (rankDiff !== 0) return rankDiff;
          return a.health_score - b.health_score;
        }
      }
    });
    return list;
  }, [assets, sortBy, alertsByAssetCode]);

  const handleDelete = async (id: number) => {
    if (
      !window.confirm(
        "Are you sure you want to decommission and remove this electrical asset?"
      )
    ) {
      return;
    }
    setIsDeleting(id);
    try {
      await deleteAsset(id);
      setAssets((prev) => prev.filter((a) => a.id !== id));
      setTotal((prev) => Math.max(0, prev - 1));
      if (selectedAsset?.id === id) setSelectedAsset(null);
      onAssetsMutated?.();
    } catch (err) {
      console.error("Failed to delete asset", err);
      setError(err instanceof Error ? err.message : "Failed to delete asset.");
    } finally {
      setIsDeleting(null);
    }
  };

  const handleAcknowledgeAlert = async (alert: AssetUnifiedAlert) => {
    setAckBusyKey(alert.key);
    try {
      if (alert.source === "live" && alert.liveRef !== undefined) {
        await acknowledgeLiveAlert(alert.liveRef);
      } else if (alert.telemetryAlertId !== undefined) {
        await acknowledgeTelemetryAlert(alert.telemetryAlertId);
      }
      setActiveAlerts((prev) => prev.filter((a) => a.key !== alert.key));
    } catch {
      // keep alert visible if backend rejected acknowledge
    } finally {
      setAckBusyKey(null);
    }
  };

  const handleExportCsv = () => {
    const headers = [
      "asset_id",
      "name",
      "asset_type",
      "manufacturer",
      "model_number",
      "serial_number",
      "status",
      "health_score",
      "capacity_kva",
      "voltage_rating_kv",
      "substation",
      "latitude",
      "longitude",
      "active_alerts",
    ];
    const rows = sortedAssets.map((a) => [
      a.asset_id,
      a.name,
      a.asset_type,
      a.manufacturer,
      a.model_number ?? "",
      a.serial_number ?? "",
      a.status,
      a.health_score,
      a.capacity_kva ?? "",
      a.voltage_rating_kv ?? "",
      a.substation?.name ?? `Substation #${a.substation_id}`,
      a.location?.latitude ?? "",
      a.location?.longitude ?? "",
      alertsByAssetCode[a.asset_id]?.length ?? 0,
    ]);
    const csvContent = [
      headers.join(","),
      ...rows.map((r) => r.map(csvEscape).join(",")),
    ].join("\n");

    const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "gridguard-equipment-inventory.csv";
    link.click();
    URL.revokeObjectURL(url);
  };

  const renderStatusBadge = (status: AssetStatus) => {
    switch (status) {
      case "Active":
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-[#E8F5E9] text-[#2E7D32] border border-[#A5D6A7] whitespace-nowrap">
            <span className="w-1.5 h-1.5 rounded-full bg-[#2E7D32]" />
            Active
          </span>
        );
      case "Maintenance":
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-[#FFF8E1] text-[#E65100] border border-[#FFCC80] whitespace-nowrap">
            <span className="w-1.5 h-1.5 rounded-full bg-[#E65100]" />
            Maintenance
          </span>
        );
      case "Fault":
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-[#FFEBEE] text-[#C62828] border border-[#EF9A9A] whitespace-nowrap">
            <span className="w-1.5 h-1.5 rounded-full bg-[#C62828] animate-pulse" />
            Fault
          </span>
        );
      case "Decommissioned":
      default:
        return (
          <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-[#F1F5F9] text-[#475569] border border-[#CBD5E1] whitespace-nowrap">
            Decommissioned
          </span>
        );
    }
  };

  const renderCategoryBadge = (assetType: string) => {
    const colorClass =
      assetType === "Transformer"
        ? "bg-[#E3F2FD] text-[#1565C0] border-[#BBDEFB]"
        : assetType === "Switch"
          ? "bg-[#FFF3E0] text-[#E65100] border-[#FFE0B2]"
          : assetType === "Cable"
            ? "bg-[#EDE7F6] text-[#4527A0] border-[#D1C4E9]"
            : assetType === "Meter"
              ? "bg-[#E0F2F1] text-[#00695C] border-[#B2DFDB]"
              : "bg-[#F1F5F9] text-[#334155] border-[#CBD5E1]";

    return (
      <span
        className={`inline-flex items-center px-2 py-0.5 rounded-lg text-[10px] font-bold uppercase tracking-wider border whitespace-nowrap ${colorClass}`}
      >
        {assetType}
      </span>
    );
  };

  const resolveLocationLabel = (asset: Asset): string => {
    if (asset.location?.name) return asset.location.name;
    if (asset.location) {
      return `${asset.location.latitude.toFixed(3)}°N, ${asset.location.longitude.toFixed(3)}°E`;
    }
    if (asset.substation?.name) return asset.substation.name;
    const matchedSub = substations.find((s) => s.id === asset.substation_id);
    return matchedSub ? matchedSub.name : `Substation #${asset.substation_id}`;
  };

  const totalPages = Math.ceil(total / limit) || 1;

  const filterTabs = [
    { label: "All Equipment", value: "ALL" },
    { label: "Active", value: "Active" },
    { label: "Maintenance", value: "Maintenance" },
    { label: "Faults", value: "Fault" },
  ];

  const selectedAssetAlerts = selectedAsset
    ? alertsByAssetCode[selectedAsset.asset_id] ?? []
    : [];

  return (
    <div
      data-testid="asset-inventory-panel"
      className="rounded-3xl border border-[#E2EAF2] bg-white text-[#14243A] overflow-hidden shadow-[0_2px_14px_-2px_rgba(13,27,42,0.06)]"
    >
      {/* Clean Light Enterprise Header */}
      <div className="px-5 py-4 border-b border-[#EEF3FA] bg-[#F8FAFC] flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <div>
            <h3 className="text-base sm:text-lg font-extrabold text-[#0D1B2A] leading-tight">
              Substation Equipment Registry
            </h3>
            <p className="text-xs text-[#546E7A] mt-0.5">
              <strong className="font-mono text-[#1565C0]">{total}</strong> monitored
              assets synced with PostGIS &amp; SCADA telemetry
            </p>
          </div>
          <span
            className={`inline-flex items-center gap-1.5 text-[10px] font-bold px-2.5 py-1 rounded-full border ${
              wsConnected
                ? "bg-[#E8F5E9] text-[#2E7D32] border-[#A5D6A7]"
                : "bg-white text-[#546E7A] border-[#DCE3EC]"
            }`}
          >
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                wsConnected ? "bg-[#2E7D32] animate-pulse" : "bg-[#94A3B8]"
              }`}
            />
            {wsConnected ? "Live Alerts WS" : "Registry Synced"}
          </span>
          {activeAlerts.length > 0 && (
            <span className="inline-flex items-center gap-1 text-[10px] font-extrabold px-2.5 py-1 rounded-full bg-[#FEF2F2] text-[#DC2626] border border-[#FCA5A5]">
              <BellRing className="w-3 h-3" />
              {activeAlerts.length} Active Alert{activeAlerts.length > 1 ? "s" : ""}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Export Filtered CSV */}
          {userRole !== "Technician" && (
            <button
              type="button"
              data-testid="export-inventory-csv-btn"
              onClick={handleExportCsv}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold border border-[#DCE3EC] bg-white text-[#14243A] hover:border-[#1565C0] hover:text-[#1565C0] transition cursor-pointer"
              title="Export filtered equipment table as CSV"
            >
              <Download className="w-3.5 h-3.5 text-[#546E7A]" />
              <span>Export CSV</span>
            </button>
          )}

          {/* Table / Cards Switcher */}
          <div className="flex items-center bg-[#EEF3FA] p-1 rounded-xl border border-[#DCE3EC]">
            <button
              type="button"
              onClick={() => setViewMode("table")}
              className={`flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-bold transition cursor-pointer ${
                viewMode === "table"
                  ? "bg-[#1565C0] text-white shadow-sm"
                  : "text-[#546E7A] hover:text-[#0D1B2A]"
              }`}
            >
              <TableIcon className="w-3.5 h-3.5" />
              <span>Table</span>
            </button>
            <button
              type="button"
              onClick={() => setViewMode("cards")}
              className={`flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-bold transition cursor-pointer ${
                viewMode === "cards"
                  ? "bg-[#1565C0] text-white shadow-sm"
                  : "text-[#546E7A] hover:text-[#0D1B2A]"
              }`}
            >
              <LayoutGrid className="w-3.5 h-3.5" />
              <span>Cards</span>
            </button>
          </div>

          <button
            type="button"
            onClick={() => {
              void loadData();
              void loadAlerts();
            }}
            disabled={loading}
            className="p-2 rounded-xl border border-[#DCE3EC] bg-white text-[#546E7A] hover:border-[#1565C0] hover:text-[#1565C0] transition cursor-pointer"
            title="Reload inventory"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="mx-5 mt-4 p-3.5 rounded-2xl border border-[#FCA5A5] bg-[#FEF2F2] text-[#B91C1C] text-xs font-semibold flex items-start gap-2.5">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          <span>{error}</span>
        </div>
      )}

      {/* Search + Status Pills + Type / Synced Substation / Sort Controls */}
      <div className="px-5 pt-4 pb-3 space-y-3 border-b border-[#EEF3FA]">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
          {/* Inline Search Input synced with DashboardContext */}
          <div className="relative flex-1 max-w-md">
            <Search className="w-4 h-4 text-[#64748B] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              value={globalSearch}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search by Asset ID, name, manufacturer, model..."
              aria-label="Search equipment inventory"
              className="w-full pl-9 pr-8 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] focus:bg-white focus:border-[#1565C0] focus:outline-none text-xs text-[#0D1B2A] placeholder:text-[#64748B] transition"
            />
            {globalSearch && (
              <button
                type="button"
                aria-label="Clear search"
                onClick={() => setSearchQuery("")}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[#64748B] hover:text-[#0D1B2A] cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>

          {/* Status Filter Pills */}
          <div className="flex flex-wrap items-center gap-1.5">
            {filterTabs.map((tab) => {
              const isActive = statusFilter === tab.value;
              return (
                <button
                  key={tab.value}
                  type="button"
                  onClick={() => updateStatusFilter(tab.value)}
                  className={`px-3 py-1.5 rounded-xl text-xs font-bold transition border cursor-pointer ${
                    isActive
                      ? tab.value === "Fault"
                        ? "bg-[#C62828] text-white border-[#C62828]"
                        : tab.value === "Maintenance"
                          ? "bg-[#E65100] text-white border-[#E65100]"
                          : tab.value === "Active"
                            ? "bg-[#2E7D32] text-white border-[#2E7D32]"
                            : "bg-[#1565C0] text-white border-[#1565C0]"
                      : "bg-white text-[#526174] border-[#DCE3EC] hover:border-[#1565C0] hover:text-[#1565C0]"
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex flex-wrap items-center gap-2">
            {/* Asset Type Select */}
            <div className="flex items-center gap-1.5 text-xs border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl px-3 py-1.5">
              <Zap className="w-3.5 h-3.5 text-[#1565C0] shrink-0" />
              <span className="text-[#546E7A] text-[11px] font-semibold">Type:</span>
              <select
                value={typeFilter}
                onChange={(e) => {
                  setTypeFilter(e.target.value);
                  setPage(1);
                }}
                aria-label="Filter assets by type"
                className="bg-transparent font-bold focus:outline-none cursor-pointer text-xs text-[#0D1B2A]"
              >
                <option value="ALL">All Types</option>
                <option value="Transformer">Transformer</option>
                <option value="Switch">Switch</option>
                <option value="Cable">Cable</option>
                <option value="Meter">Meter</option>
                <option value="Pole">Pole</option>
              </select>
            </div>

            {/* Synced Substation Selector (updates DashboardContext + URL + KPIs!) */}
            <div className="flex items-center gap-1.5 text-xs border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl px-3 py-1.5">
              <SlidersHorizontal className="w-3.5 h-3.5 text-[#1565C0] shrink-0" />
              <span className="text-[#546E7A] text-[11px] font-semibold">Substation:</span>
              <select
                value={substationFilterValue}
                onChange={(e) => {
                  const val = e.target.value;
                  setSelectedSubstationId(val === "ALL" ? undefined : Number(val));
                  setPage(1);
                }}
                aria-label="Filter assets by substation"
                className="bg-transparent font-bold focus:outline-none cursor-pointer text-xs text-[#0D1B2A]"
              >
                <option value="ALL">All Substations</option>
                {substations.length > 0 ? (
                  substations.map((s) => (
                    <option key={s.id} value={String(s.id)}>
                      {s.name} ({s.voltage_level_kv}kV)
                    </option>
                  ))
                ) : (
                  <>
                    <option value="1">Cairo North (220kV)</option>
                    <option value="2">Alexandria (132kV)</option>
                  </>
                )}
              </select>
            </div>
          </div>

          {/* Sort Selector */}
          <div className="flex items-center gap-1.5 text-xs border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl px-3 py-1.5">
            <ArrowUpDown className="w-3.5 h-3.5 text-[#1565C0] shrink-0" />
            <span className="text-[#546E7A] text-[11px] font-semibold">Sort:</span>
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as SortKey)}
              aria-label="Sort equipment"
              className="bg-transparent font-bold focus:outline-none cursor-pointer text-xs text-[#0D1B2A]"
            >
              <option value="status_priority">Priority (Alerts &amp; Faults First)</option>
              <option value="health_asc">Health Score (Lowest First)</option>
              <option value="health_desc">Health Score (Highest First)</option>
              <option value="capacity_desc">Capacity kVA (Highest First)</option>
              <option value="asset_id_asc">Asset ID (A–Z)</option>
            </select>
          </div>
        </div>
      </div>

      {/* Main Content: Default Table View OR Light Card Grid */}
      <div className="p-5">
        {loading && sortedAssets.length === 0 ? (
          <div className="py-16 text-center text-[#546E7A]">
            <RefreshCw className="w-7 h-7 animate-spin mx-auto mb-2.5 text-[#1565C0]" />
            <span className="font-semibold text-[#14243A] text-xs">
              Synchronizing asset registry...
            </span>
          </div>
        ) : sortedAssets.length === 0 ? (
          <div className="py-16 text-center text-[#546E7A] text-xs space-y-2">
            <ShieldAlert className="w-8 h-8 mx-auto text-[#94A3B8]" />
            <p className="font-semibold text-[#14243A]">
              No electrical assets match your current filters.
            </p>
            {(globalSearch || statusFilter !== "ALL" || typeFilter !== "ALL") && (
              <button
                type="button"
                onClick={() => {
                  setSearchQuery("");
                  updateStatusFilter("ALL");
                  setTypeFilter("ALL");
                }}
                className="px-3.5 py-1.5 rounded-xl bg-[#E3F2FD] text-[#0D47A1] hover:bg-[#1565C0] hover:text-white font-bold text-xs transition cursor-pointer"
              >
                Reset Filters
              </button>
            )}
          </div>
        ) : viewMode === "table" ? (
          <div className="overflow-x-auto rounded-2xl border border-[#E2EAF2] bg-white">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-[#E2EAF2] bg-[#F8FAFC] text-[#546E7A] text-[11px] font-bold uppercase tracking-wider">
                  <th className="py-3.5 px-4 whitespace-nowrap">
                    <button
                      type="button"
                      onClick={() => setSortBy("asset_id_asc")}
                      className="inline-flex items-center gap-1 hover:text-[#1565C0] cursor-pointer"
                    >
                      Asset ID
                    </button>
                  </th>
                  <th className="py-3.5 px-4 whitespace-nowrap">Equipment</th>
                  <th className="py-3.5 px-3 whitespace-nowrap hidden md:table-cell">Category</th>
                  <th className="py-3.5 px-3 whitespace-nowrap hidden lg:table-cell">
                    <button
                      type="button"
                      onClick={() => setSortBy("capacity_desc")}
                      className="inline-flex items-center gap-1 hover:text-[#1565C0] cursor-pointer"
                    >
                      Rating
                    </button>
                  </th>
                  <th className="py-3.5 px-3 whitespace-nowrap">
                    <button
                      type="button"
                      onClick={() =>
                        setSortBy((prev) =>
                          prev === "health_asc" ? "health_desc" : "health_asc"
                        )
                      }
                      className="inline-flex items-center gap-1 hover:text-[#1565C0] cursor-pointer"
                    >
                      Health
                      <ArrowUpDown className="w-3 h-3" />
                    </button>
                  </th>
                  <th className="py-3.5 px-3 whitespace-nowrap">Status / Alerts</th>
                  <th className="py-3.5 px-4 text-right whitespace-nowrap">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#EEF3FA] text-xs">
                {sortedAssets.map((asset) => {
                  const rowAlerts = alertsByAssetCode[asset.asset_id] ?? [];
                  const isSelected = selectedAsset?.id === asset.id;
                  return (
                    <tr
                      key={asset.id}
                      onClick={() => setSelectedAsset(asset)}
                      className={`transition cursor-pointer ${
                        isSelected
                          ? "bg-[#E3F2FD]/65"
                          : "hover:bg-[#F4F7FC]"
                      }`}
                    >
                      <td className="py-3.5 px-4 font-mono font-bold text-[#0D47A1] whitespace-nowrap">
                        {asset.asset_id}
                      </td>
                      <td className="py-3.5 px-4 max-w-[240px]">
                        <div className="font-bold text-[#0D1B2A] truncate">
                          {asset.name}
                        </div>
                        <div className="text-[11px] text-[#546E7A] truncate flex items-center gap-1.5">
                          <span>{asset.manufacturer}</span>
                          {asset.model_number && (
                            <span className="font-mono text-[10px] text-[#64748B]">
                              · {asset.model_number}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="py-3.5 px-3 hidden md:table-cell whitespace-nowrap">
                        {renderCategoryBadge(asset.asset_type)}
                      </td>
                      <td className="py-3.5 px-3 hidden lg:table-cell whitespace-nowrap font-mono text-[11px] text-[#334155]">
                        {asset.voltage_rating_kv != null
                          ? `${asset.voltage_rating_kv} kV`
                          : "—"}
                        {asset.capacity_kva
                          ? ` · ${asset.capacity_kva.toLocaleString()} kVA`
                          : ""}
                      </td>
                      <td className="py-3.5 px-3 whitespace-nowrap">
                        <div className="flex items-center gap-2">
                          <div className="w-14 h-2 rounded-full bg-[#EEF3FA] overflow-hidden">
                            <div
                              className={`h-full rounded-full ${
                                asset.health_score >= 80
                                  ? "bg-[#2E7D32]"
                                  : asset.health_score >= 55
                                    ? "bg-[#F57C00]"
                                    : "bg-[#D32F2F]"
                              }`}
                              style={{
                                width: `${Math.min(100, Math.max(0, asset.health_score))}%`,
                              }}
                            />
                          </div>
                          <span className="font-mono font-bold text-[#0D1B2A]">
                            {asset.health_score.toFixed(0)}%
                          </span>
                        </div>
                      </td>
                      <td className="py-3.5 px-3 whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          {renderStatusBadge(asset.status)}
                          {rowAlerts.length > 0 && (
                            <span
                              data-testid={`asset-alert-badge-${asset.asset_id}`}
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-[#DC2626] text-white"
                            >
                              <BellRing className="w-2.5 h-2.5 animate-pulse" />
                              {rowAlerts.length}
                            </span>
                          )}
                        </div>
                      </td>
                      <td
                        className="py-3.5 px-4 text-right whitespace-nowrap"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className="inline-flex items-center gap-1">
                          {asset.location && (
                            <button
                              type="button"
                              onClick={() => focusAssetOnGisMap(asset.asset_id)}
                              title="View on GIS Map"
                              aria-label={`Locate ${asset.asset_id} on GIS map`}
                              className="p-1.5 rounded-lg text-[#546E7A] hover:text-[#1565C0] hover:bg-[#E3F2FD] transition cursor-pointer"
                            >
                              <Compass className="w-4 h-4" />
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => setSelectedAsset(asset)}
                            title="Inspect Details"
                            className="p-1.5 rounded-lg text-[#546E7A] hover:text-[#1565C0] hover:bg-[#E3F2FD] transition cursor-pointer"
                          >
                            <Eye className="w-4 h-4" />
                          </button>
                          {canModifyAssets && (
                            <button
                              type="button"
                              onClick={() => setEditingAsset(asset)}
                              aria-label={`Edit ${asset.asset_id}`}
                              title="Edit Equipment"
                              className="p-1.5 rounded-lg text-[#546E7A] hover:text-[#2E7D32] hover:bg-[#E8F5E9] transition cursor-pointer"
                            >
                              <Pencil className="w-4 h-4" />
                            </button>
                          )}
                          {canDeleteAssets && (
                            <button
                              type="button"
                              onClick={() => handleDelete(asset.id)}
                              disabled={isDeleting === asset.id}
                              aria-label={`Delete ${asset.asset_id}`}
                              title="Decommission Equipment"
                              className="p-1.5 rounded-lg text-[#546E7A] hover:text-[#C62828] hover:bg-[#FFEBEE] transition cursor-pointer disabled:opacity-40"
                            >
                              <Trash2 className="w-4 h-4" />
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {sortedAssets.map((asset) => {
              const rowAlerts = alertsByAssetCode[asset.asset_id] ?? [];
              const isSelected = selectedAsset?.id === asset.id;
              return (
                <div
                  key={asset.id}
                  onClick={() => setSelectedAsset(asset)}
                  className={`group rounded-2xl border p-5 space-y-3 cursor-pointer transition-all ${
                    isSelected
                      ? "border-[#1565C0] bg-[#F4F9FF] shadow-md"
                      : "border-[#E2EAF2] bg-white hover:border-[#1565C0]/60 hover:shadow-sm"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      {renderStatusBadge(asset.status)}
                      {renderCategoryBadge(asset.asset_type)}
                      {rowAlerts.length > 0 && (
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-[#DC2626] text-white">
                          <BellRing className="w-2.5 h-2.5 animate-pulse" />
                          {rowAlerts.length}
                        </span>
                      )}
                    </div>
                    <span className="font-mono text-xs font-extrabold text-[#0D47A1] shrink-0">
                      {asset.asset_id}
                    </span>
                  </div>

                  <div>
                    <h4 className="text-[15px] font-bold text-[#0D1B2A] group-hover:text-[#1565C0] transition-colors leading-snug">
                      {asset.name}
                    </h4>
                    <p className="text-xs text-[#546E7A] mt-1">
                      {asset.manufacturer}
                      {asset.voltage_rating_kv != null
                        ? ` · ${asset.voltage_rating_kv} kV`
                        : ""}
                      {asset.capacity_kva
                        ? ` · ${asset.capacity_kva.toLocaleString()} kVA`
                        : ""}
                      {` · ${asset.health_score.toFixed(0)}% Health`}
                    </p>
                  </div>

                  <div className="w-full h-2 rounded-full bg-[#EEF3FA] overflow-hidden">
                    <div
                      className={`h-full rounded-full transition-all duration-500 ${
                        asset.health_score >= 80
                          ? "bg-[#2E7D32]"
                          : asset.health_score >= 55
                            ? "bg-[#F57C00]"
                            : "bg-[#D32F2F]"
                      }`}
                      style={{
                        width: `${Math.min(100, Math.max(0, asset.health_score))}%`,
                      }}
                    />
                  </div>

                  <div className="flex items-center justify-between gap-2 pt-1 text-xs">
                    <div className="flex items-center gap-1.5 text-[#526174] min-w-0">
                      <MapPin className="w-3.5 h-3.5 text-[#1565C0] shrink-0" />
                      <span className="truncate">{resolveLocationLabel(asset)}</span>
                    </div>

                    <div
                      className="flex items-center gap-1 shrink-0"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {asset.location && (
                        <button
                          type="button"
                          onClick={() => focusAssetOnGisMap(asset.asset_id)}
                          title="View on GIS Map"
                          className="p-1.5 rounded-lg text-[#546E7A] hover:text-[#1565C0] hover:bg-[#E3F2FD] transition cursor-pointer"
                        >
                          <Compass className="w-4 h-4" />
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => setSelectedAsset(asset)}
                        className="p-1.5 rounded-lg text-[#546E7A] hover:text-[#1565C0] hover:bg-[#E3F2FD] transition cursor-pointer"
                        title="Inspect Details"
                      >
                        <Eye className="w-4 h-4" />
                      </button>
                      {canModifyAssets && (
                        <button
                          type="button"
                          onClick={() => setEditingAsset(asset)}
                          aria-label={`Edit ${asset.asset_id}`}
                          className="p-1.5 rounded-lg text-[#546E7A] hover:text-[#2E7D32] hover:bg-[#E8F5E9] transition cursor-pointer"
                          title="Edit Equipment"
                        >
                          <Pencil className="w-4 h-4" />
                        </button>
                      )}
                      {canDeleteAssets && (
                        <button
                          type="button"
                          onClick={() => handleDelete(asset.id)}
                          disabled={isDeleting === asset.id}
                          aria-label={`Delete ${asset.asset_id}`}
                          className="p-1.5 rounded-lg text-[#546E7A] hover:text-[#C62828] hover:bg-[#FFEBEE] transition cursor-pointer"
                          title="Decommission Equipment"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Pagination Footer */}
      <div className="border-t border-[#EEF3FA] bg-[#F8FAFC] px-5 py-3.5 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-[#546E7A]">
        <div>
          Showing{" "}
          <strong className="text-[#0D1B2A]">
            {sortedAssets.length > 0 ? (page - 1) * limit + 1 : 0}
          </strong>
          –
          <strong className="text-[#0D1B2A]">
            {Math.min(page * limit, total)}
          </strong>{" "}
          of <strong className="text-[#1565C0]">{total}</strong> assets
        </div>

        <div className="flex items-center gap-3">
          <select
            value={limit}
            onChange={(e) => {
              setLimit(parseInt(e.target.value));
              setPage(1);
            }}
            aria-label="Items per page"
            className="rounded-xl px-2.5 py-1 font-bold text-xs border border-[#DCE3EC] bg-white text-[#0D1B2A] focus:outline-none"
          >
            <option value="10">10 / page</option>
            <option value="25">25 / page</option>
            <option value="50">50 / page</option>
            <option value="100">100 / page</option>
          </select>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1 || loading}
              className="p-1.5 border border-[#DCE3EC] bg-white text-[#14243A] hover:border-[#1565C0] rounded-xl disabled:opacity-40 transition cursor-pointer"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
            <span className="px-2 font-mono font-bold text-[#0D1B2A]">
              {page} / {totalPages}
            </span>
            <button
              type="button"
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages || loading}
              className="p-1.5 border border-[#DCE3EC] bg-white text-[#14243A] hover:border-[#1565C0] rounded-xl disabled:opacity-40 transition cursor-pointer"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      </div>

      {/* Right-Side Slide-Over Light Enterprise Inspector Drawer */}
      {selectedAsset && (
        <>
          <div
            onClick={() => setSelectedAsset(null)}
            className="fixed inset-0 z-40 bg-[#0D1B2A]/35 backdrop-blur-[1px]"
          />
          <aside
            data-testid="inventory-inspector-drawer"
            className="fixed top-0 right-0 bottom-0 z-50 w-full max-w-md bg-white border-l border-[#DCE3EC] shadow-2xl flex flex-col overflow-hidden"
          >
            {/* Drawer Header */}
            <div className="px-5 py-4 bg-[#123D78] text-white flex items-center justify-between gap-2 shrink-0">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="font-mono text-sm font-extrabold text-[#93C5FD]">
                    {selectedAsset.asset_id}
                  </span>
                  {renderStatusBadge(selectedAsset.status)}
                </div>
                <h3 className="text-sm font-bold text-white truncate mt-1">
                  {selectedAsset.name}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setSelectedAsset(null)}
                className="p-1.5 rounded-xl hover:bg-white/15 transition cursor-pointer shrink-0"
                aria-label="Close"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Scrollable Body */}
            <div className="p-5 space-y-4 overflow-y-auto flex-1">
              {/* Overview Badges */}
              <div className="flex flex-wrap items-center justify-between gap-2 p-3.5 rounded-2xl bg-[#F8FAFC] border border-[#E2EAF2]">
                <div>
                  <span className="text-[11px] text-[#546E7A] font-semibold block">
                    Manufacturer &amp; Category
                  </span>
                  <span className="text-sm font-extrabold text-[#0D1B2A]">
                    {selectedAsset.manufacturer}
                  </span>
                </div>
                {renderCategoryBadge(selectedAsset.asset_type)}
              </div>

              {/* Technical Specifications */}
              <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-white space-y-2.5 text-xs">
                <div className="font-extrabold text-[#0D1B2A] text-xs uppercase tracking-wider pb-1 border-b border-[#EEF3FA]">
                  Technical Specifications
                </div>

                <div className="flex items-center justify-between gap-3">
                  <span className="text-[#546E7A]">Substation / Zone</span>
                  <span className="font-bold text-[#0D1B2A] text-right">
                    {selectedAsset.substation
                      ? `${selectedAsset.substation.name} (${selectedAsset.substation.code})`
                      : resolveLocationLabel(selectedAsset)}
                  </span>
                </div>

                {selectedAsset.feeder && (
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-[#546E7A]">Feeder</span>
                    <span className="font-mono font-bold text-[#1565C0]">
                      {selectedAsset.feeder.name} ({selectedAsset.feeder.code})
                    </span>
                  </div>
                )}

                {selectedAsset.model_number && (
                  <div className="flex items-center justify-between gap-3">
                    <span className="flex items-center gap-1.5 text-[#546E7A]">
                      <Hash className="w-3.5 h-3.5 text-[#1565C0]" />
                      Model Number
                    </span>
                    <span className="font-mono font-bold text-[#0D1B2A]">
                      {selectedAsset.model_number}
                    </span>
                  </div>
                )}

                {selectedAsset.serial_number && (
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-[#546E7A]">Serial Number</span>
                    <span className="font-mono font-semibold text-[#334155]">
                      {selectedAsset.serial_number}
                    </span>
                  </div>
                )}

                <div className="flex items-center justify-between gap-3">
                  <span className="flex items-center gap-1.5 text-[#546E7A]">
                    <Zap className="w-3.5 h-3.5 text-[#1565C0]" />
                    Voltage Rating
                  </span>
                  <span className="font-mono font-bold text-[#0D1B2A]">
                    {selectedAsset.voltage_rating_kv !== undefined &&
                    selectedAsset.voltage_rating_kv !== null
                      ? `${selectedAsset.voltage_rating_kv} kV`
                      : "—"}
                  </span>
                </div>

                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 text-[#546E7A]">
                    <Gauge className="w-3.5 h-3.5 text-[#1565C0]" />
                    Rated Capacity
                  </span>
                  <span className="font-mono font-bold text-[#0D1B2A]">
                    {selectedAsset.capacity_kva
                      ? `${selectedAsset.capacity_kva.toLocaleString()} kVA`
                      : "—"}
                  </span>
                </div>

                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 text-[#546E7A]">
                    <Activity className="w-3.5 h-3.5 text-[#1565C0]" />
                    Health Score
                  </span>
                  <span
                    className={`font-mono font-extrabold ${
                      selectedAsset.health_score >= 80
                        ? "text-[#2E7D32]"
                        : selectedAsset.health_score >= 55
                          ? "text-[#E65100]"
                          : "text-[#C62828]"
                    }`}
                  >
                    {selectedAsset.health_score.toFixed(0)}%
                  </span>
                </div>

                {selectedAsset.installation_date && (
                  <div className="flex items-center justify-between gap-3">
                    <span className="flex items-center gap-1.5 text-[#546E7A]">
                      <Calendar className="w-3.5 h-3.5 text-[#1565C0]" />
                      Commissioned
                    </span>
                    <span className="font-mono text-[#334155]">
                      {new Date(selectedAsset.installation_date).toLocaleDateString()}
                    </span>
                  </div>
                )}

                {selectedAsset.location && (
                  <div className="flex items-center justify-between gap-3">
                    <span className="flex items-center gap-1.5 text-[#546E7A]">
                      <MapPin className="w-3.5 h-3.5 text-[#1565C0]" />
                      GPS Coordinates
                    </span>
                    <span className="font-mono font-bold text-[#0D1B2A] text-right">
                      {selectedAsset.location.latitude.toFixed(4)}° N,{" "}
                      {selectedAsset.location.longitude.toFixed(4)}° E
                    </span>
                  </div>
                )}
              </div>

              {/* Live Hardware Telemetry Snapshot */}
              <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] space-y-2.5 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-extrabold text-[#0D1B2A] flex items-center gap-1.5">
                    <Radio className="w-3.5 h-3.5 text-[#1565C0]" />
                    <span>
                      Latest Telemetry
                      {assetTelemetry ? ` (${assetTelemetry.source})` : ""}
                    </span>
                  </span>
                  {assetTelemetry && (
                    <span className="text-[10px] font-mono text-[#546E7A]">
                      {new Date(assetTelemetry.recorded_at).toLocaleTimeString()}
                    </span>
                  )}
                </div>
                {assetTelemetry ? (
                  <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
                    <div className="p-2.5 rounded-xl bg-white border border-[#E2EAF2]">
                      <span className="text-[#546E7A] flex items-center gap-1 text-[10px] font-sans">
                        <Thermometer className="w-3 h-3 text-[#E65100]" />
                        Oil / Temp
                      </span>
                      <strong
                        className={
                          (assetTelemetry.temperature_c ?? 0) > 85
                            ? "text-[#C62828]"
                            : "text-[#0D1B2A]"
                        }
                      >
                        {assetTelemetry.temperature_c != null
                          ? `${assetTelemetry.temperature_c.toFixed(1)} °C`
                          : "—"}
                      </strong>
                    </div>
                    <div className="p-2.5 rounded-xl bg-white border border-[#E2EAF2]">
                      <span className="text-[#546E7A] flex items-center gap-1 text-[10px] font-sans">
                        <Gauge className="w-3 h-3 text-[#1565C0]" />
                        Feeder Load
                      </span>
                      <strong
                        className={
                          (assetTelemetry.load_percent ?? 0) > 90
                            ? "text-[#C62828]"
                            : "text-[#0D1B2A]"
                        }
                      >
                        {assetTelemetry.load_percent != null
                          ? `${assetTelemetry.load_percent.toFixed(1)} %`
                          : "—"}
                      </strong>
                    </div>
                    <div className="p-2.5 rounded-xl bg-white border border-[#E2EAF2]">
                      <span className="text-[#546E7A] block text-[10px] font-sans">
                        Voltage RMS
                      </span>
                      <strong className="text-[#0D1B2A]">
                        {assetTelemetry.voltage_rms != null
                          ? `${assetTelemetry.voltage_rms.toFixed(1)} V`
                          : "—"}
                      </strong>
                    </div>
                    <div className="p-2.5 rounded-xl bg-white border border-[#E2EAF2]">
                      <span className="text-[#546E7A] block text-[10px] font-sans">
                        Current / Freq
                      </span>
                      <strong className="text-[#0D1B2A]">
                        {assetTelemetry.current_a != null
                          ? `${assetTelemetry.current_a.toFixed(2)} A`
                          : "—"}
                        {assetTelemetry.frequency_hz != null
                          ? ` · ${assetTelemetry.frequency_hz.toFixed(1)} Hz`
                          : ""}
                      </strong>
                    </div>
                  </div>
                ) : (
                  <p className="text-[11px] text-[#546E7A]">
                    No live SCADA sensor readings recorded for this asset yet.
                  </p>
                )}
              </div>

              {/* Active Threshold Alerts */}
              <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-white space-y-2.5 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-extrabold text-[#0D1B2A] flex items-center gap-1.5">
                    <AlertTriangle
                      className={`w-3.5 h-3.5 ${
                        selectedAssetAlerts.length > 0
                          ? "text-[#DC2626]"
                          : "text-[#2E7D32]"
                      }`}
                    />
                    <span>Active Alerts ({selectedAssetAlerts.length})</span>
                  </span>
                </div>
                {selectedAssetAlerts.length === 0 ? (
                  <div className="text-[11px] text-[#2E7D32] flex items-center gap-1.5 font-medium">
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    <span>Operating within configured threshold bounds.</span>
                  </div>
                ) : (
                  <div className="space-y-2">
                    {selectedAssetAlerts.map((alert) => (
                      <div
                        key={alert.key}
                        className="p-3 rounded-xl bg-[#FEF2F2] border border-[#FCA5A5] space-y-1.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[10px] font-extrabold px-2 py-0.5 rounded-full bg-[#DC2626] text-white">
                            {alert.severity}
                          </span>
                          {alert.metricValue != null && (
                            <span className="text-[10px] font-mono font-bold text-[#991B1B]">
                              {alert.metricName}: {alert.metricValue}
                              {alert.unit ? ` ${alert.unit}` : ""}
                            </span>
                          )}
                        </div>
                        <p className="text-xs font-bold text-[#7F1D1D]">
                          {alert.title}
                        </p>
                        {canModifyAssets && (
                          <button
                            type="button"
                            disabled={ackBusyKey === alert.key}
                            onClick={() => void handleAcknowledgeAlert(alert)}
                            className="w-full py-1.5 rounded-lg bg-white hover:bg-[#DC2626] text-[#B91C1C] hover:text-white border border-[#FCA5A5] text-[11px] font-bold transition cursor-pointer disabled:opacity-50"
                          >
                            {ackBusyKey === alert.key
                              ? "Acknowledging..."
                              : "Acknowledge Alert"}
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Linked Work Order History */}
              <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-white space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-extrabold text-[#0D1B2A] flex items-center gap-1.5">
                    <Wrench className="w-3.5 h-3.5 text-[#1565C0]" />
                    <span>Work Order History</span>
                  </span>
                  <span className="text-[11px] font-mono text-[#546E7A]">
                    {loadingAssetWOs ? "Loading..." : `${assetWorkOrders.length} linked`}
                  </span>
                </div>
                {assetWorkOrders.length === 0 && !loadingAssetWOs ? (
                  <p className="text-[11px] text-[#546E7A]">
                    No work orders logged for {selectedAsset.asset_id}.
                  </p>
                ) : (
                  <div className="space-y-1.5 max-h-32 overflow-y-auto pr-1">
                    {assetWorkOrders.slice(0, 5).map((wo) => (
                      <div
                        key={wo.id}
                        className="flex items-center justify-between gap-2 px-2.5 py-2 rounded-xl bg-[#F8FAFC] border border-[#E2EAF2]"
                      >
                        <span className="truncate text-[#0D1B2A] font-semibold">
                          #{wo.id} · {wo.title}
                        </span>
                        <span className="shrink-0 font-mono text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#E3F2FD] text-[#0D47A1]">
                          {wo.status}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* Sticky Action Footer */}
            <div className="p-4 border-t border-[#E2EAF2] bg-[#F8FAFC] space-y-2 shrink-0">
              <div className="grid grid-cols-2 gap-2">
                {selectedAsset.location && (
                  <button
                    type="button"
                    data-testid="drawer-view-on-gis-btn"
                    onClick={() => {
                      const code = selectedAsset.asset_id;
                      setSelectedAsset(null);
                      focusAssetOnGisMap(code);
                    }}
                    className="py-2 px-3 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1565C0] hover:text-[#1565C0] text-[#14243A] font-bold text-xs flex items-center justify-center gap-1.5 transition cursor-pointer"
                  >
                    <Compass className="w-3.5 h-3.5" />
                    <span>View on GIS Map</span>
                  </button>
                )}
                {canModifyAssets && (
                  <button
                    type="button"
                    onClick={() => {
                      const target = selectedAsset;
                      setSelectedAsset(null);
                      setEditingAsset(target);
                    }}
                    className="py-2 px-3 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#2E7D32] hover:text-[#2E7D32] text-[#14243A] font-bold text-xs flex items-center justify-center gap-1.5 transition cursor-pointer"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    <span>Edit Asset</span>
                  </button>
                )}
              </div>

              {canModifyAssets && (
                <button
                  type="button"
                  onClick={() => {
                    const code = selectedAsset.asset_id;
                    setSelectedAsset(null);
                    requestCreateWorkOrder(code);
                  }}
                  className="w-full py-2.5 rounded-xl border border-[#1565C0]/30 bg-[#E3F2FD] hover:bg-[#BBDEFB] text-[#0D47A1] font-bold text-xs flex items-center justify-center gap-2 transition cursor-pointer"
                >
                  <Wrench className="w-4 h-4" />
                  <span>Create Work Order for This Asset</span>
                </button>
              )}

              {briefError && (
                <div className="p-2.5 rounded-xl border border-red-200 bg-red-50 text-red-700 text-[11px] font-semibold">
                  {briefError}
                </div>
              )}

              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  disabled={exportingBriefFmt !== null}
                  onClick={async () => {
                    setExportingBriefFmt("pdf");
                    setBriefError(null);
                    try {
                      await downloadAssetInspectionBrief(
                        selectedAsset.id,
                        selectedAsset.asset_id,
                        "pdf",
                        30
                      );
                    } catch (err) {
                      setBriefError(
                        err instanceof Error ? err.message : "Failed to export PDF brief."
                      );
                    } finally {
                      setExportingBriefFmt(null);
                    }
                  }}
                  data-testid="export-inspection-brief-pdf-btn"
                  className="py-2 px-3 rounded-xl border border-[#123D78]/30 bg-[#F0F6FC] hover:bg-[#E1EEF9] text-[#123D78] font-bold text-xs flex items-center justify-center gap-1.5 transition cursor-pointer disabled:opacity-50"
                >
                  <FileText className="w-3.5 h-3.5" />
                  <span>{exportingBriefFmt === "pdf" ? "Generating..." : "30d Brief (PDF)"}</span>
                </button>
                <button
                  type="button"
                  disabled={exportingBriefFmt !== null}
                  onClick={async () => {
                    setExportingBriefFmt("markdown");
                    setBriefError(null);
                    try {
                      await downloadAssetInspectionBrief(
                        selectedAsset.id,
                        selectedAsset.asset_id,
                        "markdown",
                        30
                      );
                    } catch (err) {
                      setBriefError(
                        err instanceof Error ? err.message : "Failed to export Markdown brief."
                      );
                    } finally {
                      setExportingBriefFmt(null);
                    }
                  }}
                  data-testid="export-inspection-brief-md-btn"
                  className="py-2 px-3 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#123D78] text-[#14243A] font-bold text-xs flex items-center justify-center gap-1.5 transition cursor-pointer disabled:opacity-50"
                >
                  <Download className="w-3.5 h-3.5" />
                  <span>{exportingBriefFmt === "markdown" ? "Generating..." : "30d Brief (MD)"}</span>
                </button>
              </div>

              <button
                type="button"
                onClick={() => {
                  const target = selectedAsset;
                  const smartQuery =
                    target.status === "Fault"
                      ? target.asset_type === "Switch"
                        ? "SF6 gas pressure low alarm trip lockout limit switchgear"
                        : `${target.manufacturer} ${target.asset_type} fault alarm diagnostics protection`
                      : target.status === "Maintenance"
                        ? target.asset_type === "Transformer"
                          ? "Transformer oil BDV dielectric breakdown limit"
                          : `${target.manufacturer} ${target.asset_type} preventive maintenance inspection`
                        : `${target.manufacturer} ${target.asset_type} maintenance inspection`;
                  setSelectedAsset(null);
                  openAssistantWithContext({
                    assetId: target.id,
                    label: `${target.asset_id} · ${target.manufacturer} (${target.status})`,
                    contextQuery: smartQuery,
                    autoAskQuery: smartQuery,
                  });
                }}
                className="w-full py-2.5 rounded-xl bg-[#1565C0] hover:bg-[#0D47A1] text-white font-extrabold text-xs flex items-center justify-center gap-2 shadow-sm transition cursor-pointer"
              >
                <Sparkles className="w-4 h-4" />
                <span>Ask AI Assistant About This Equipment</span>
              </button>
            </div>
          </aside>
        </>
      )}

      {/* Edit Asset Modal */}
      {editingAsset && (
        <AssetFormModal
          mode="edit"
          initialAsset={editingAsset}
          substations={substations}
          onClose={() => setEditingAsset(null)}
          onSaved={(updated) => {
            setAssets((prev) =>
              prev.map((a) => (a.id === updated.id ? updated : a))
            );
            setEditingAsset(null);
            onAssetsMutated?.();
          }}
        />
      )}
    </div>
  );
}
