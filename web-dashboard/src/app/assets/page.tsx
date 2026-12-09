"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AssetTable } from "../../components/assets/AssetTable";
import { AssetFormModal } from "../../components/assets/AssetFormModal";
import { AdminOverviewPanel } from "../../components/overview/AdminOverviewPanel";
import { EngineerOverviewPanel } from "../../components/overview/EngineerOverviewPanel";
import { TechnicianOverviewPanel } from "../../components/overview/TechnicianOverviewPanel";
import { UserQALogPanel } from "../../components/assistant/UserQALogPanel";
import { OemKnowledgeBasePanel } from "../../components/assistant/OemKnowledgeBasePanel";
import { SubstationsPanel } from "../../components/substations/SubstationsPanel";
import { WorkOrdersPanel } from "../../components/work-orders/WorkOrdersPanel";
import { AuditLogsPanel } from "../../components/audit/AuditLogsPanel";
import { TelemetryPanel } from "../../components/telemetry/TelemetryPanel";
import {
  Asset,
  fetchAssets,
  fetchAssetsInRadius,
  fetchAssetSummary,
  SpatialRadiusAssetItem,
} from "../../lib/api/assets";
import { getCurrentUser } from "../../lib/api/auth";
import { fetchSubstations, SubstationItem } from "../../lib/api/substations";
import { useDashboard } from "../../components/layout/DashboardContext";
import {
  Layers,
  PlusCircle,
  Activity,
  AlertOctagon,
  CheckCircle2,
  Wrench,
  Download,
  History,
  Radio,
  X,
  MapPin,
  Sparkles,
  BookOpen,
  Zap,
  Gauge,
  Thermometer,
  Compass,
  Crosshair,
} from "lucide-react";

function parseLatLon(raw?: string | null): { lat: number; lon: number } | null {
  if (!raw) return null;
  const match = raw.match(/(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)/);
  if (!match) return null;
  const lat = Number(match[1]);
  const lon = Number(match[2]);
  if (Number.isNaN(lat) || Number.isNaN(lon)) return null;
  return { lat, lon };
}

function computeBearingDeg(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const phi1 = (lat1 * Math.PI) / 180;
  const phi2 = (lat2 * Math.PI) / 180;
  const dLon = ((lon2 - lon1) * Math.PI) / 180;
  const y = Math.sin(dLon) * Math.cos(phi2);
  const x =
    Math.cos(phi1) * Math.sin(phi2) -
    Math.sin(phi1) * Math.cos(phi2) * Math.cos(dLon);
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}

