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
import { GisMapPanel } from "../../components/gis/GisMapPanel";
import type { GisAssetAlertSummary } from "../../components/gis/GisLeafletMap";
import {
  Asset,
  fetchAssets,
  fetchAssetSummary,
  SpatialRadiusAssetItem,
} from "../../lib/api/assets";
import { getCurrentUser } from "../../lib/api/auth";
import { fetchSubstations, SubstationItem } from "../../lib/api/substations";
import { useDashboard } from "../../components/layout/DashboardContext";
import {
  Layers,
  PlusCircle,
  AlertOctagon,
  CheckCircle2,
  Wrench,
  Download,
  MapPin,
  Zap,
  Compass,
} from "lucide-react";

export default function AssetsPage() {
  const { activeTab, setActiveTab, selectedSubstationId } = useDashboard();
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

  // Synced filtered GIS results for scoped GeoJSON export when activeTab === "gis"
  const [gisFilteredItems, setGisFilteredItems] = useState<SpatialRadiusAssetItem[]>([]);
  const [gisAlertsByCode, setGisAlertsByCode] = useState<
    Record<string, GisAssetAlertSummary>
  >({});
  const [inventoryStatusFilter, setInventoryStatusFilter] = useState<string>("ALL");

  const activeSubstationObj = React.useMemo(
    () => substations.find((s) => s.id === selectedSubstationId) ?? substations[0],
    [substations, selectedSubstationId]
  );

  const radarCenterLabel = activeSubstationObj?.name ?? "Cairo North Primary";

  const handleGisFilteredChange = useCallback(
    (
      items: SpatialRadiusAssetItem[],
      alertsMap: Record<string, GisAssetAlertSummary>
    ) => {
      setGisFilteredItems(items);
      setGisAlertsByCode(alertsMap);
    },
    []
  );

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
    const useScopedGis = activeTab === "gis";
    const features = useScopedGis
      ? gisFilteredItems
          .filter((item) => item.asset.location)
          .map((item) => {
            const a = item.asset;
            const alertSummary = gisAlertsByCode[a.asset_id];
            return {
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
                manufacturer: a.manufacturer,
                status: a.status,
                health_score: a.health_score,
                substation_id: a.substation_id,
                distance_km: Number(item.distance_km.toFixed(3)),
                active_alerts: alertSummary?.count ?? 0,
                max_alert_severity: alertSummary?.maxSeverity ?? null,
              },
            };
          })
      : realAssets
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
    a.download = useScopedGis
      ? "gridguard-gis-filtered-assets.geojson"
      : "gridguard-assets.geojson";
    a.click();
    URL.revokeObjectURL(url);
  };

  const activePct =
    kpiCounts.total > 0 ? Math.round((kpiCounts.active / kpiCounts.total) * 100) : 0;
  const maintPct =
    kpiCounts.total > 0
      ? Math.round((kpiCounts.maintenance / kpiCounts.total) * 100)
      : 0;
  const faultPct =
    kpiCounts.total > 0 ? Math.round((kpiCounts.fault / kpiCounts.total) * 100) : 0;
  const geolocatedCount = React.useMemo(
    () => realAssets.filter((a) => Boolean(a.location)).length,
    [realAssets]
  );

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
            {activeTab === "gis" && "Interactive GIS Map & Spatial Radar"}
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
              data-testid="export-geojson-btn"
              onClick={handleExportGeoJson}
              className="flex items-center gap-2 px-4 py-2.5 text-xs font-bold rounded-2xl border border-[#DCE3EC] bg-white text-[#14243A] hover:border-[#1769C2] hover:text-[#1769C2] shadow-sm transition cursor-pointer whitespace-nowrap shrink-0"
            >
              <Download className="w-4 h-4 text-[#526174] shrink-0" />
              <span>
                {activeTab === "gis" ? "Export GIS GeoJSON" : "Export GeoJSON"}
              </span>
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
          {/* Interactive Clickable KPI Filter Cards + Clean GIS Quick-Launch Card */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch">
            <div className="lg:col-span-8">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3.5 h-full">
                {/* 1. Total Grid Assets */}
                <button
                  type="button"
                  data-testid="kpi-filter-ALL"
                  onClick={() => setInventoryStatusFilter("ALL")}
                  className={`p-4 rounded-2xl border bg-white text-left shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between transition cursor-pointer ${
                    inventoryStatusFilter === "ALL"
                      ? "border-[#1565C0] ring-2 ring-[#1565C0]/20"
                      : "border-[#E2EAF2] hover:border-[#1565C0]/50"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#E3F2FD] text-[#1565C0] flex items-center justify-center shrink-0">
                      <Zap className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold block tracking-tight text-[#0D1B2A]">
                        {kpiCounts.total}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">
                        Total Assets
                      </span>
                    </div>
                  </div>
                  <div className="mt-3 space-y-1">
                    <div className="flex items-center justify-between text-[10px] font-semibold text-[#546E7A]">
                      <span>All Statuses</span>
                      <span className="font-mono font-bold text-[#1565C0]">100%</span>
                    </div>
                    <div className="w-full h-1.5 rounded-full bg-[#EEF3FA] overflow-hidden">
                      <div className="h-full rounded-full bg-[#1565C0] w-full" />
                    </div>
                  </div>
                </button>

                {/* 2. Active */}
                <button
                  type="button"
                  data-testid="kpi-filter-Active"
                  onClick={() =>
                    setInventoryStatusFilter((prev) =>
                      prev === "Active" ? "ALL" : "Active"
                    )
                  }
                  className={`p-4 rounded-2xl border bg-white text-left shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between transition cursor-pointer ${
                    inventoryStatusFilter === "Active"
                      ? "border-[#2E7D32] ring-2 ring-[#2E7D32]/20"
                      : "border-[#E2EAF2] hover:border-[#2E7D32]/50"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#E8F5E9] text-[#2E7D32] flex items-center justify-center shrink-0">
                      <CheckCircle2 className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold text-[#2E7D32] block tracking-tight">
                        {kpiCounts.active}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">
                        Active
                      </span>
                    </div>
                  </div>
                  <div className="mt-3 space-y-1">
                    <div className="flex items-center justify-between text-[10px] font-semibold text-[#546E7A]">
                      <span>Operational</span>
                      <span className="font-mono font-bold text-[#2E7D32]">
                        {activePct}%
                      </span>
                    </div>
                    <div className="w-full h-1.5 rounded-full bg-[#E8F5E9] overflow-hidden">
                      <div
                        className="h-full rounded-full bg-[#2E7D32] transition-all duration-500"
                        style={{ width: `${activePct}%` }}
                      />
                    </div>
                  </div>
                </button>

                {/* 3. Maintenance */}
                <button
                  type="button"
                  data-testid="kpi-filter-Maintenance"
                  onClick={() =>
                    setInventoryStatusFilter((prev) =>
                      prev === "Maintenance" ? "ALL" : "Maintenance"
                    )
                  }
                  className={`p-4 rounded-2xl border bg-white text-left shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between transition cursor-pointer ${
                    inventoryStatusFilter === "Maintenance"
                      ? "border-[#E65100] ring-2 ring-[#E65100]/20"
                      : "border-[#E2EAF2] hover:border-[#E65100]/50"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#FFF8E1] text-[#E65100] flex items-center justify-center shrink-0">
                      <Wrench className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold text-[#E65100] block tracking-tight">
                        {kpiCounts.maintenance}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">
                        Maintenance
                      </span>
                    </div>
                  </div>
                  <div className="mt-3 space-y-1">
                    <div className="flex items-center justify-between text-[10px] font-semibold text-[#546E7A]">
                      <span>Scheduled</span>
                      <span className="font-mono font-bold text-[#E65100]">
                        {maintPct}%
                      </span>
                    </div>
                    <div className="w-full h-1.5 rounded-full bg-[#FFF8E1] overflow-hidden">
                      <div
                        className="h-full rounded-full bg-[#F57C00] transition-all duration-500"
                        style={{ width: `${maintPct}%` }}
                      />
                    </div>
                  </div>
                </button>

                {/* 4. Critical Faults */}
                <button
                  type="button"
                  data-testid="kpi-filter-Fault"
                  onClick={() =>
                    setInventoryStatusFilter((prev) =>
                      prev === "Fault" ? "ALL" : "Fault"
                    )
                  }
                  className={`p-4 rounded-2xl border bg-white text-left shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between transition cursor-pointer ${
                    inventoryStatusFilter === "Fault"
                      ? "border-[#C62828] ring-2 ring-[#C62828]/20"
                      : "border-[#E2EAF2] hover:border-[#C62828]/50"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#FFEBEE] text-[#C62828] flex items-center justify-center shrink-0">
                      <AlertOctagon className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold text-[#C62828] block tracking-tight">
                        {kpiCounts.fault}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">
                        Fault Alert
                      </span>
                    </div>
                  </div>
                  <div className="mt-3 space-y-1">
                    <div className="flex items-center justify-between text-[10px] font-semibold text-[#546E7A]">
                      <span>Critical Share</span>
                      <span className="font-mono font-bold text-[#C62828]">
                        {faultPct}%
                      </span>
                    </div>
                    <div className="w-full h-1.5 rounded-full bg-[#FFEBEE] overflow-hidden">
                      <div
                        className="h-full rounded-full bg-[#D32F2F] transition-all duration-500"
                        style={{ width: `${faultPct}%` }}
                      />
                    </div>
                  </div>
                </button>
              </div>
            </div>

            {/* 4 Cols: Light Enterprise GIS Quick-Launch Card */}
            <div className="lg:col-span-4">
              <div className="relative h-full min-h-[132px] rounded-2xl overflow-hidden shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] border border-[#CFE0F5] bg-gradient-to-br from-[#EFF6FF] via-[#FFFFFF] to-[#E3F2FD] p-4 flex flex-col justify-between">
                <div className="flex items-center justify-between gap-2 z-10">
                  <span className="text-[10px] font-mono font-bold text-[#0D47A1] bg-white/90 px-2.5 py-1 rounded-full border border-[#BBDEFB]">
                    PostGIS SRID 4326 · {geolocatedCount}/{kpiCounts.total || realAssets.length} GPS
                  </span>
                  <button
                    type="button"
                    onClick={() => setActiveTab("gis")}
                    className="bg-[#1565C0] hover:bg-[#0D47A1] text-white text-[11px] font-extrabold px-3 py-1.5 rounded-xl shadow-sm flex items-center gap-1.5 transition cursor-pointer whitespace-nowrap"
                  >
                    <Compass className="w-3.5 h-3.5" />
                    Open GIS Map
                  </button>
                </div>

                <div className="mt-3 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <div className="w-9 h-9 rounded-xl bg-[#1565C0]/10 text-[#1565C0] flex items-center justify-center shrink-0">
                      <MapPin className="w-4 h-4" />
                    </div>
                    <div className="min-w-0">
                      <p className="text-xs font-extrabold text-[#0D1B2A] truncate">
                        {radarCenterLabel}
                      </p>
                      <p className="text-[11px] text-[#546E7A] truncate">
                        Interactive Leaflet map with live alert halos
                      </p>
                    </div>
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
            statusFilter={inventoryStatusFilter}
            onStatusFilterChange={setInventoryStatusFilter}
          />
        </div>
      )}

      {/* VIEW 2: Interactive Leaflet GIS Map & Spatial Radius Engine */}
      {activeTab === "gis" && (
        <GisMapPanel
          substations={substations}
          realAssets={realAssets}
          userRole={userRole}
          refreshKey={assetRefreshKey}
          onFilteredResultsChange={handleGisFilteredChange}
        />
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
