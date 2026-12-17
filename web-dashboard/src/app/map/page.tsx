"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  BellRing,
  CheckCircle2,
  CloudDownload,
  Compass,
  Cpu,
  Gauge,
  Layers,
  MapPin,
  Maximize2,
  Radio,
  RefreshCw,
  Search,
  Smartphone,
  Sparkles,
  Thermometer,
  Wrench,
  X,
  Zap,
} from "lucide-react";
import { Asset, AssetType, fetchAssets } from "../../lib/api/assets";
import { getCurrentUser } from "../../lib/api/auth";
import { fetchSyncLogs, SyncLogEntry } from "../../lib/api/sync";
import {
  fetchLatestTelemetry,
  fetchLiveAlerts,
  fetchTelemetryAlerts,
  LiveAlertPayload,
  subscribeAlertWebSocket,
  TelemetryReading,
} from "../../lib/api/telemetry";
import { useDashboard } from "../../components/layout/DashboardContext";
import {
  MapAssetNode,
  MapPinTier,
  resolveMapPinTier,
} from "../../components/map/AssetMarker";
import type { TerritoryTileLayer } from "../../components/map/GisMap";

const GisMap = dynamic(() => import("../../components/map/GisMap"), {
  ssr: false,
  loading: () => (
    <div className="w-full h-full min-h-[540px] rounded-2xl bg-[#0F172A] border border-[#1E293B] flex flex-col items-center justify-center gap-2 text-[#94A3B8] text-xs font-mono">
      <Compass className="w-6 h-6 text-[#64B5F6] animate-spin" />
      <span>Initializing React-Leaflet MarkerCluster Engine...</span>
    </div>
  ),
});

const ASSET_TYPES: Array<"ALL" | AssetType> = [
  "ALL",
  "Transformer",
  "Switch",
  "Cable",
  "Meter",
  "Pole",
];

const CORRIDOR_HUBS = [
  { name: "Cairo North 220kV", lat: 30.0644, lon: 31.2457, subId: 1 },
  { name: "Giza West 220kV", lat: 30.0131, lon: 31.1589, subId: 1 },
  { name: "10th of Ramadan HV", lat: 30.2989, lon: 31.7421, subId: 1 },
  { name: "Tanta Delta Tie", lat: 30.7865, lon: 31.0004, subId: 1 },
  { name: "Sadat Industrial Grid", lat: 30.3811, lon: 30.5256, subId: 2 },
  { name: "Alexandria West 132kV", lat: 31.1951, lon: 29.9097, subId: 2 },
];

/**
 * Deterministic generator producing 1,200 realistic utility territory asset coordinates
 * across Egyptian HV transmission corridors to benchmark & showcase smooth 1,000+
 * `leaflet.markercluster` rendering on demand without polluting the database.
 */
export function generateTerritoryStressNodes(count = 1200): MapAssetNode[] {
  const types: AssetType[] = ["Transformer", "Switch", "Cable", "Meter", "Pole"];
  const oems = ["ABB", "Siemens", "Schneider Electric", "El Sewedy Electric"];
  const nodes: MapAssetNode[] = [];

  for (let i = 0; i < count; i += 1) {
    const hub = CORRIDOR_HUBS[i % CORRIDOR_HUBS.length];
    // Golden-angle spiral dispersion around each transmission hub
    const angle = i * 2.399963229728653;
    const radiusDeg = 0.012 + ((i * 17) % 100) * 0.0018;
    const lat = Number((hub.lat + Math.sin(angle) * radiusDeg).toFixed(5));
    const lon = Number((hub.lon + Math.cos(angle) * radiusDeg * 1.15).toFixed(5));

    const assetType = types[i % types.length];
    const manufacturer = oems[i % oems.length];
    const isFault = i % 29 === 0;
    const isMaint = !isFault && i % 9 === 0;
    const status: Asset["status"] = isFault
      ? "Fault"
      : isMaint
        ? "Maintenance"
        : "Active";
    const health = isFault
      ? 34 + (i % 14)
      : isMaint
        ? 61 + (i % 13)
        : 84 + (i % 16);

    nodes.push({
      id: 100000 + i,
      asset_id: `SIM-${assetType.slice(0, 3).toUpperCase()}-${String(i + 1).padStart(4, "0")}`,
      name: `${hub.name} ${assetType} #${i + 1}`,
      asset_type: assetType,
      manufacturer,
      status,
      health_score: health,
      substation_id: hub.subId,
      voltage_rating_kv: hub.subId === 1 ? 220 : 132,
      capacity_kva: assetType === "Transformer" ? 2500 : 1000,
      latitude: lat,
      longitude: lon,
      alertCount: isFault ? 1 : 0,
      maxAlertSeverity: isFault ? "CRITICAL" : undefined,
      latestAlertTitle: isFault ? "Simulated Protection Trip" : undefined,
      isSyntheticStressNode: true,
    });
  }

  return nodes;
}

