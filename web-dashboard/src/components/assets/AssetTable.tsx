"use client";

import React, { useState, useEffect, useCallback } from "react";
import {
  Asset,
  AssetStatus,
  fetchAssets,
  deleteAsset,
} from "../../lib/api/assets";
import { fetchSubstations, SubstationItem } from "../../lib/api/substations";
import { fetchLatestTelemetry, TelemetryReading } from "../../lib/api/telemetry";
import { fetchWorkOrders, WorkOrder } from "../../lib/api/work_orders";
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
  Wifi,
  LayoutGrid,
  Table as TableIcon,
  Sparkles,
  Gauge,
  Activity,
  X,
  Wrench,
  Calendar,
  Hash,
} from "lucide-react";

export function AssetTable({
  refreshKey = 0,
  onAssetsMutated,
  userRole,
}: {
  refreshKey?: number;
  onAssetsMutated?: () => void;
  userRole?: string | null;
}) {
  const {
    searchQuery: globalSearch,
    setSearchQuery,
    selectedSubstationId,
    openAssistantWithContext,
    requestCreateWorkOrder,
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
  const [viewMode, setViewMode] = useState<"cards" | "table">("cards");

  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("ALL");
  const [typeFilter, setTypeFilter] = useState<string>("ALL");
  const [substationFilter, setSubstationFilter] = useState<string>(
    selectedSubstationId ? String(selectedSubstationId) : "ALL"
  );

  const [selectedAsset, setSelectedAsset] = useState<Asset | null>(null);
  const [assetWorkOrders, setAssetWorkOrders] = useState<WorkOrder[]>([]);
  const [loadingAssetWOs, setLoadingAssetWOs] = useState(false);
  const [assetTelemetry, setAssetTelemetry] = useState<TelemetryReading | null>(null);
  const [editingAsset, setEditingAsset] = useState<Asset | null>(null);
  const [isDeleting, setIsDeleting] = useState<number | null>(null);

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

  useEffect(() => {
    setSubstationFilter(
      selectedSubstationId ? String(selectedSubstationId) : "ALL"
    );
    setPage(1);
  }, [selectedSubstationId]);

  useEffect(() => {
    fetchSubstations()
      .then((list) => setSubstations(list))
      .catch(() => {});
  }, []);

  const effectiveSearch = globalSearch;

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(effectiveSearch);
      setPage(1);
    }, 300);
    return () => clearTimeout(timer);
  }, [effectiveSearch]);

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
        substation_id: substationFilter !== "ALL" ? parseInt(substationFilter) : undefined,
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
  }, [page, limit, debouncedSearch, statusFilter, typeFilter, substationFilter]);

  useEffect(() => {
    loadData();
  }, [loadData, refreshKey]);

  const handleDelete = async (id: number) => {
    if (!window.confirm("Are you sure you want to decommission and remove this electrical asset?")) {
      return;
    }
    setIsDeleting(id);
    try {
      await deleteAsset(id);
      setAssets((prev) => prev.filter((a) => a.id !== id));
      setTotal((prev) => prev - 1);
      if (selectedAsset?.id === id) setSelectedAsset(null);
      onAssetsMutated?.();
    } catch (err) {
      console.error("Failed to delete asset", err);
      setError(err instanceof Error ? err.message : "Failed to delete asset.");
    } finally {
      setIsDeleting(null);
    }
  };

  // Status badge matching Mobile Screenshots 3-4 crisp pills
  const renderStatusBadge = (status: AssetStatus) => {
    switch (status) {
      case "Active":
        return (
          <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-[#F1F5F9] text-[#0D1B2A] whitespace-nowrap">
            Active
          </span>
        );
      case "Maintenance":
        return (
          <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-[#FFF3E0] text-[#E65100] whitespace-nowrap">
            Maintenance
          </span>
        );
      case "Fault":
        return (
          <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-[#C62828] text-white whitespace-nowrap">
            CRITICAL
          </span>
        );
      case "Decommissioned":
      default:
        return (
          <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-[#334155] text-[#CBD5E1] whitespace-nowrap">
            Decommissioned
          </span>
        );
    }
  };

  const renderCategoryBadge = (assetType: string, status: AssetStatus) => {
    const colorClass =
      status === "Fault"
        ? "bg-[#C62828] text-white"
        : assetType === "Transformer"
        ? "bg-[#1565C0] text-white"
        : assetType === "Switch"
        ? "bg-[#EF6C00] text-white"
        : "bg-[#37474F] text-white";

    return (
      <span
        className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-[10px] font-extrabold uppercase tracking-wider whitespace-nowrap ${colorClass}`}
      >
        {assetType}
      </span>
    );
  };

  const totalPages = Math.ceil(total / limit) || 1;

  const filterTabs = [
    { label: "All Equipment", value: "ALL" },
    { label: "Active", value: "Active" },
    { label: "Maintenance", value: "Maintenance" },
    { label: "Critical Faults", value: "Fault" },
  ];

  return (
    <div className="rounded-3xl border border-[#263240] bg-[#0B1117] text-white overflow-hidden shadow-lg">
      {/* Sky Electric Blue Top Bar Matching Mobile Screenshots 3-5 */}
      <div className="px-5 py-4 bg-[#64B5F6] text-[#0D1B2A] flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-base sm:text-lg font-extrabold leading-tight">
            Substation Equipment Queue
          </h3>
          <p className="text-[11px] font-semibold text-[#0D47A1]">
            Synced Telemetry &amp; Spatial Asset Registry
          </p>
        </div>

        <div className="flex items-center gap-2">
          {/* Cards / Table Switcher */}
          <div className="flex items-center bg-[#0D1B2A]/10 p-1 rounded-xl">
            <button
              type="button"
              onClick={() => setViewMode("cards")}
              className={`flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-bold transition cursor-pointer ${
                viewMode === "cards"
                  ? "bg-[#0D1B2A] text-white"
                  : "text-[#0D1B2A] hover:bg-[#0D1B2A]/10"
              }`}
            >
              <LayoutGrid className="w-3.5 h-3.5" />
              <span>Cards</span>
            </button>
            <button
              type="button"
              onClick={() => setViewMode("table")}
              className={`flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-bold transition cursor-pointer ${
                viewMode === "table"
                  ? "bg-[#0D1B2A] text-white"
                  : "text-[#0D1B2A] hover:bg-[#0D1B2A]/10"
              }`}
            >
              <TableIcon className="w-3.5 h-3.5" />
              <span>Table</span>
            </button>
          </div>

          <button
            onClick={() => loadData()}
            disabled={loading}
            className="p-2 rounded-xl text-[#0D1B2A] hover:bg-[#0D1B2A]/10 transition cursor-pointer"
            title="Reload inventory"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* Royal Blue Sync Banner Matching Screenshot 3 */}
      <div className="mx-5 mt-5 px-4 py-3 rounded-2xl bg-[#0D47A1] flex flex-wrap items-center justify-between gap-2 text-xs text-white shadow-sm">
        <span className="font-mono font-bold text-[#E3F2FD]">
          {total} monitored assets
        </span>
        <div className="flex items-center gap-2 font-semibold">
          <span>
            {globalSearch
              ? `Filtered by "${globalSearch}"`
              : "Assets synced with PostGIS & SCADA Vault"}
          </span>
          <Wifi className="w-4 h-4 text-[#90CAF9]" />
        </div>
      </div>

      {error && (
        <div className="mx-5 mt-4 p-3.5 rounded-2xl border border-[#EF5350]/50 bg-[#C62828]/20 text-[#FFCDD2] text-xs font-medium flex items-start gap-2.5">
          <AlertTriangle className="w-4 h-4 shrink-0 text-[#EF5350] mt-0.5" />
          <span>{error}</span>
        </div>
      )}

      {/* Priority/Status Filter Pills + Dropdowns */}
      <div className="px-5 pt-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {filterTabs.map((tab) => {
            const isActive = statusFilter === tab.value;
            return (
              <button
                key={tab.value}
                onClick={() => {
                  setStatusFilter(tab.value);
                  setPage(1);
                }}
                className={`px-3.5 py-2 rounded-xl text-xs font-bold transition border cursor-pointer ${
                  isActive
                    ? "bg-[#64B5F6] text-[#0D1B2A] border-[#64B5F6]"
                    : "bg-[#0B1117] text-white border-[#334155] hover:border-[#64B5F6]/60"
                }`}
              >
                {tab.label}
              </button>
            );
          })}

          {globalSearch && (
            <button
              type="button"
              onClick={() => setSearchQuery("")}
              className="px-3 py-2 rounded-xl text-xs font-bold border border-[#64B5F6]/50 bg-[#131B24] text-[#64B5F6] hover:bg-[#1E2631] transition cursor-pointer"
            >
              Clear filter
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex items-center gap-1.5 text-xs border border-[#334155] bg-[#131B24] text-white rounded-xl px-3 py-2">
            <Zap className="w-3.5 h-3.5 text-[#64B5F6] shrink-0" />
            <span className="text-[#94A3B8] text-[11px]">Type:</span>
            <select
              value={typeFilter}
              onChange={(e) => {
                setTypeFilter(e.target.value);
                setPage(1);
              }}
              className="bg-transparent font-bold focus:outline-none cursor-pointer text-xs text-white"
            >
              <option value="ALL" className="bg-[#131B24]">All Types</option>
              <option value="Transformer" className="bg-[#131B24]">Transformer</option>
              <option value="Switch" className="bg-[#131B24]">Switch</option>
              <option value="Cable" className="bg-[#131B24]">Cable</option>
              <option value="Meter" className="bg-[#131B24]">Meter</option>
              <option value="Pole" className="bg-[#131B24]">Pole</option>
            </select>
          </div>

          <div className="flex items-center gap-1.5 text-xs border border-[#334155] bg-[#131B24] text-white rounded-xl px-3 py-2">
            <SlidersHorizontal className="w-3.5 h-3.5 text-[#64B5F6] shrink-0" />
            <span className="text-[#94A3B8] text-[11px]">Zone:</span>
            <select
              value={substationFilter}
              onChange={(e) => {
                setSubstationFilter(e.target.value);
                setPage(1);
              }}
              aria-label="Filter assets by substation"
              className="bg-transparent font-bold focus:outline-none cursor-pointer text-xs text-white"
            >
              <option value="ALL" className="bg-[#131B24]">All Substations</option>
              {substations.length > 0 ? (
                substations.map((s) => (
                  <option key={s.id} value={String(s.id)} className="bg-[#131B24]">
                    {s.name} ({s.voltage_level_kv}kV)
                  </option>
                ))
              ) : (
                <>
                  <option value="1" className="bg-[#131B24]">Cairo North (220kV)</option>
                  <option value="2" className="bg-[#131B24]">Alexandria (132kV)</option>
                </>
              )}
            </select>
          </div>
        </div>
      </div>

      {/* Main Content: Card Grid (Screenshots 3-4) OR Compact Table */}
      <div className="p-5">
        {loading && assets.length === 0 ? (
          <div className="py-16 text-center text-[#94A3B8]">
            <RefreshCw className="w-7 h-7 animate-spin mx-auto mb-2.5 text-[#64B5F6]" />
            <span className="font-semibold text-white text-xs">Synchronizing asset registry...</span>
          </div>
        ) : assets.length === 0 ? (
          <div className="py-16 text-center text-[#94A3B8] text-xs">
            <ShieldAlert className="w-8 h-8 mx-auto mb-2 text-[#64B5F6]" />
            No electrical assets match your query criteria.
          </div>
        ) : viewMode === "cards" ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {assets.map((asset) => (
              <div
                key={asset.id}
                onClick={() => setSelectedAsset(asset)}
                className="group rounded-2xl border border-[#263240] bg-[#131B24] hover:border-[#64B5F6]/70 p-5 space-y-3 cursor-pointer transition-all"
              >
                {/* Top Row: Status + Category Pill (Left) & Mono Asset ID (Right) */}
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 flex-wrap">
                    {renderStatusBadge(asset.status)}
                    {renderCategoryBadge(asset.asset_type, asset.status)}
                  </div>
                  <span className="font-mono text-xs font-extrabold text-[#64B5F6] shrink-0">
                    {asset.asset_id}
                  </span>
                </div>

                {/* Equipment Title & Spec Line */}
                <div>
                  <h4 className="text-[15px] font-bold text-white group-hover:text-[#90CAF9] transition-colors leading-snug">
                    {asset.name}
                  </h4>
                  <p className="text-xs text-[#94A3B8] mt-1">
                    {asset.manufacturer}
                    {asset.capacity_kva ? ` • ${asset.capacity_kva.toLocaleString()} kVA` : ""}
                    {` • ${asset.health_score.toFixed(0)}% Health`}
                  </p>
                </div>

                {/* Health Bar */}
                <div className="w-full h-1.5 rounded-full bg-[#0B1117] overflow-hidden">
                  <div
                    className={`h-full rounded-full transition-all duration-500 ${
                      asset.health_score > 80
                        ? "bg-[#4CAF50]"
                        : asset.health_score > 50
                        ? "bg-[#FFA726]"
                        : "bg-[#EF5350]"
                    }`}
                    style={{ width: `${Math.min(100, Math.max(0, asset.health_score))}%` }}
                  />
                </div>

                {/* Bottom Row: Substation Location Pin & Quick Actions */}
                <div className="flex items-center justify-between gap-2 pt-1 text-xs">
                  <div className="flex items-center gap-1.5 text-[#CBD5E1] min-w-0">
                    <MapPin className="w-3.5 h-3.5 text-[#64B5F6] shrink-0" />
                    <span className="truncate">
                      {asset.location?.name ||
                        (asset.location
                          ? `${asset.location.latitude.toFixed(3)}°N, ${asset.location.longitude.toFixed(3)}°E`
                          : "Cairo North Substation")}
                    </span>
                  </div>

                  <div
                    className="flex items-center gap-1.5 shrink-0"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <button
                      onClick={() => setSelectedAsset(asset)}
                      className="p-1.5 rounded-lg text-[#94A3B8] hover:text-[#64B5F6] hover:bg-[#1E2631] transition cursor-pointer"
                      title="Inspect Details"
                    >
                      <Eye className="w-4 h-4" />
                    </button>
                    {canModifyAssets && (
                      <button
                        onClick={() => setEditingAsset(asset)}
                        aria-label={`Edit ${asset.asset_id}`}
                        className="p-1.5 rounded-lg text-[#94A3B8] hover:text-[#81C784] hover:bg-[#1E2631] transition cursor-pointer"
                        title="Edit Equipment"
                      >
                        <Pencil className="w-4 h-4" />
                      </button>
                    )}
                    {canDeleteAssets && (
                      <button
                        onClick={() => handleDelete(asset.id)}
                        disabled={isDeleting === asset.id}
                        aria-label={`Delete ${asset.asset_id}`}
                        className="p-1.5 rounded-lg text-[#94A3B8] hover:text-[#EF5350] hover:bg-[#C62828]/20 transition cursor-pointer"
                        title="Decommission Equipment"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="overflow-x-auto rounded-2xl border border-[#263240] bg-[#131B24]">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-[#263240] bg-[#101720] text-[#94A3B8] text-[11px] font-bold uppercase tracking-wider">
                  <th className="py-3.5 px-4 whitespace-nowrap">Asset ID</th>
                  <th className="py-3.5 px-4 whitespace-nowrap">Equipment</th>
                  <th className="py-3.5 px-3 whitespace-nowrap hidden md:table-cell">Category</th>
                  <th className="py-3.5 px-3 whitespace-nowrap">Health</th>
                  <th className="py-3.5 px-3 whitespace-nowrap">Status</th>
                  <th className="py-3.5 px-4 text-right whitespace-nowrap">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#263240] text-xs">
                {assets.map((asset) => (
                  <tr
                    key={asset.id}
                    onClick={() => setSelectedAsset(asset)}
                    className="hover:bg-[#1E2631]/60 transition cursor-pointer"
                  >
                    <td className="py-3.5 px-4 font-mono font-bold text-[#64B5F6] whitespace-nowrap">
                      {asset.asset_id}
                    </td>
                    <td className="py-3.5 px-4 max-w-[240px]">
                      <div className="font-bold text-white truncate">{asset.name}</div>
                      <div className="text-[10px] text-[#94A3B8] truncate">{asset.manufacturer}</div>
                    </td>
                    <td className="py-3.5 px-3 hidden md:table-cell whitespace-nowrap">
                      {renderCategoryBadge(asset.asset_type, asset.status)}
                    </td>
                    <td className="py-3.5 px-3 whitespace-nowrap font-mono font-bold text-white">
                      {asset.health_score.toFixed(0)}%
                    </td>
                    <td className="py-3.5 px-3 whitespace-nowrap">
                      {renderStatusBadge(asset.status)}
                    </td>
                    <td
                      className="py-3.5 px-4 text-right whitespace-nowrap"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <button
                        onClick={() => setSelectedAsset(asset)}
                        className="p-1.5 text-[#94A3B8] hover:text-[#64B5F6] cursor-pointer"
                      >
                        <Eye className="w-4 h-4" />
                      </button>
                      {canModifyAssets && (
                        <button
                          onClick={() => setEditingAsset(asset)}
                          aria-label={`Edit ${asset.asset_id}`}
                          className="p-1.5 text-[#94A3B8] hover:text-[#81C784] cursor-pointer ml-1"
                        >
                          <Pencil className="w-4 h-4" />
                        </button>
                      )}
                      {canDeleteAssets && (
                        <button
                          onClick={() => handleDelete(asset.id)}
                          disabled={isDeleting === asset.id}
                          aria-label={`Delete ${asset.asset_id}`}
                          className="p-1.5 text-[#94A3B8] hover:text-[#EF5350] cursor-pointer ml-1"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Pagination Footer */}
      <div className="border-t border-[#263240] bg-[#101720] px-5 py-3.5 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-[#94A3B8]">
        <div>
          Showing <strong className="text-white">{assets.length > 0 ? (page - 1) * limit + 1 : 0}</strong>–
          <strong className="text-white">{Math.min(page * limit, total)}</strong> of{" "}
          <strong className="text-[#64B5F6]">{total}</strong> assets
        </div>

        <div className="flex items-center gap-3">
          <select
            value={limit}
            onChange={(e) => {
              setLimit(parseInt(e.target.value));
              setPage(1);
            }}
            className="rounded-xl px-2.5 py-1 font-bold text-xs border border-[#334155] bg-[#131B24] text-white focus:outline-none"
          >
            <option value="10">10 / page</option>
            <option value="25">25 / page</option>
            <option value="50">50 / page</option>
            <option value="100">100 / page</option>
          </select>

          <div className="flex items-center gap-1.5">
            <button
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1 || loading}
              className="p-1.5 border border-[#334155] bg-[#131B24] text-white hover:border-[#64B5F6] rounded-xl disabled:opacity-40 transition cursor-pointer"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
            <span className="px-2 font-mono font-bold text-white">
              {page} / {totalPages}
            </span>
            <button
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages || loading}
              className="p-1.5 border border-[#334155] bg-[#131B24] text-white hover:border-[#64B5F6] rounded-xl disabled:opacity-40 transition cursor-pointer"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      </div>

      {/* Screenshot 5 Exact Detail Modal on Card Click */}
      {selectedAsset && (
        <div
          onClick={() => setSelectedAsset(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#0D1B2A]/60 backdrop-blur-sm p-4"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="rounded-3xl border border-[#263240] bg-[#0B1117] text-white max-w-lg w-full overflow-hidden shadow-2xl"
          >
            {/* Sky Electric Blue Top Bar Matching Screenshot 5 */}
            <div className="px-5 py-4 bg-[#64B5F6] text-[#0D1B2A] flex items-center justify-between">
              <span className="font-mono text-sm font-extrabold">{selectedAsset.asset_id}</span>
              <button
                onClick={() => setSelectedAsset(null)}
                className="p-1 rounded-xl hover:bg-[#0D1B2A]/10 transition cursor-pointer"
                aria-label="Close"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-5 space-y-4">
              {/* Title Card */}
              <div className="p-4 rounded-2xl border border-[#263240] bg-[#131B24] space-y-2">
                <div className="flex items-center justify-between gap-2">
                  {renderStatusBadge(selectedAsset.status)}
                  {renderCategoryBadge(selectedAsset.asset_type, selectedAsset.status)}
                </div>
                <h3 className="text-base font-bold text-white">{selectedAsset.name}</h3>
                <p className="text-xs text-[#64B5F6] font-medium">
                  {selectedAsset.manufacturer}
                </p>
              </div>

              {/* Complete Equipment Technical Specifications */}
              <div className="p-4 rounded-2xl border border-[#263240] bg-[#131B24] space-y-2.5 text-xs">
                <div className="font-bold text-white text-sm mb-1">Technical Specifications</div>

                <div className="flex items-center justify-between gap-3">
                  <span className="text-[#94A3B8]">Substation / Zone</span>
                  <span className="font-semibold text-white text-right">
                    {selectedAsset.substation
                      ? `${selectedAsset.substation.name} (${selectedAsset.substation.code})`
                      : `Substation #${selectedAsset.substation_id}`}
                  </span>
                </div>

                {selectedAsset.feeder && (
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-[#94A3B8]">Feeder</span>
                    <span className="font-mono font-bold text-[#90CAF9]">
                      {selectedAsset.feeder.name} ({selectedAsset.feeder.code})
                    </span>
                  </div>
                )}

                {selectedAsset.model_number && (
                  <div className="flex items-center justify-between gap-3">
                    <span className="flex items-center gap-2 text-[#94A3B8]">
                      <Hash className="w-3.5 h-3.5 text-[#64B5F6]" />
                      Model Number
                    </span>
                    <span className="font-mono font-bold text-white">
                      {selectedAsset.model_number}
                    </span>
                  </div>
                )}

                {selectedAsset.serial_number && (
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-[#94A3B8]">Serial Number</span>
                    <span className="font-mono text-[#CBD5E1]">
                      {selectedAsset.serial_number}
                    </span>
                  </div>
                )}

                <div className="flex items-center justify-between gap-3">
                  <span className="flex items-center gap-2 text-[#94A3B8]">
                    <Zap className="w-3.5 h-3.5 text-[#64B5F6]" />
                    Voltage Rating
                  </span>
                  <span className="font-mono font-bold text-white">
                    {selectedAsset.voltage_rating_kv !== undefined &&
                    selectedAsset.voltage_rating_kv !== null
                      ? `${selectedAsset.voltage_rating_kv} kV`
                      : "—"}
                  </span>
                </div>

                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-2 text-[#94A3B8]">
                    <Gauge className="w-4 h-4 text-[#64B5F6]" />
                    Rated Capacity
                  </span>
                  <span className="font-mono font-bold text-white">
                    {selectedAsset.capacity_kva ? `${selectedAsset.capacity_kva.toLocaleString()} kVA` : "—"}
                  </span>
                </div>

                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-2 text-[#94A3B8]">
                    <Activity className="w-4 h-4 text-[#64B5F6]" />
                    Health Score
                  </span>
                  <span className="font-mono font-bold text-white">
                    {selectedAsset.health_score.toFixed(0)}%
                  </span>
                </div>

                {selectedAsset.installation_date && (
                  <div className="flex items-center justify-between gap-3">
                    <span className="flex items-center gap-2 text-[#94A3B8]">
                      <Calendar className="w-3.5 h-3.5 text-[#64B5F6]" />
                      Commissioned
                    </span>
                    <span className="font-mono text-[#CBD5E1]">
                      {new Date(selectedAsset.installation_date).toLocaleDateString()}
                    </span>
                  </div>
                )}

                  {selectedAsset.location && (
                  <div className="flex items-center justify-between gap-3">
                    <span className="flex items-center gap-2 text-[#94A3B8]">
                      <MapPin className="w-4 h-4 text-[#64B5F6]" />
                      GPS Coordinates
                    </span>
                    <span className="font-mono font-bold text-white text-right">
                      {selectedAsset.location.latitude.toFixed(4)}° N, {selectedAsset.location.longitude.toFixed(4)}° E
                    </span>
                  </div>
                )}
              </div>

              {/* Live Hardware Telemetry Snapshot (if available) */}
              {assetTelemetry && (
                <div className="p-4 rounded-2xl border border-[#263240] bg-[#131B24] space-y-2 text-xs">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-white flex items-center gap-1.5">
                      <Activity className="w-3.5 h-3.5 text-[#81C784]" />
                      <span>Latest Sensor Telemetry ({assetTelemetry.source})</span>
                    </span>
                    <span className="text-[10px] font-mono text-[#94A3B8]">
                      {new Date(assetTelemetry.recorded_at).toLocaleTimeString()}
                    </span>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-[11px]">
                    <div className="p-2 rounded-xl bg-[#0B1117]">
                      <span className="text-[#94A3B8] block text-[10px]">Voltage</span>
                      <strong className="text-white">
                        {assetTelemetry.voltage_rms != null
                          ? `${assetTelemetry.voltage_rms.toFixed(1)} V`
                          : "—"}
                      </strong>
                    </div>
                    <div className="p-2 rounded-xl bg-[#0B1117]">
                      <span className="text-[#94A3B8] block text-[10px]">Current</span>
                      <strong className="text-white">
                        {assetTelemetry.current_a != null
                          ? `${assetTelemetry.current_a.toFixed(2)} A`
                          : "—"}
                      </strong>
                    </div>
                    <div className="p-2 rounded-xl bg-[#0B1117]">
                      <span className="text-[#94A3B8] block text-[10px]">Oil Temp</span>
                      <strong className="text-[#FFB74D]">
                        {assetTelemetry.temperature_c != null
                          ? `${assetTelemetry.temperature_c.toFixed(1)} °C`
                          : "—"}
                      </strong>
                    </div>
                    <div className="p-2 rounded-xl bg-[#0B1117]">
                      <span className="text-[#94A3B8] block text-[10px]">Freq</span>
                      <strong className="text-[#90CAF9]">
                        {assetTelemetry.frequency_hz != null
                          ? `${assetTelemetry.frequency_hz.toFixed(2)} Hz`
                          : "—"}
                      </strong>
                    </div>
                  </div>
                </div>
              )}

              {/* Linked Work Order History */}
              <div className="p-4 rounded-2xl border border-[#263240] bg-[#131B24] space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-bold text-white flex items-center gap-1.5">
                    <Wrench className="w-3.5 h-3.5 text-[#64B5F6]" />
                    <span>Work Order History</span>
                  </span>
                  <span className="text-[11px] font-mono text-[#94A3B8]">
                    {loadingAssetWOs ? "Loading..." : `${assetWorkOrders.length} linked`}
                  </span>
                </div>
                {assetWorkOrders.length === 0 && !loadingAssetWOs ? (
                  <p className="text-[11px] text-[#94A3B8]">
                    No work orders logged for {selectedAsset.asset_id}.
                  </p>
                ) : (
                  <div className="space-y-1.5 max-h-28 overflow-y-auto pr-1">
                    {assetWorkOrders.slice(0, 5).map((wo) => (
                      <div
                        key={wo.id}
                        className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-xl bg-[#0B1117] border border-[#263240]"
                      >
                        <span className="truncate text-[#E2E8F0] font-medium">
                          #{wo.id} · {wo.title}
                        </span>
                        <span className="shrink-0 font-mono text-[10px] px-2 py-0.5 rounded-full bg-[#1E2631] text-[#90CAF9]">
                          {wo.status}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Action CTAs */}
              <div className="space-y-2.5">
                {canModifyAssets && (
                  <button
                    type="button"
                    onClick={() => {
                      const code = selectedAsset.asset_id;
                      setSelectedAsset(null);
                      requestCreateWorkOrder(code);
                    }}
                    className="w-full py-2.5 rounded-2xl border border-[#64B5F6]/50 bg-[#131B24] hover:bg-[#1E2631] text-[#90CAF9] font-bold text-xs flex items-center justify-center gap-2 transition cursor-pointer"
                  >
                    <Wrench className="w-4 h-4" />
                    <span>Create Work Order for This Asset</span>
                  </button>
                )}
                <button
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
                  className="w-full py-3 rounded-2xl bg-[#64B5F6] hover:bg-[#90CAF9] text-[#0D1B2A] font-extrabold text-xs flex items-center justify-center gap-2 transition cursor-pointer"
                >
                  <Sparkles className="w-4 h-4" />
                  <span>Ask AI Assistant About This Equipment</span>
                </button>

                <button
                  onClick={() => setSelectedAsset(null)}
                  className="w-full py-3 rounded-2xl border border-[#334155] bg-[#0B1117] hover:bg-[#131B24] text-white font-bold text-xs transition cursor-pointer"
                >
                  Close
                </button>
              </div>
            </div>
          </div>
        </div>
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