export default function AssetsPage() {
  const {
    activeTab,
    setActiveTab,
    selectedSubstationId,
    setSearchQuery,
    openAssistantWithContext,
    setAssistantContext,
    requestCreateWorkOrder,
  } = useDashboard();
  const [showAddModal, setShowAddModal] = useState(false);
  const [userRole, setUserRole] = useState<string | null>(null);
  const [substations, setSubstations] = useState<SubstationItem[]>([]);
  const [realAssets, setRealAssets] = useState<Asset[]>([]);
  const [assetRefreshKey, setAssetRefreshKey] = useState(0);

  const [kpiCounts, setKpiCounts] = useState({
    total: 0,
    active: 0,
    maintenance: 0,
    fault: 0,
  });

  // Live PostGIS / Haversine spatial radar state
  const [radarRadius, setRadarRadius] = useState(10.0);
  const [gisResults, setGisResults] = useState<SpatialRadiusAssetItem[]>([]);
  const [gisLoading, setGisLoading] = useState(false);
  const [gisError, setGisError] = useState<string | null>(null);
  const [gisLatencyMs, setGisLatencyMs] = useState<number | null>(null);
  const [selectedGisAsset, setSelectedGisAsset] =
    useState<SpatialRadiusAssetItem | null>(null);

  const activeSubstationObj = React.useMemo(
    () => substations.find((s) => s.id === selectedSubstationId) ?? substations[0],
    [substations, selectedSubstationId]
  );

  const radarCenter = React.useMemo(() => {
    const parsed = parseLatLon(activeSubstationObj?.location);
    return {
      lat: parsed?.lat ?? 30.0444,
      lon: parsed?.lon ?? 31.2357,
      label: activeSubstationObj?.name ?? "Cairo North Primary",
    };
  }, [activeSubstationObj]);

  const loadAssetsSummary = useCallback(() => {
    fetchAssetSummary(selectedSubstationId)
      .then((summary) => {
        setKpiCounts({
          total: summary.total,
          active: summary.active,
          maintenance: summary.maintenance,
          fault: summary.fault,
        });
      })
      .catch(() => {});

    fetchAssets({ page: 1, limit: 500, substation_id: selectedSubstationId })
      .then((res) => {
        setRealAssets(res.items);
      })
      .catch(() => {
        // Handled cleanly in empty/error states
      });
  }, [selectedSubstationId]);

  useEffect(() => {
    if (activeTab !== "gis") return;
    let active = true;
    const t0 = typeof performance !== "undefined" ? performance.now() : Date.now();
    setGisLoading(true);
    setGisError(null);
    fetchAssetsInRadius({
      lat: radarCenter.lat,
      lon: radarCenter.lon,
      radius_km: radarRadius,
      substation_id: selectedSubstationId,
    })
      .then((items) => {
        if (!active) return;
        setGisResults(items);
        const t1 = typeof performance !== "undefined" ? performance.now() : Date.now();
        setGisLatencyMs(Math.max(1, Math.round(t1 - t0)));
      })
      .catch((err: unknown) => {
        if (!active) return;
        setGisError(
          err instanceof Error ? err.message : "Failed to query spatial radar API."
        );
      })
      .finally(() => {
        if (active) setGisLoading(false);
      });
    return () => {
      active = false;
    };
  }, [activeTab, radarCenter.lat, radarCenter.lon, radarRadius, selectedSubstationId, assetRefreshKey]);

  useEffect(() => {
    loadAssetsSummary();
  }, [loadAssetsSummary, assetRefreshKey]);

  useEffect(() => {
    getCurrentUser()
      .then((u) => setUserRole(u.role))
      .catch(() => setUserRole(null));
    fetchSubstations()
      .then((list) => setSubstations(list))
      .catch(() => setSubstations([]));
  }, []);

  const handleExportGeoJson = () => {
    const features = realAssets
      .filter((a) => a.location)
      .map((a) => ({
        type: "Feature",
        geometry: {
          type: "Point",
          coordinates: [a.location!.longitude, a.location!.latitude],
        },
        properties: {
          id: a.id,
          asset_id: a.asset_id,
          name: a.name,
          asset_type: a.asset_type,
          status: a.status,
          health_score: a.health_score,
          substation_id: a.substation_id,
        },
      }));
    const blob = new Blob(
      [JSON.stringify({ type: "FeatureCollection", features }, null, 2)],
      { type: "application/geo+json" }
    );
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "gridguard-assets.geojson";
    a.click();
    URL.revokeObjectURL(url);
  };

  useEffect(() => {
    if (!selectedGisAsset) return;
    const asset = selectedGisAsset.asset;
    const isFault = asset.status === "Fault";
    const isMaint = asset.status === "Maintenance";
    const contextQuery = isFault
      ? asset.asset_type === "Switch"
        ? "SF6 gas pressure low alarm trip lockout limit switchgear"
        : `${asset.manufacturer} ${asset.asset_type} fault alarm diagnostics`
      : isMaint
        ? asset.asset_type === "Transformer"
          ? "transformer winding insulation and dielectric oil BDV breakdown test"
          : `${asset.manufacturer} ${asset.asset_type} preventive maintenance check`
        : `${asset.manufacturer} ${asset.asset_type} operation maintenance check`;
    setAssistantContext(
      `${asset.asset_id} · ${asset.manufacturer} (${asset.status})`,
      contextQuery
    );
  }, [selectedGisAsset, setAssistantContext]);

  const activePct =
    kpiCounts.total > 0 ? Math.round((kpiCounts.active / kpiCounts.total) * 100) : 0;

  return (
    <div className="space-y-6">
      {/* Calm Elevated Page Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-4 border-b border-[#E2EAF2]">
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-xs font-bold text-[#1565C0] uppercase tracking-wider mb-1">
            <Layers className="w-3.5 h-3.5 shrink-0" />
            <span>SmartGrid Substation Platform</span>
            <span className="inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#E8F5E9] text-[#2E7D32] normal-case tracking-normal">
              <span className="w-1.5 h-1.5 rounded-full bg-[#2E7D32]" />
              Synced
            </span>
          </div>
          <h2 className="text-xl sm:text-2xl font-extrabold tracking-tight text-[#14243A]">
            {activeTab === "overview" &&
              (userRole === "Engineer"
                ? "Engineer Operations Overview"
                : userRole === "Technician"
                  ? "Technician Field Dashboard"
                  : "Admin Operations Overview")}
            {activeTab === "substations" && "Substations & Grid Zones"}
            {activeTab === "inventory" &&
              (userRole === "Technician"
                ? "Asset Technical Details"
                : "Substation Equipment Explorer")}
            {activeTab === "work-orders" &&
              (userRole === "Technician"
                ? "My Work Orders"
                : "Work Orders & Maintenance Dispatch")}
            {activeTab === "gis" && "Spatial Radar & PostGIS GIS Map"}
            {activeTab === "scada" && "Live SCADA Telemetry Stream"}
            {activeTab === "qa-logs" && "AI Maintenance Assistant Q&A History"}
            {activeTab === "manuals" && "OEM Technical Manuals & K-Base"}
            {activeTab === "audit" && "Immutable Audit Logs & Compliance"}
          </h2>
          <p className="text-xs text-[#526174] mt-0.5">
            {userRole === "Technician"
              ? "Assigned maintenance execution, asset technical references, and grounded AI troubleshooting."
              : "Real-time substation registry, maintenance workflows, grounded AI documentation, and immutable auditing."}
          </p>
        </div>

        {/* Non-wrapping Action Buttons */}
        <div className="flex items-center gap-2.5 shrink-0">
          {userRole !== "Technician" && (
            <button
              type="button"
              onClick={handleExportGeoJson}
              className="flex items-center gap-2 px-4 py-2.5 text-xs font-bold rounded-2xl border border-[#DCE3EC] bg-white text-[#14243A] hover:border-[#1769C2] hover:text-[#1769C2] shadow-sm transition cursor-pointer whitespace-nowrap shrink-0"
            >
              <Download className="w-4 h-4 text-[#526174] shrink-0" />
              <span>Export GeoJSON</span>
            </button>
          )}
          {(!userRole ||
            ["Admin", "SuperAdmin", "Engineer"].includes(userRole)) && (
            <button
              type="button"
              data-testid="open-register-asset-btn"
              onClick={() => setShowAddModal(true)}
              className="flex items-center gap-2 px-4 py-2.5 text-xs font-bold text-white bg-[#1769C2] hover:bg-[#123D78] rounded-2xl shadow-sm transition cursor-pointer whitespace-nowrap shrink-0"
            >
              <PlusCircle className="w-4 h-4 shrink-0" />
              <span>Register Asset</span>
            </button>
          )}
        </div>
      </div>

      {activeTab === "overview" &&
        (userRole === "Engineer" ? (
          <EngineerOverviewPanel />
        ) : userRole === "Technician" ? (
          <TechnicianOverviewPanel />
        ) : (
          <AdminOverviewPanel userRole={userRole} />
        ))}

      {activeTab === "substations" &&
        (userRole === "Technician" ? (
          <div className="p-8 rounded-2xl border border-[#FCA5A5] bg-[#FEF2F2] text-[#B91C1C] text-xs font-bold">
            403 Restricted: Substation administration views require Engineer or Admin privileges.
          </div>
        ) : (
          <SubstationsPanel />
        ))}

      {activeTab === "work-orders" && <WorkOrdersPanel userRole={userRole} />}

      {activeTab === "qa-logs" && <UserQALogPanel />}

      {/* VIEW 1: Asset Inventory */}
      {activeTab === "inventory" && (
        <div className="space-y-6">
          {/* Top KPIs + Clean Spatial Preview */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch">
            <div className="lg:col-span-8">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3.5 h-full">
                {/* 1. Total Grid Assets */}
                <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-white shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#E3F2FD] text-[#1565C0] flex items-center justify-center shrink-0">
                      <Zap className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold block tracking-tight text-[#0D1B2A]">
                        {kpiCounts.total}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">Total Assets</span>
                    </div>
                  </div>
                  <div className="w-full h-6 mt-3">
                    <svg className="w-full h-full overflow-visible" viewBox="0 0 100 24" preserveAspectRatio="none">
                      <path d="M0 16 Q 25 20, 50 10 T 100 13" fill="none" stroke="#1565C0" strokeWidth="2.2" strokeLinecap="round" />
                    </svg>
                  </div>
                </div>

                {/* 2. Active */}
                <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-white shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#E8F5E9] text-[#2E7D32] flex items-center justify-center shrink-0">
                      <CheckCircle2 className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold text-[#2E7D32] block tracking-tight">
                        {kpiCounts.active}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">
                        Active ({activePct}%)
                      </span>
                    </div>
                  </div>
                  <div className="w-full h-6 mt-3">
                    <svg className="w-full h-full overflow-visible" viewBox="0 0 100 24" preserveAspectRatio="none">
                      <path d="M0 18 Q 25 6, 50 15 T 100 8" fill="none" stroke="#2E7D32" strokeWidth="2.2" strokeLinecap="round" />
                    </svg>
                  </div>
                </div>

                {/* 3. Maintenance */}
                <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-white shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#FFF8E1] text-[#E65100] flex items-center justify-center shrink-0">
                      <Wrench className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold text-[#E65100] block tracking-tight">
                        {kpiCounts.maintenance}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">Maintenance</span>
                    </div>
                  </div>
                  <div className="w-full h-6 mt-3">
                    <svg className="w-full h-full overflow-visible" viewBox="0 0 100 24" preserveAspectRatio="none">
                      <path d="M0 16 Q 25 22, 50 12 T 100 11" fill="none" stroke="#F57C00" strokeWidth="2.2" strokeLinecap="round" />
                    </svg>
                  </div>
                </div>

                {/* 4. Critical Faults */}
                <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-white shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#FFEBEE] text-[#C62828] flex items-center justify-center shrink-0">
                      <AlertOctagon className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold text-[#C62828] block tracking-tight">
                        {kpiCounts.fault}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">Fault Alert</span>
                    </div>
                  </div>
                  <div className="w-full h-6 mt-3">
                    <svg className="w-full h-full overflow-visible" viewBox="0 0 100 24" preserveAspectRatio="none">
                      <path d="M0 19 Q 25 18, 50 8 T 100 10" fill="none" stroke="#D32F2F" strokeWidth="2.2" strokeLinecap="round" />
                    </svg>
                  </div>
                </div>
              </div>
            </div>

            {/* 4 Cols: Clean Vector Spatial Radar Card (No noisy stock background) */}
            <div className="lg:col-span-4">
              <div className="relative h-full min-h-[132px] rounded-2xl overflow-hidden shadow-sm border border-[#263240] bg-gradient-to-br from-[#0B1117] via-[#101720] to-[#132238] p-4 flex flex-col justify-between">
                <div className="flex items-center justify-between z-10">
                  <span className="text-[10px] font-mono font-bold text-[#90CAF9] bg-[#1E2631] px-2.5 py-1 rounded-full border border-[#2D3A4B]">
                    PostGIS Zone · 220kV
                  </span>
                  <button
                    onClick={() => setActiveTab("gis")}
                    className="bg-[#64B5F6] hover:bg-[#90CAF9] text-[#0D1B2A] text-[11px] font-extrabold px-3 py-1 rounded-full shadow-sm flex items-center gap-1.5 transition cursor-pointer"
                  >
                    <Compass className="w-3.5 h-3.5" />
                    Open Radar
                  </button>
                </div>

                {/* Clean Vector Radar Center */}
                <div className="relative flex items-center justify-center py-3 pointer-events-none">
                  <div className="absolute w-16 h-16 rounded-full border border-[#64B5F6]/40 animate-ping" />
                  <div className="absolute w-28 h-28 rounded-full border border-[#64B5F6]/20" />
                  <div className="flex items-center gap-2 px-3 py-1 rounded-full bg-[#131B24]/95 border border-[#64B5F6]/40 text-xs font-bold text-white shadow">
                    <MapPin className="w-3.5 h-3.5 text-[#64B5F6]" />
                    <span>{radarCenter.label}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Asset Inventory Table */}
          <AssetTable
            refreshKey={assetRefreshKey}
            onAssetsMutated={() => setAssetRefreshKey((k) => k + 1)}
            userRole={userRole}
          />
        </div>
      )}

      {/* VIEW 2: Spatial Radar & GIS Map */}
      {activeTab === "gis" && (
        <div className="p-5 sm:p-6 rounded-3xl border border-[#E2EAF2] bg-white shadow-[0_2px_14px_-2px_rgba(13,27,42,0.06)] space-y-6">
          {/* Header & Radius Controls */}
          <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 pb-4 border-b border-[#EEF3FA]">
            <div>
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-xl bg-[#E3F2FD] text-[#1565C0] flex items-center justify-center shrink-0">
                  <Compass className="w-5 h-5" />
                </div>
                <h3 className="text-lg font-extrabold text-[#0D1B2A]">
                  PostGIS Spatial Proximity Radar (SRID 4326)
                </h3>
              </div>
              <p className="text-xs text-[#546E7A] mt-1">
                Live spatial query centered on{" "}
                <span className="font-bold text-[#14243A]">{radarCenter.label}</span>{" "}
                <code className="font-mono font-bold text-[#1565C0]">
                  ({radarCenter.lat.toFixed(4)}° N, {radarCenter.lon.toFixed(4)}° E)
                </code>
                .
              </p>
            </div>

            <div className="flex flex-col sm:flex-row sm:items-center gap-3">
              <div className="flex items-center gap-1 bg-[#F4F7FC] p-1.5 rounded-2xl border border-[#E2EAF2]">
                <span className="text-[11px] font-bold text-[#546E7A] px-2">Presets:</span>
                {[2, 5, 10, 25, 50].map((preset) => (
                  <button
                    key={preset}
                    onClick={() => setRadarRadius(preset)}
                    className={`px-2.5 py-1 text-xs font-mono font-bold rounded-xl transition cursor-pointer ${
                      radarRadius === preset
                        ? "bg-[#1565C0] text-white shadow-sm"
                        : "text-[#546E7A] hover:text-[#0D47A1] hover:bg-white"
                    }`}
                  >
                    {preset}km
                  </button>
                ))}
              </div>

              <div className="flex items-center gap-3 bg-[#F4F7FC] px-3.5 py-2 rounded-2xl border border-[#E2EAF2]">
                <span className="text-xs font-semibold text-[#546E7A]">Radius:</span>
                <span className="font-mono font-extrabold text-[#1565C0] text-sm min-w-[52px]">
                  {radarRadius.toFixed(1)} km
                </span>
                <input
                  type="range"
                  min="1"
                  max="50"
                  step="0.5"
                  value={radarRadius}
                  onChange={(e) => setRadarRadius(parseFloat(e.target.value))}
                  className="w-32 accent-[#1565C0] cursor-pointer"
                />
              </div>
            </div>
          </div>

          {/* Industrial Dark Radar Scope with Power-Scale Radial Spread (Prevents Inner Label Crowding) */}
          <div className="relative h-[460px] rounded-3xl bg-gradient-to-b from-[#0B1117] via-[#101720] to-[#0B1117] border border-[#263240] overflow-hidden flex items-center justify-center shadow-lg">
            {/* Distance Range Rings */}
            <div className="absolute w-[88%] h-[88%] rounded-full border border-[#64B5F6]/15 flex items-center justify-center pointer-events-none">
              <span className="absolute top-2 right-1/2 translate-x-1/2 text-[9px] font-mono text-[#94A3B8]">
                50 km boundary
              </span>
            </div>
            <div className="absolute w-[70%] h-[70%] rounded-full border border-[#64B5F6]/15 pointer-events-none" />
            <div className="absolute w-[50%] h-[50%] rounded-full border border-[#64B5F6]/20 pointer-events-none" />
            <div className="absolute w-[30%] h-[30%] rounded-full border border-[#64B5F6]/25 pointer-events-none" />

            {/* Crosshairs */}
            <div className="absolute inset-x-0 top-1/2 h-px bg-[#64B5F6]/15 pointer-events-none" />
            <div className="absolute inset-y-0 left-1/2 w-px bg-[#64B5F6]/15 pointer-events-none" />

            {/* Radar Sweep */}
            <div
              className="absolute w-[88%] h-[88%] rounded-full pointer-events-none origin-center animate-[spin_6s_linear_infinite]"
              style={{
                background:
                  "conic-gradient(from 0deg, transparent 0deg, transparent 295deg, rgba(100,181,246,0.16) 360deg)",
              }}
            />

            {/* Dynamic Query Envelope (Matched to power scale) */}
            {(() => {
              const ringPct = Math.min(92, Math.max(16, Math.pow(radarRadius / 50, 0.55) * 88));
              return (
                <div
                  className="absolute rounded-full border-2 border-[#64B5F6] bg-[#1E88E5]/10 shadow-[0_0_28px_rgba(100,181,246,0.22)] transition-all duration-300 pointer-events-none flex items-center justify-center"
                  style={{ width: `${ringPct}%`, height: `${ringPct}%` }}
                >
                  <div className="absolute -top-3.5 left-1/2 -translate-x-1/2 text-[10px] font-mono font-bold text-[#0D1B2A] bg-[#64B5F6] px-2.5 py-0.5 rounded-full shadow-md whitespace-nowrap">
                    Active Query: {radarRadius.toFixed(1)} km
                  </div>
                </div>
              );
            })()}

            {/* Hub Center */}
            <div className="absolute z-20 flex flex-col items-center pointer-events-none">
              <div className="w-7 h-7 rounded-full bg-[#1565C0] border-2 border-white flex items-center justify-center shadow-lg">
                <Zap className="w-3.5 h-3.5 text-white fill-white" />
              </div>
              <span className="mt-1 text-[10px] font-bold text-white bg-[#131B24]/95 px-2 py-0.5 rounded-full border border-[#64B5F6]/50 font-mono whitespace-nowrap">
                {radarCenter.label}
              </span>
            </div>

            {/* Real Spatial Assets from GET /assets/spatial/radius */}
            {gisResults.map((item) => {
              const asset = item.asset;
              const lat = asset.location?.latitude ?? radarCenter.lat;
              const lon = asset.location?.longitude ?? radarCenter.lon;
              const bearingDeg = computeBearingDeg(radarCenter.lat, radarCenter.lon, lat, lon);
              const rad = ((bearingDeg - 90) * Math.PI) / 180;
              const normalizedRatio = Math.min(1, item.distance_km / Math.max(radarRadius, 1));
              const offsetPercent = Math.min(
                43,
                Math.max(14, Math.pow(normalizedRatio, 0.65) * 42)
              );
              const leftPercent = 50 + offsetPercent * Math.cos(rad);
              const topPercent = 50 + offsetPercent * Math.sin(rad);
              const isSelected = selectedGisAsset?.asset.id === asset.id;
              const labelAbove = Math.sin(rad) < -0.25;

              return (
                <button
                  key={asset.id}
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setSelectedGisAsset(item);
                  }}
                  style={{ left: `${leftPercent}%`, top: `${topPercent}%` }}
                  className={`absolute -translate-x-1/2 -translate-y-1/2 z-20 p-2 -m-2 cursor-pointer transition-all duration-300 group focus:outline-none ${
                    isSelected ? "scale-110 z-30" : ""
                  }`}
                  title={`Click to inspect ${asset.asset_id} (${asset.status})`}
                >
                  <div className="relative flex items-center justify-center">
                    {asset.status === "Fault" && (
                      <div className="absolute w-7 h-7 rounded-full bg-[#EF5350]/60 animate-ping" />
                    )}
                    {isSelected && (
                      <div className="absolute w-7 h-7 rounded-full border-2 border-[#64B5F6] animate-spin" />
                    )}
                    <div
                      className={`w-3.5 h-3.5 rounded-full border-2 border-white shadow-lg transition-transform group-hover:scale-125 ${
                        asset.status === "Active"
                          ? "bg-[#4CAF50]"
                          : asset.status === "Maintenance"
                          ? "bg-[#FFA726]"
                          : "bg-[#EF5350]"
                      }`}
                    />
                  </div>

                  {/* Positioned Asset Label */}
                  <div
                    className={`absolute left-1/2 -translate-x-1/2 whitespace-nowrap ${
                      labelAbove ? "bottom-5" : "top-5"
                    }`}
                  >
                    <span
                      className={`text-[10px] font-mono px-2 py-0.5 rounded-lg border shadow-md font-bold flex items-center gap-1 transition ${
                        asset.status === "Fault"
                          ? "bg-[#C62828] text-white border-[#EF9A9A]"
                          : "bg-[#131B24] text-white border-[#64B5F6]/60 group-hover:border-[#64B5F6]"
                      }`}
                    >
                      <span>{asset.asset_id}</span>
                      <span className={asset.status === "Fault" ? "text-[#FFCDD2]" : "text-[#64B5F6]"}>
                        ({item.distance_km.toFixed(1)}km)
                      </span>
                    </span>
                  </div>
                </button>
              );
            })}

            {/* Query Stats Pill */}
            <div className="absolute bottom-3 left-3 bg-[#131B24]/95 border border-[#263240] px-3 py-1 rounded-full text-[11px] font-mono text-white flex items-center gap-2">
              <span className={`w-2 h-2 rounded-full ${gisLoading ? "bg-[#FFB74D] animate-pulse" : "bg-[#4CAF50]"}`} />
              <span>{gisLoading ? "Querying API..." : "Matched:"}</span>
              <span className="text-[#64B5F6] font-bold">
                {gisResults.length} within {radarRadius.toFixed(1)} km
              </span>
            </div>

            <div className="hidden sm:block absolute bottom-3 right-3 bg-[#131B24]/95 border border-[#263240] px-3 py-1 rounded-full text-[11px] font-mono text-[#CBD5E1]">
              Center: {radarCenter.lat.toFixed(4)}° N, {radarCenter.lon.toFixed(4)}° E
            </div>
          </div>

          {gisError && (
            <div className="p-3.5 rounded-2xl border border-[#FCA5A5] bg-[#FEE2E2] text-[#B91C1C] text-xs font-semibold">
              {gisError}
            </div>
          )}

          {/* Wrapped Live Spatial SQL Box */}
          <div className="p-4 rounded-2xl bg-[#101720] border border-[#263240] space-y-2.5">
            <div className="flex flex-wrap items-center justify-between text-xs font-mono pb-2 border-b border-[#263240] gap-2">
              <div className="flex items-center gap-2 text-[#64B5F6]">
                <Crosshair className="w-4 h-4" />
                <span className="font-bold">Live Spatial Query (/assets/spatial/radius):</span>
              </div>
              <div className="flex items-center gap-4 text-[#CBD5E1] text-[11px]">
                <span>API Latency: <strong className="text-[#81C784]">{gisLatencyMs !== null ? `${gisLatencyMs} ms` : "—"}</strong></span>
                <span>Area: <strong className="text-[#64B5F6]">{(Math.PI * Math.pow(radarRadius, 2)).toFixed(1)} km²</strong></span>
              </div>
            </div>
            <pre className="text-[11px] font-mono text-[#E2E8F0] whitespace-pre-wrap break-words p-3 bg-[#131B24] rounded-xl border border-[#263240] leading-relaxed">
              {`SELECT id, asset_id, name, asset_type, ROUND(ST_Distance(geom, ST_MakePoint(${radarCenter.lon.toFixed(4)}, ${radarCenter.lat.toFixed(4)})::geography)/1000, 2) AS distance_km\nFROM assets\nWHERE ST_DWithin(geom, ST_MakePoint(${radarCenter.lon.toFixed(4)}, ${radarCenter.lat.toFixed(4)})::geography, ${(radarRadius * 1000).toFixed(0)})${selectedSubstationId ? ` AND substation_id = ${selectedSubstationId}` : ""}\nORDER BY distance_km ASC;`}
            </pre>
          </div>

          {/* Real Selected Asset Spatial Inspection Modal */}
          {selectedGisAsset && (() => {
            const target = selectedGisAsset.asset;
            return (
              <>
                <div
                  onClick={() => setSelectedGisAsset(null)}
                  className="fixed inset-0 z-40 bg-[#0D1B2A]/45 backdrop-blur-[2px] cursor-pointer"
                />

                <div
                  onClick={(e) => e.stopPropagation()}
                  className="fixed top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 z-50 w-[94%] max-w-lg max-h-[85vh] overflow-y-auto rounded-3xl border border-[#263240] bg-[#0B1117] text-white shadow-2xl overflow-hidden"
                >
                  <div className="px-5 py-3.5 bg-[#64B5F6] text-[#0D1B2A] flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-xs font-extrabold">{target.asset_id}</span>
                      <span
                        className={`text-[10px] font-extrabold px-2 py-0.5 rounded-full ${
                          target.status === "Fault"
                            ? "bg-[#C62828] text-white"
                            : target.status === "Maintenance"
                            ? "bg-[#E65100] text-white"
                            : "bg-[#2E7D32] text-white"
                        }`}
                      >
                        {target.status.toUpperCase()}
                      </span>
                    </div>
                    <button
                      onClick={() => setSelectedGisAsset(null)}
                      className="p-1 rounded-xl hover:bg-[#0D1B2A]/10 transition cursor-pointer"
                      title="Close"
                    >
                      <X className="w-5 h-5" />
                    </button>
                  </div>

                  <div className="p-5 space-y-4">
                    <div className="p-4 rounded-2xl bg-[#131B24] border border-[#263240]">
                      <h3 className="text-sm font-bold text-white leading-snug">
                        {target.name}
                      </h3>
                      <p className="text-xs text-[#64B5F6] mt-1 font-medium">
                        {target.manufacturer}
                        {target.voltage_rating_kv ? ` • ${target.voltage_rating_kv} kV` : ""}
                      </p>
                    </div>

                    <div className="p-4 rounded-2xl bg-[#131B24] border border-[#263240] space-y-3 text-xs">
                      <div className="flex items-center justify-between">
                        <span className="text-[#94A3B8]">Proximity Distance</span>
                        <span className="font-mono font-bold text-[#64B5F6]">
                          {selectedGisAsset.distance_km.toFixed(2)} km
                        </span>
                      </div>
                      <div className="flex items-center justify-between">
                        <span className="text-[#94A3B8]">Health Index</span>
                        <span
                          className={`font-mono font-bold ${
                            target.health_score >= 80
                              ? "text-[#81C784]"
                              : target.health_score >= 60
                              ? "text-[#FFB74D]"
                              : "text-[#EF5350]"
                          }`}
                        >
                          {target.health_score.toFixed(0)}%
                        </span>
                      </div>
                      {target.location && (
                        <div className="flex items-center justify-between">
                          <span className="text-[#94A3B8]">GPS Coordinates</span>
                          <span className="font-mono font-semibold text-white">
                            {target.location.latitude.toFixed(4)}° N, {target.location.longitude.toFixed(4)}° E
                          </span>
                        </div>
                      )}
                    </div>

                    <div className="flex flex-wrap gap-2">
                      {(!userRole || ["Admin", "SuperAdmin", "Engineer"].includes(userRole)) && (
                        <button
                          type="button"
                          onClick={() => {
                            const code = target.asset_id;
                            setSelectedGisAsset(null);
                            requestCreateWorkOrder(code);
                          }}
                          className="flex-1 py-2.5 px-3 rounded-2xl border border-[#64B5F6]/50 bg-[#131B24] hover:bg-[#1E2631] text-[#90CAF9] font-bold text-xs flex items-center justify-center gap-1.5 transition cursor-pointer"
                        >
                          <Wrench className="w-3.5 h-3.5" />
                          <span>Create Work Order</span>
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => {
                          const queryText =
                            target.status === "Fault"
                              ? `${target.manufacturer} ${target.asset_type} fault diagnostics`
                              : `${target.manufacturer} ${target.asset_type} maintenance inspection`;
                          setSelectedGisAsset(null);
                          openAssistantWithContext({
                            assetId: target.id,
                            label: `${target.asset_id} · ${target.manufacturer} (${target.status})`,
                            contextQuery: queryText,
                            autoAskQuery: queryText,
                          });
                        }}
                        className="flex-1 py-2.5 px-3 rounded-2xl bg-[#64B5F6] hover:bg-[#90CAF9] text-[#0D1B2A] font-extrabold text-xs flex items-center justify-center gap-1.5 transition cursor-pointer"
                      >
                        <Sparkles className="w-3.5 h-3.5" />
                        <span>Ask AI Assistant</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setSearchQuery(target.asset_id);
                          setSelectedGisAsset(null);
                          setActiveTab("inventory");
                        }}
                        className="py-2.5 px-3 rounded-2xl bg-[#131B24] hover:bg-[#1E2631] border border-[#334155] text-white font-bold text-xs transition cursor-pointer"
                      >
                        Inventory
                      </button>
                    </div>
                  </div>
                </div>
              </>
            );
          })()}

          {/* Real In-Radius Assets Table */}
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <h4 className="text-xs font-bold uppercase tracking-wider text-[#546E7A]">
                Assets Within {radarRadius.toFixed(1)} km ({gisResults.length} Found)
              </h4>
              <span className="text-xs text-[#1565C0] font-mono font-bold">
                Sorted by Proximity ASC
              </span>
            </div>

            <div className="overflow-x-auto rounded-2xl border border-[#E2EAF2] bg-white">
              <table className="w-full text-left text-xs">
                <thead className="font-bold border-b border-[#E2EAF2] bg-[#F8FAFC] text-[#546E7A] text-[11px] uppercase tracking-wider">
                  <tr>
                    <th className="py-3 px-3 whitespace-nowrap">Asset ID</th>
                    <th className="py-3 px-3 whitespace-nowrap">Equipment</th>
                    <th className="py-3 px-3 whitespace-nowrap hidden md:table-cell">Type</th>
                    <th className="py-3 px-3 whitespace-nowrap">Distance</th>
                    <th className="py-3 px-3 whitespace-nowrap hidden xl:table-cell">Coordinates</th>
                    <th className="py-3 px-3 whitespace-nowrap">Health</th>
                    <th className="py-3 px-3 whitespace-nowrap">Status</th>
                    <th className="py-3 px-3 text-right whitespace-nowrap">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#EEF3FA] font-mono bg-white">
                  {gisLoading && gisResults.length === 0 ? (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-[#546E7A] font-sans">
                        Querying spatial asset locations...
                      </td>
                    </tr>
                  ) : gisResults.length === 0 ? (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-[#546E7A] font-sans">
                        No geolocated electrical assets found within {radarRadius} km. Expand the radius slider or register GPS coordinates on your assets.
                      </td>
                    </tr>
                  ) : (
                    gisResults.map((item) => {
                      const asset = item.asset;
                      return (
                        <tr
                          key={asset.id}
                          onClick={() => setSelectedGisAsset(item)}
                          className="transition cursor-pointer hover:bg-[#F4F7FC]"
                        >
                          <td className="py-3 px-3 font-bold text-[#0D47A1] whitespace-nowrap">{asset.asset_id}</td>
                          <td className="py-3 px-3 font-sans font-bold text-[#0D1B2A] max-w-[200px]">
                            <div className="truncate">{asset.name}</div>
                            <span className="block text-[10px] text-[#546E7A] font-mono font-normal truncate">
                              {asset.manufacturer}
                            </span>
                          </td>
                          <td className="py-3 px-3 font-sans text-[#546E7A] hidden md:table-cell whitespace-nowrap">
                            {asset.asset_type}
                          </td>
                          <td className="py-3 px-3 font-bold text-[#1565C0] whitespace-nowrap">
                            {item.distance_km.toFixed(2)} km
                          </td>
                          <td className="py-3 px-3 text-[#546E7A] text-[11px] hidden xl:table-cell whitespace-nowrap">
                            {asset.location
                              ? `${asset.location.latitude.toFixed(4)}°N, ${asset.location.longitude.toFixed(4)}°E`
                              : "—"}
                          </td>
                          <td className="py-3 px-3 whitespace-nowrap">
                            <div className="flex items-center gap-2">
                              <div className="w-12 h-2 rounded-full overflow-hidden bg-[#EEF3FA]">
                                <div
                                  className={`h-full rounded-full ${
                                    asset.health_score >= 85
                                      ? "bg-[#2E7D32]"
                                      : asset.health_score >= 60
                                      ? "bg-[#F57C00]"
                                      : "bg-[#D32F2F]"
                                  }`}
                                  style={{ width: `${asset.health_score}%` }}
                                />
                              </div>
                              <span className="text-[11px] font-bold text-[#0D1B2A]">
                                {asset.health_score.toFixed(0)}%
                              </span>
                            </div>
                          </td>
                          <td className="py-3 px-3 whitespace-nowrap">
                            <span
                              className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-bold font-sans border ${
                                asset.status === "Active"
                                  ? "bg-[#E8F5E9] text-[#2E7D32] border-[#A5D6A7]"
                                  : asset.status === "Maintenance"
                                  ? "bg-[#FFF8E1] text-[#E65100] border-[#FFCC80]"
                                  : "bg-[#FFEBEE] text-[#C62828] border-[#EF9A9A]"
                              }`}
                            >
                              {asset.status}
                            </span>
                          </td>
                          <td className="py-3 px-3 text-right whitespace-nowrap">
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                setSelectedGisAsset(item);
                              }}
                              className="px-3 py-1 text-[11px] font-sans font-bold rounded-xl transition bg-[#E3F2FD] text-[#0D47A1] hover:bg-[#1565C0] hover:text-white cursor-pointer"
                            >
                              Inspect
                            </button>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* VIEW 3: Live SCADA Telemetry Stream */}
      {activeTab === "scada" && <TelemetryPanel userRole={userRole} />}

      {/* VIEW 5: OEM K-Base */}
      {activeTab === "manuals" && <OemKnowledgeBasePanel userRole={userRole} />}

      {/* VIEW 6: Immutable Admin Audit Logs (Strict Admin-Only UI Guard) */}
      {activeTab === "audit" &&
        (userRole === "Admin" || userRole === "SuperAdmin" ? (
          <AuditLogsPanel />
        ) : (
          <div className="p-8 rounded-2xl border border-[#FCA5A5] bg-[#FEF2F2] text-[#B91C1C] text-xs font-bold">
            403 Restricted: Immutable system audit logs are strictly limited to Administrator accounts.
          </div>
        ))}

      {/* Register Asset Modal (Real POST /assets) */}
      {showAddModal && (
        <AssetFormModal
          mode="create"
          substations={substations}
          defaultSubstationId={selectedSubstationId}
          onClose={() => setShowAddModal(false)}
          onSaved={() => {
            setShowAddModal(false);
            setAssetRefreshKey((k) => k + 1);
            setActiveTab("inventory");
          }}
        />
      )}
    </div>
  );
}