export default function TerritoryGisMapPage() {
  const router = useRouter();
  const {
    selectedSubstationId,
    openAssistantWithContext,
    requestCreateWorkOrder,
  } = useDashboard();

  const [userRole, setUserRole] = useState<string | null>(null);
  const [dbAssets, setDbAssets] = useState<Asset[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [syncLogs, setSyncLogs] = useState<SyncLogEntry[]>([]);

  // Map view & filter controls
  const [stressMode, setStressMode] = useState<boolean>(false);
  const [tileLayer, setTileLayer] = useState<TerritoryTileLayer>("street");
  const [tierFilter, setTierFilter] = useState<"ALL" | MapPinTier>("ALL");
  const [typeFilter, setTypeFilter] = useState<"ALL" | AssetType>("ALL");
  const [searchText, setSearchText] = useState<string>("");
  const [fitTrigger, setFitTrigger] = useState<number>(0);

  // Live alerts & selected node inspector
  const [alertsByCode, setAlertsByCode] = useState<
    Record<
      string,
      {
        count: number;
        maxSeverity: "CRITICAL" | "WARNING" | "INFO";
        latestTitle: string;
      }
    >
  >({});
  const [wsConnected, setWsConnected] = useState<boolean>(false);
  const [selectedNode, setSelectedNode] = useState<MapAssetNode | null>(null);
  const [selectedReading, setSelectedReading] =
    useState<TelemetryReading | null>(null);

  const canOperate =
    !userRole || ["Admin", "SuperAdmin", "Engineer"].includes(userRole);

  const loadTerritoryData = useCallback(async () => {
    setLoading(true);
    const [userRes, assetsRes, liveAlRes, telAlRes, syncRes] =
      await Promise.allSettled([
        getCurrentUser(),
        fetchAssets({
          page: 1,
          limit: 1500,
          substation_id: selectedSubstationId,
        }),
        fetchLiveAlerts({
          substation_id: selectedSubstationId,
          include_acknowledged: false,
          limit: 200,
        }),
        fetchTelemetryAlerts({
          substation_id: selectedSubstationId,
          include_acknowledged: false,
          limit: 200,
        }),
        fetchSyncLogs({ limit: 10 }),
      ]);

    if (userRes.status === "fulfilled") {
      setUserRole(userRes.value.role);
    }
    if (assetsRes.status === "fulfilled") {
      setDbAssets(assetsRes.value.items);
    }
    if (syncRes.status === "fulfilled") {
      setSyncLogs(syncRes.value);
    }

    const nextAlerts: Record<
      string,
      {
        count: number;
        maxSeverity: "CRITICAL" | "WARNING" | "INFO";
        latestTitle: string;
      }
    > = {};

    const recordAlert = (code: string, sevRaw: string, title: string) => {
      const sev: "CRITICAL" | "WARNING" | "INFO" =
        sevRaw.toUpperCase() === "CRITICAL"
          ? "CRITICAL"
          : sevRaw.toUpperCase() === "WARNING"
            ? "WARNING"
            : "INFO";
      const cur = nextAlerts[code];
      if (!cur) {
        nextAlerts[code] = { count: 1, maxSeverity: sev, latestTitle: title };
      } else {
        cur.count += 1;
        if (sev === "CRITICAL" || (sev === "WARNING" && cur.maxSeverity === "INFO")) {
          cur.maxSeverity = sev;
          cur.latestTitle = title;
        }
      }
    };

    if (liveAlRes.status === "fulfilled") {
      for (const a of liveAlRes.value) {
        if (!a.acknowledged && a.status !== "ACKNOWLEDGED") {
          recordAlert(a.asset_id, a.severity, a.title);
        }
      }
    }
    if (telAlRes.status === "fulfilled") {
      for (const a of telAlRes.value) {
        if (!a.acknowledged) {
          recordAlert(a.asset_code, a.severity, a.title);
        }
      }
    }
    setAlertsByCode(nextAlerts);
    setLoading(false);
  }, [selectedSubstationId]);

  useEffect(() => {
    void loadTerritoryData();
  }, [loadTerritoryData]);

  // Real-time WebSocket alert subscription updating map pin color tiers live
  useEffect(() => {
    const unsub = subscribeAlertWebSocket(
      (incoming: LiveAlertPayload) => {
        if (
          incoming.event_type === "ALERT_ACKNOWLEDGED" ||
          incoming.acknowledged ||
          incoming.status === "ACKNOWLEDGED"
        ) {
          setAlertsByCode((prev) => {
            const copy = { ...prev };
            delete copy[incoming.asset_id];
            return copy;
          });
          return;
        }
        const sev: "CRITICAL" | "WARNING" | "INFO" =
          incoming.severity === "CRITICAL"
            ? "CRITICAL"
            : incoming.severity === "WARNING"
              ? "WARNING"
              : "INFO";
        setAlertsByCode((prev) => ({
          ...prev,
          [incoming.asset_id]: {
            count: (prev[incoming.asset_id]?.count ?? 0) + 1,
            maxSeverity: sev,
            latestTitle: incoming.title,
          },
        }));
      },
      (connected) => setWsConnected(connected)
    );
    return unsub;
  }, []);

  // Load latest telemetry for the currently inspected real asset
  useEffect(() => {
    if (!selectedNode || selectedNode.isSyntheticStressNode) {
      setSelectedReading(null);
      return;
    }
    let active = true;
    fetchLatestTelemetry({ asset_code: selectedNode.asset_id, limit: 1 })
      .then((rows) => {
        if (active) setSelectedReading(rows[0] ?? null);
      })
      .catch(() => {
        if (active) setSelectedReading(null);
      });
    return () => {
      active = false;
    };
  }, [selectedNode]);

  const stressNodes = useMemo(() => generateTerritoryStressNodes(1200), []);

  const allNodes = useMemo<MapAssetNode[]>(() => {
    const realNodes: MapAssetNode[] = dbAssets
      .filter(
        (a) =>
          a.location &&
          typeof a.location.latitude === "number" &&
          typeof a.location.longitude === "number"
      )
      .map((a) => {
        const al = alertsByCode[a.asset_id];
        return {
          id: a.id,
          asset_id: a.asset_id,
          name: a.name,
          asset_type: a.asset_type,
          manufacturer: a.manufacturer,
          status: a.status,
          health_score: a.health_score,
          substation_id: a.substation_id,
          voltage_rating_kv: a.voltage_rating_kv,
          capacity_kva: a.capacity_kva,
          latitude: a.location!.latitude,
          longitude: a.location!.longitude,
          alertCount: al?.count ?? 0,
          maxAlertSeverity: al?.maxSeverity,
          latestAlertTitle: al?.latestTitle,
          rawAsset: a,
        };
      });

    return stressMode ? [...realNodes, ...stressNodes] : realNodes;
  }, [dbAssets, alertsByCode, stressMode, stressNodes]);

  const tierCounts = useMemo(() => {
    let active = 0;
    let warning = 0;
    let fault = 0;
    for (const n of allNodes) {
      const t = resolveMapPinTier(n);
      if (t === "fault") fault += 1;
      else if (t === "warning") warning += 1;
      else active += 1;
    }
    return { total: allNodes.length, active, warning, fault };
  }, [allNodes]);

  const filteredNodes = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    return allNodes.filter((n) => {
      if (typeFilter !== "ALL" && n.asset_type !== typeFilter) return false;
      if (tierFilter !== "ALL" && resolveMapPinTier(n) !== tierFilter) {
        return false;
      }
      if (
        q &&
        !n.asset_id.toLowerCase().includes(q) &&
        !n.name.toLowerCase().includes(q) &&
        !n.manufacturer.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [allNodes, typeFilter, tierFilter, searchText]);

  const syncSummary = useMemo(() => {
    const uniqueDevices = new Set(syncLogs.map((l) => l.device_id)).size;
    const totalPulled = syncLogs.reduce((acc, l) => acc + l.records_pulled, 0);
    const totalPushed = syncLogs.reduce((acc, l) => acc + l.records_pushed, 0);
    const totalConflicts = syncLogs.reduce((acc, l) => acc + l.conflicts, 0);
    return { uniqueDevices, totalPulled, totalPushed, totalConflicts };
  }, [syncLogs]);

  return (
    <div data-testid="territory-gis-page" className="space-y-5">
      {/* Page Header */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 pb-4 border-b border-[#E2EAF2]">
        <div>
          <div className="flex flex-wrap items-center gap-2 text-xs font-bold text-[#1565C0] uppercase tracking-wider mb-1">
            <Compass className="w-3.5 h-3.5" />
            <span>Utility Service Territory · Clustered GIS Command</span>
            <span
              className={`inline-flex items-center gap-1 text-[10px] font-bold px-2.5 py-0.5 rounded-full normal-case tracking-normal border ${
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
              {wsConnected ? "Live Alerts WS" : "GIS Ready"}
            </span>
          </div>
          <h1 className="text-xl sm:text-2xl font-extrabold tracking-tight text-[#14243A]">
            Geolocation Territory Map &amp; Offline Sync Monitor
          </h1>
          <p className="text-xs text-[#526174] mt-0.5">
            High-density React-Leaflet MarkerCluster viewport rendering{" "}
            <strong className="text-[#1565C0] font-mono">
              {filteredNodes.length.toLocaleString()}
            </strong>{" "}
            color-coded electrical grid coordinates smoothly.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {/* 1,200+ Marker Clustering Benchmark Toggle */}
          <button
            type="button"
            data-testid="toggle-1000-markers-btn"
            onClick={() => {
              setStressMode((prev) => !prev);
              setSelectedNode(null);
              setFitTrigger((n) => n + 1);
            }}
            className={`inline-flex items-center gap-2 px-3.5 py-2 rounded-2xl text-xs font-extrabold border shadow-sm transition cursor-pointer ${
              stressMode
                ? "bg-[#0D1B2A] text-[#90CAF9] border-[#1565C0]"
                : "bg-white text-[#14243A] border-[#DCE3EC] hover:border-[#1565C0]"
            }`}
          >
            <Cpu className="w-4 h-4 text-[#1565C0]" />
            <span>
              {stressMode
                ? "1,200+ Grid Cluster Mode: ON"
                : "Test 1,200+ Clustered Markers"}
            </span>
          </button>

          <Link
            href="/assets?tab=gis"
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-2xl text-xs font-bold border border-[#DCE3EC] bg-white text-[#14243A] hover:border-[#1565C0] hover:text-[#1565C0] transition"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            <span>Proximity Radar</span>
          </Link>

          <button
            type="button"
            onClick={() => void loadTerritoryData()}
            className="p-2 rounded-xl border border-[#DCE3EC] bg-white text-[#546E7A] hover:border-[#1565C0] hover:text-[#1565C0] transition cursor-pointer"
            title="Refresh territory assets & sync telemetry"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* Compact Offline-First Mobile Sync Telemetry Strip */}
      <div
        data-testid="mobile-sync-telemetry-bar"
        className="p-3.5 rounded-2xl border border-[#D0DCE8] bg-white shadow-sm flex flex-wrap items-center justify-between gap-3 text-xs"
      >
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-xl bg-[#E3F2FD] text-[#1565C0] flex items-center justify-center shrink-0">
            <Smartphone className="w-4 h-4" />
          </div>
          <div>
            <span className="font-extrabold text-[#0D1B2A] block">
              Offline-First Mobile Sync Engine (/api/v1/sync)
            </span>
            <span className="text-[11px] text-[#546E7A]">
              Bidirectional Gzip · Idempotent Ledger · LWW &amp; Server-Timestamp-Wins
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3 font-mono text-[11px]">
          <span className="px-2.5 py-1 rounded-xl bg-[#F8FAFC] border border-[#E2EAF2] text-[#334155]">
            Devices: <strong className="text-[#1565C0]">{syncSummary.uniqueDevices}</strong>
          </span>
          <span className="px-2.5 py-1 rounded-xl bg-[#F8FAFC] border border-[#E2EAF2] text-[#334155]">
            Pulled: <strong className="text-[#2E7D32]">{syncSummary.totalPulled}</strong>
          </span>
          <span className="px-2.5 py-1 rounded-xl bg-[#F8FAFC] border border-[#E2EAF2] text-[#334155]">
            Pushed: <strong className="text-[#1565C0]">{syncSummary.totalPushed}</strong>
          </span>
          <span className="px-2.5 py-1 rounded-xl bg-[#F8FAFC] border border-[#E2EAF2] text-[#334155]">
            Conflicts:{" "}
            <strong
              className={
                syncSummary.totalConflicts > 0 ? "text-[#E65100]" : "text-[#2E7D32]"
              }
            >
              {syncSummary.totalConflicts}
            </strong>
          </span>
          <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-xl bg-[#E8F5E9] text-[#2E7D32] font-sans font-bold">
            <CloudDownload className="w-3.5 h-3.5" />
            Gzip Active
          </span>
        </div>
      </div>

      {/* Color-Coded Status Tier Filter Bar + Search + Equipment Type */}
      <div className="p-4 rounded-3xl border border-[#E2EAF2] bg-white shadow-[0_2px_14px_-2px_rgba(13,27,42,0.06)] space-y-4">
        <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-3">
          {/* Color-coded Pin Status Filters */}
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => setTierFilter("ALL")}
              className={`px-3 py-1.5 rounded-xl text-xs font-bold border transition cursor-pointer ${
                tierFilter === "ALL"
                  ? "bg-[#1565C0] text-white border-[#1565C0]"
                  : "bg-white text-[#526174] border-[#DCE3EC] hover:border-[#1565C0]"
              }`}
            >
              All Pins ({tierCounts.total.toLocaleString()})
            </button>
            <button
              type="button"
              data-testid="filter-tier-active"
              onClick={() =>
                setTierFilter((p) => (p === "active" ? "ALL" : "active"))
              }
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold border transition cursor-pointer ${
                tierFilter === "active"
                  ? "bg-[#2E7D32] text-white border-[#2E7D32]"
                  : "bg-white text-[#2E7D32] border-[#A5D6A7] hover:bg-[#E8F5E9]"
              }`}
            >
              <span className="w-2 h-2 rounded-full bg-current" />
              Active ({tierCounts.active.toLocaleString()})
            </button>
            <button
              type="button"
              data-testid="filter-tier-warning"
              onClick={() =>
                setTierFilter((p) => (p === "warning" ? "ALL" : "warning"))
              }
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold border transition cursor-pointer ${
                tierFilter === "warning"
                  ? "bg-[#F57C00] text-white border-[#F57C00]"
                  : "bg-white text-[#E65100] border-[#FFCC80] hover:bg-[#FFF8E1]"
              }`}
            >
              <span className="w-2 h-2 rounded-full bg-current" />
              Warning ({tierCounts.warning.toLocaleString()})
            </button>
            <button
              type="button"
              data-testid="filter-tier-fault"
              onClick={() =>
                setTierFilter((p) => (p === "fault" ? "ALL" : "fault"))
              }
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold border transition cursor-pointer ${
                tierFilter === "fault"
                  ? "bg-[#D32F2F] text-white border-[#D32F2F]"
                  : "bg-white text-[#C62828] border-[#EF9A9A] hover:bg-[#FFEBEE]"
              }`}
            >
              <span className="w-2 h-2 rounded-full bg-current" />
              Fault / Outage ({tierCounts.fault.toLocaleString()})
            </button>
          </div>

          {/* Search & Equipment Category Filter */}
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[210px] flex-1 sm:flex-initial">
              <Search className="w-3.5 h-3.5 text-[#64748B] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                placeholder="Search asset ID or corridor..."
                aria-label="Search territory assets"
                className="w-full pl-8 pr-7 py-1.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] focus:bg-white focus:border-[#1565C0] focus:outline-none text-xs text-[#0D1B2A]"
              />
              {searchText && (
                <button
                  type="button"
                  onClick={() => setSearchText("")}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-[#64748B] hover:text-[#0D1B2A] cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>

            <select
              value={typeFilter}
              onChange={(e) =>
                setTypeFilter(e.target.value as "ALL" | AssetType)
              }
              aria-label="Filter territory by asset type"
              className="px-3 py-1.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] text-xs font-bold text-[#0D1B2A] focus:outline-none focus:border-[#1565C0] cursor-pointer"
            >
              {ASSET_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t === "ALL" ? "All Equipment Types" : t}
                </option>
              ))}
            </select>
          </div>
        </div>

        {/* Interactive Clustered Map Canvas + Floating Controls + Side Inspector */}
        <div className="relative h-[560px] rounded-2xl border border-[#D0DCE8] overflow-hidden bg-[#0F172A]">
          <GisMap
            nodes={filteredNodes}
            selectedNodeId={selectedNode?.id ?? null}
            tileLayer={tileLayer}
            fitTrigger={fitTrigger}
            onSelectNode={(node) => setSelectedNode(node)}
          />

          {/* Floating Layer Switcher & Fit Bounds */}
          <div className="absolute top-3 left-3 z-[25] flex flex-wrap items-center gap-2">
            <div className="inline-flex items-center gap-1 p-1 rounded-xl bg-[#0B1117]/90 backdrop-blur-md border border-white/15 shadow-lg">
              <Layers className="w-3.5 h-3.5 text-[#90CAF9] ml-1.5 mr-0.5" />
              {(
                [
                  { id: "street", label: "Street" },
                  { id: "dark", label: "Dark Ops" },
                  { id: "satellite", label: "Satellite" },
                ] as Array<{ id: TerritoryTileLayer; label: string }>
              ).map((l) => (
                <button
                  key={l.id}
                  type="button"
                  onClick={() => setTileLayer(l.id)}
                  className={`px-2.5 py-1 rounded-lg text-[11px] font-bold transition cursor-pointer ${
                    tileLayer === l.id
                      ? "bg-[#1565C0] text-white"
                      : "text-[#CBD5E1] hover:text-white hover:bg-white/10"
                  }`}
                >
                  {l.label}
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={() => setFitTrigger((n) => n + 1)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-[#0B1117]/90 hover:bg-[#1565C0] backdrop-blur-md border border-white/15 text-white text-[11px] font-bold shadow-lg transition cursor-pointer"
            >
              <Maximize2 className="w-3.5 h-3.5" />
              <span>Fit Territory</span>
            </button>
          </div>

          {/* Bottom-Left Color Legend */}
          <div className="absolute bottom-3 left-3 z-[25] flex flex-wrap items-center gap-3 bg-[#0B1117]/90 backdrop-blur-md border border-white/15 px-3 py-1.5 rounded-xl text-[10px] font-semibold text-white pointer-events-none shadow-lg">
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-full bg-[#2E7D32] border border-white" />
              Green = Active
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-full bg-[#F57C00] border border-white" />
              Amber = Warning
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-full bg-[#D32F2F] border border-white" />
              Red = Fault / Outage
            </span>
            <span className="text-[#90CAF9] font-mono">
              Clustered: {filteredNodes.length.toLocaleString()} pins
            </span>
          </div>

          {/* Map-Integrated Asset Inspector */}
          {selectedNode && (
            <aside
              data-testid="territory-node-inspector"
              className="absolute top-3 right-3 bottom-3 z-[30] w-[calc(100%-24px)] sm:w-[340px] rounded-2xl border border-[#263240] bg-[#0B1117]/95 backdrop-blur-md text-white shadow-2xl flex flex-col overflow-hidden"
            >
              <div className="px-4 py-3 bg-[#101B29] border-b border-[#1E2D40] flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="font-mono text-xs font-extrabold text-[#90CAF9] truncate">
                    {selectedNode.asset_id}
                  </span>
                  <span
                    className={`text-[10px] font-extrabold px-2 py-0.5 rounded-full ${
                      resolveMapPinTier(selectedNode) === "fault"
                        ? "bg-[#DC2626] text-white"
                        : resolveMapPinTier(selectedNode) === "warning"
                          ? "bg-[#F57C00] text-white"
                          : "bg-[#2E7D32] text-white"
                    }`}
                  >
                    {selectedNode.status.toUpperCase()}
                  </span>
                </div>
                <button
                  type="button"
                  aria-label="Close territory inspector"
                  onClick={() => setSelectedNode(null)}
                  className="p-1 rounded-lg text-[#94A3B8] hover:text-white hover:bg-white/10 transition cursor-pointer"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              <div className="p-4 space-y-3 overflow-y-auto flex-1 text-xs">
                <div className="p-3 rounded-xl bg-[#131B24] border border-[#243244] space-y-1.5">
                  <h3 className="text-sm font-bold text-white leading-snug">
                    {selectedNode.name}
                  </h3>
                  <p className="text-[11px] text-[#64B5F6]">
                    {selectedNode.asset_type} · {selectedNode.manufacturer}
                    {selectedNode.voltage_rating_kv
                      ? ` · ${selectedNode.voltage_rating_kv} kV`
                      : ""}
                  </p>
                  <div className="pt-1 flex items-center justify-between text-[11px]">
                    <span className="text-[#94A3B8]">Health Score</span>
                    <span className="font-mono font-bold text-white">
                      {selectedNode.health_score.toFixed(0)}%
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-[11px] font-mono text-[#CBD5E1]">
                    <span className="text-[#94A3B8] font-sans inline-flex items-center gap-1">
                      <MapPin className="w-3 h-3 text-[#64B5F6]" />
                      Coordinates
                    </span>
                    <span>
                      {selectedNode.latitude.toFixed(4)}°N,{" "}
                      {selectedNode.longitude.toFixed(4)}°E
                    </span>
                  </div>
                </div>

                {!selectedNode.isSyntheticStressNode && (
                  <div className="p-3 rounded-xl bg-[#131B24] border border-[#243244] space-y-2">
                    <span className="font-bold text-[#E2E8F0] inline-flex items-center gap-1.5 text-[11px]">
                      <Radio className="w-3.5 h-3.5 text-[#64B5F6]" />
                      Latest Sensor Telemetry
                    </span>
                    {selectedReading ? (
                      <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
                        <div className="p-2 rounded-lg bg-[#0B1117]">
                          <span className="text-[#94A3B8] flex items-center gap-1 text-[10px] font-sans">
                            <Thermometer className="w-3 h-3 text-[#FFB74D]" />
                            Temp
                          </span>
                          <strong>
                            {selectedReading.temperature_c != null
                              ? `${selectedReading.temperature_c.toFixed(1)} °C`
                              : "—"}
                          </strong>
                        </div>
                        <div className="p-2 rounded-lg bg-[#0B1117]">
                          <span className="text-[#94A3B8] flex items-center gap-1 text-[10px] font-sans">
                            <Gauge className="w-3 h-3 text-[#64B5F6]" />
                            Load
                          </span>
                          <strong>
                            {selectedReading.load_percent != null
                              ? `${selectedReading.load_percent.toFixed(1)} %`
                              : "—"}
                          </strong>
                        </div>
                        <div className="p-2 rounded-lg bg-[#0B1117]">
                          <span className="text-[#94A3B8] flex items-center gap-1 text-[10px] font-sans">
                            <Zap className="w-3 h-3 text-[#81C784]" />
                            Voltage
                          </span>
                          <strong>
                            {selectedReading.voltage_rms != null
                              ? `${selectedReading.voltage_rms.toFixed(1)} V`
                              : "—"}
                          </strong>
                        </div>
                        <div className="p-2 rounded-lg bg-[#0B1117]">
                          <span className="text-[#94A3B8] flex items-center gap-1 text-[10px] font-sans">
                            <Activity className="w-3 h-3 text-[#A5B4FC]" />
                            Current
                          </span>
                          <strong>
                            {selectedReading.current_a != null
                              ? `${selectedReading.current_a.toFixed(2)} A`
                              : "—"}
                          </strong>
                        </div>
                      </div>
                    ) : (
                      <p className="text-[11px] text-[#94A3B8]">
                        No live SCADA packet recorded yet.
                      </p>
                    )}
                  </div>
                )}

                <div className="p-3 rounded-xl bg-[#131B24] border border-[#243244]">
                  {selectedNode.alertCount && selectedNode.alertCount > 0 ? (
                    <div className="flex items-start gap-2 text-[#FCA5A5]">
                      <BellRing className="w-4 h-4 shrink-0 mt-0.5 animate-pulse" />
                      <div>
                        <span className="font-extrabold block">
                          {selectedNode.alertCount} Active Alert
                          {selectedNode.alertCount > 1 ? "s" : ""}
                        </span>
                        <span className="text-[11px]">
                          {selectedNode.latestAlertTitle ??
                            "Threshold exceedance active"}
                        </span>
                      </div>
                    </div>
                  ) : (
                    <div className="flex items-center gap-1.5 text-[#81C784] text-[11px]">
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      <span>No active threshold alerts on this node.</span>
                    </div>
                  )}
                </div>
              </div>

              {!selectedNode.isSyntheticStressNode && (
                <div className="p-3 bg-[#101B29] border-t border-[#1E2D40] flex gap-2">
                  {canOperate && (
                    <button
                      type="button"
                      onClick={() => {
                        const code = selectedNode.asset_id;
                        setSelectedNode(null);
                        requestCreateWorkOrder(code);
                        router.push("/assets?tab=work-orders");
                      }}
                      className="flex-1 py-2 px-2.5 rounded-xl border border-[#64B5F6]/50 bg-[#131B24] hover:bg-[#1E2631] text-[#90CAF9] font-bold text-[11px] flex items-center justify-center gap-1.5 transition cursor-pointer"
                    >
                      <Wrench className="w-3.5 h-3.5" />
                      <span>Work Order</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      const q =
                        resolveMapPinTier(selectedNode) === "fault"
                          ? `${selectedNode.manufacturer} ${selectedNode.asset_type} fault diagnostics`
                          : `${selectedNode.manufacturer} ${selectedNode.asset_type} maintenance inspection`;
                      openAssistantWithContext({
                        assetId: selectedNode.id,
                        label: `${selectedNode.asset_id} · ${selectedNode.manufacturer}`,
                        contextQuery: q,
                        autoAskQuery: q,
                      });
                    }}
                    className="flex-1 py-2 px-2.5 rounded-xl bg-[#64B5F6] hover:bg-[#90CAF9] text-[#0D1B2A] font-extrabold text-[11px] flex items-center justify-center gap-1.5 transition cursor-pointer"
                  >
                    <Sparkles className="w-3.5 h-3.5" />
                    <span>Ask AI Assistant</span>
                  </button>
                </div>
              )}
            </aside>
          )}
        </div>
      </div>
    </div>
  );
}
