"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  BellRing,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Compass,
  Crosshair,
  Gauge,
  Layers,
  MapPin,
  Maximize2,
  Radio,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  Thermometer,
  Wrench,
  X,
  Zap,
} from "lucide-react";
import {
  Asset,
  AssetType,
  fetchAssetsInRadius,
  SpatialRadiusAssetItem,
} from "../../lib/api/assets";
import { SubstationItem } from "../../lib/api/substations";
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
import { useDashboard } from "../layout/DashboardContext";
import type {
  GisAssetAlertSummary,
  GisMapCenter,
  GisTileLayerId,
} from "./GisLeafletMap";

const GisLeafletMap = dynamic(() => import("./GisLeafletMap"), {
  ssr: false,
  loading: () => (
    <div className="w-full h-full min-h-[480px] rounded-2xl bg-[#0F172A] border border-[#1E293B] flex flex-col items-center justify-center gap-2 text-[#94A3B8] text-xs font-mono">
      <Compass className="w-6 h-6 text-[#64B5F6] animate-spin" />
      <span>Loading Interactive GIS Map...</span>
    </div>
  ),
});

export interface GisUnifiedAlert {
  key: string;
  source: "live" | "telemetry";
  liveRef?: string | number;
  telemetryAlertId?: number;
  assetCode: string;
  ruleCode: string;
  severity: "CRITICAL" | "WARNING" | "INFO";
  title: string;
  message: string;
  metricName?: string | null;
  metricValue?: number | null;
  threshold?: number | null;
  unit?: string | null;
  triggeredAt: string;
}

const ASSET_TYPE_OPTIONS: Array<"ALL" | AssetType> = [
  "ALL",
  "Transformer",
  "Switch",
  "Cable",
  "Meter",
  "Pole",
];

type GisStatusFilter = "ALL" | "Active" | "Maintenance" | "Fault" | "ALERTING";

const RADIUS_PRESETS = [2, 5, 10, 25, 50, 100];

function parseLatLon(raw?: string | null): { lat: number; lon: number } | null {
  if (!raw) return null;
  const match = raw.match(/(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)/);
  if (!match) return null;
  const lat = Number(match[1]);
  const lon = Number(match[2]);
  if (Number.isNaN(lat) || Number.isNaN(lon)) return null;
  return { lat, lon };
}

function normalizeSeverity(raw?: string | null): "CRITICAL" | "WARNING" | "INFO" {
  const upper = (raw || "").toUpperCase();
  if (upper === "CRITICAL") return "CRITICAL";
  if (upper === "WARNING") return "WARNING";
  return "INFO";
}

function severityRank(sev: "CRITICAL" | "WARNING" | "INFO"): number {
  if (sev === "CRITICAL") return 3;
  if (sev === "WARNING") return 2;
  return 1;
}

function fromLiveAlert(alert: LiveAlertPayload): GisUnifiedAlert {
  const ref = alert.alert_uid ?? alert.alert_id ?? alert.event_id;
  return {
    key: `live:${alert.asset_id}:${alert.rule_code}:${ref}`,
    source: "live",
    liveRef: ref,
    assetCode: alert.asset_id,
    ruleCode: alert.rule_code,
    severity: normalizeSeverity(alert.severity),
    title: alert.title,
    message: alert.message,
    metricName: alert.metric_name,
    metricValue: alert.metric_value,
    threshold: alert.threshold,
    unit: alert.unit,
    triggeredAt: alert.triggered_at,
  };
}

function fromTelemetryAlert(alert: TelemetryAlert): GisUnifiedAlert {
  return {
    key: `tel:${alert.asset_code}:${alert.rule_code}:${alert.id}`,
    source: "telemetry",
    telemetryAlertId: alert.id,
    assetCode: alert.asset_code,
    ruleCode: alert.rule_code,
    severity: normalizeSeverity(alert.severity),
    title: alert.title,
    message: alert.message,
    metricName: alert.metric_name,
    metricValue: alert.metric_value,
    triggeredAt: alert.triggered_at,
  };
}

function resolveSubstationDefaultCenter(
  substation: SubstationItem | undefined,
  assets: Asset[]
): GisMapCenter {
  const parsed = parseLatLon(substation?.location);
  if (parsed) {
    return {
      lat: parsed.lat,
      lon: parsed.lon,
      label: substation?.name ?? "Grid Center",
      isCustom: false,
    };
  }

  // Compute centroid from real geolocated assets belonging to the selected substation
  const scopedGeoAssets = assets.filter(
    (a) =>
      a.location &&
      typeof a.location.latitude === "number" &&
      typeof a.location.longitude === "number" &&
      (!substation || a.substation_id === substation.id)
  );
  if (scopedGeoAssets.length > 0) {
    const sumLat = scopedGeoAssets.reduce((acc, a) => acc + a.location!.latitude, 0);
    const sumLon = scopedGeoAssets.reduce((acc, a) => acc + a.location!.longitude, 0);
    return {
      lat: Number((sumLat / scopedGeoAssets.length).toFixed(5)),
      lon: Number((sumLon / scopedGeoAssets.length).toFixed(5)),
      label: substation?.name ?? "Cairo North Primary",
      isCustom: false,
    };
  }

  // City keyword fallback when a substation has no geolocated assets yet
  const text = `${substation?.name ?? ""} ${substation?.location ?? ""}`.toLowerCase();
  if (text.includes("alexandria")) {
    return {
      lat: 31.2001,
      lon: 29.9187,
      label: substation?.name ?? "Alexandria West Terminal",
      isCustom: false,
    };
  }

  return {
    lat: 30.0444,
    lon: 31.2357,
    label: substation?.name ?? "Cairo North Primary",
    isCustom: false,
  };
}

export interface GisMapPanelProps {
  substations: SubstationItem[];
  realAssets: Asset[];
  userRole: string | null;
  refreshKey: number;
  onFilteredResultsChange?: (
    items: SpatialRadiusAssetItem[],
    alertsByCode: Record<string, GisAssetAlertSummary>
  ) => void;
}

export function GisMapPanel({
  substations,
  realAssets,
  userRole,
  refreshKey,
  onFilteredResultsChange,
}: GisMapPanelProps) {
  const {
    selectedSubstationId,
    setActiveTab,
    setSearchQuery,
    openAssistantWithContext,
    setAssistantContext,
    requestCreateWorkOrder,
    focusGisAssetCode,
    clearFocusGisAsset,
  } = useDashboard();

  const canOperate =
    !userRole || ["Admin", "SuperAdmin", "Engineer"].includes(userRole);

  // Spatial controls
  const [radiusKm, setRadiusKm] = useState<number>(25.0);
  const [assetTypeFilter, setAssetTypeFilter] = useState<"ALL" | AssetType>("ALL");
  const [statusFilter, setStatusFilter] = useState<GisStatusFilter>("ALL");
  const [tileLayer, setTileLayer] = useState<GisTileLayerId>("street");
  const [customCenter, setCustomCenter] = useState<GisMapCenter | null>(null);
  const [fitTrigger, setFitTrigger] = useState<number>(0);
  const [sqlExpanded, setSqlExpanded] = useState<boolean>(false);

  // Spatial query results
  const [gisResults, setGisResults] = useState<SpatialRadiusAssetItem[]>([]);
  const [gisLoading, setGisLoading] = useState<boolean>(false);
  const [gisError, setGisError] = useState<string | null>(null);
  const [gisLatencyMs, setGisLatencyMs] = useState<number | null>(null);
  const [selectedGisAsset, setSelectedGisAsset] =
    useState<SpatialRadiusAssetItem | null>(null);

  // Live alerts + telemetry state
  const [activeAlerts, setActiveAlerts] = useState<GisUnifiedAlert[]>([]);
  const [wsConnected, setWsConnected] = useState<boolean>(false);
  const [recentAlertToast, setRecentAlertToast] = useState<GisUnifiedAlert | null>(
    null
  );
  const [ackBusyKey, setAckBusyKey] = useState<string | null>(null);
  const [telemetryByCode, setTelemetryByCode] = useState<
    Record<string, TelemetryReading>
  >({});
  const [selectedTelemetryLoading, setSelectedTelemetryLoading] =
    useState<boolean>(false);

  const activeSubstationObj = useMemo(
    () => substations.find((s) => s.id === selectedSubstationId) ?? substations[0],
    [substations, selectedSubstationId]
  );

  const defaultCenter = useMemo(
    () => resolveSubstationDefaultCenter(activeSubstationObj, realAssets),
    [activeSubstationObj, realAssets]
  );

  const effectiveCenter = customCenter ?? defaultCenter;

  // Reset custom center when user switches global substation selector
  useEffect(() => {
    setCustomCenter(null);
    setFitTrigger((n) => n + 1);
  }, [selectedSubstationId]);

  // 1. Live PostGIS / Haversine spatial radius query
  useEffect(() => {
    let active = true;
    const t0 = typeof performance !== "undefined" ? performance.now() : Date.now();
    setGisLoading(true);
    setGisError(null);

    fetchAssetsInRadius({
      lat: effectiveCenter.lat,
      lon: effectiveCenter.lon,
      radius_km: radiusKm,
      asset_type: assetTypeFilter !== "ALL" ? assetTypeFilter : undefined,
      substation_id: selectedSubstationId,
    })
      .then((items) => {
        if (!active) return;
        setGisResults(items);
        const t1 = typeof performance !== "undefined" ? performance.now() : Date.now();
        setGisLatencyMs(Math.max(1, Math.round(t1 - t0)));
        setSelectedGisAsset((prev) => {
          if (!prev) return null;
          return items.find((i) => i.asset.id === prev.asset.id) ?? prev;
        });
      })
      .catch((err: unknown) => {
        if (!active) return;
        setGisError(
          err instanceof Error ? err.message : "Failed to query spatial GIS API."
        );
      })
      .finally(() => {
        if (active) setGisLoading(false);
      });

    return () => {
      active = false;
    };
  }, [
    effectiveCenter.lat,
    effectiveCenter.lon,
    radiusKm,
    assetTypeFilter,
    selectedSubstationId,
    refreshKey,
  ]);

  // 2. Load initial active alerts & latest telemetry readings
  const loadLiveOperationalData = useCallback(async () => {
    const [liveRes, telAlertRes, telReadingsRes] = await Promise.allSettled([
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
      fetchLatestTelemetry({
        substation_id: selectedSubstationId,
        limit: 100,
      }),
    ]);

    const mergedMap = new Map<string, GisUnifiedAlert>();
    if (liveRes.status === "fulfilled") {
      for (const a of liveRes.value) {
        if (a.acknowledged || a.status === "ACKNOWLEDGED" || a.status === "RESOLVED") {
          continue;
        }
        const unified = fromLiveAlert(a);
        const dedup = `${unified.assetCode}:${unified.ruleCode}`;
        mergedMap.set(dedup, unified);
      }
    }
    if (telAlertRes.status === "fulfilled") {
      for (const a of telAlertRes.value) {
        if (a.acknowledged) continue;
        const unified = fromTelemetryAlert(a);
        const dedup = `${unified.assetCode}:${unified.ruleCode}`;
        if (!mergedMap.has(dedup)) {
          mergedMap.set(dedup, unified);
        }
      }
    }
    setActiveAlerts(
      Array.from(mergedMap.values()).sort(
        (a, b) =>
          severityRank(b.severity) - severityRank(a.severity) ||
          b.triggeredAt.localeCompare(a.triggeredAt)
      )
    );

    if (telReadingsRes.status === "fulfilled") {
      const nextMap: Record<string, TelemetryReading> = {};
      for (const reading of telReadingsRes.value) {
        if (!nextMap[reading.asset_code]) {
          nextMap[reading.asset_code] = reading;
        }
      }
      setTelemetryByCode(nextMap);
    }
  }, [selectedSubstationId]);

  useEffect(() => {
    void loadLiveOperationalData();
  }, [loadLiveOperationalData, refreshKey]);

  // 3. Subscribe to real-time Alert WebSocket for instant map pin halos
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

        if (
          payload.event_type === "ALERT_ACKNOWLEDGED" ||
          payload.acknowledged ||
          payload.status === "ACKNOWLEDGED" ||
          payload.status === "RESOLVED"
        ) {
          setActiveAlerts((prev) =>
            prev.filter(
              (a) =>
                !(
                  a.assetCode === payload.asset_id &&
                  a.ruleCode === payload.rule_code
                ) &&
                String(a.liveRef ?? "") !== String(payload.alert_uid ?? payload.alert_id ?? "")
            )
          );
          return;
        }

        const incoming = fromLiveAlert(payload);
        setActiveAlerts((prev) => {
          const filtered = prev.filter(
            (a) =>
              !(
                a.assetCode === incoming.assetCode &&
                a.ruleCode === incoming.ruleCode
              )
          );
          return [incoming, ...filtered].sort(
            (a, b) =>
              severityRank(b.severity) - severityRank(a.severity) ||
              b.triggeredAt.localeCompare(a.triggeredAt)
          );
        });
        setRecentAlertToast(incoming);
      },
      (connected) => setWsConnected(connected)
    );
    return unsubscribe;
  }, [selectedSubstationId]);

  // 4. Refresh specific asset telemetry when selected in Side Inspector
  useEffect(() => {
    if (!selectedGisAsset) return;
    const asset = selectedGisAsset.asset;

    // Sync AI Assistant context automatically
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

    let active = true;
    setSelectedTelemetryLoading(true);
    fetchLatestTelemetry({ asset_code: asset.asset_id, limit: 1 })
      .then((rows) => {
        if (!active || rows.length === 0) return;
        setTelemetryByCode((prev) => ({ ...prev, [asset.asset_id]: rows[0] }));
      })
      .catch(() => {
        // non-fatal if asset has no sensor readings yet
      })
      .finally(() => {
        if (active) setSelectedTelemetryLoading(false);
      });

    return () => {
      active = false;
    };
  }, [selectedGisAsset, setAssistantContext]);

  // Build per-asset alert summary map for markers & table badges
  const alertsByAssetCode = useMemo(() => {
    const map: Record<string, GisAssetAlertSummary> = {};
    for (const alert of activeAlerts) {
      const existing = map[alert.assetCode];
      if (!existing) {
        map[alert.assetCode] = {
          count: 1,
          maxSeverity: alert.severity,
          latestTitle: alert.title,
        };
      } else {
        existing.count += 1;
        if (severityRank(alert.severity) > severityRank(existing.maxSeverity)) {
          existing.maxSeverity = alert.severity;
          existing.latestTitle = alert.title;
        }
      }
    }
    return map;
  }, [activeAlerts]);

  // Apply client-side status / alerting filter on top of PostGIS spatial results
  const filteredResults = useMemo(() => {
    if (statusFilter === "ALL") return gisResults;
    if (statusFilter === "ALERTING") {
      return gisResults.filter(
        (item) =>
          Boolean(alertsByAssetCode[item.asset.asset_id]) ||
          item.asset.status === "Fault"
      );
    }
    return gisResults.filter((item) => item.asset.status === statusFilter);
  }, [gisResults, statusFilter, alertsByAssetCode]);

  // Sync filtered GIS results upward for scoped GeoJSON export
  useEffect(() => {
    onFilteredResultsChange?.(filteredResults, alertsByAssetCode);
  }, [filteredResults, alertsByAssetCode, onFilteredResultsChange]);

  const handleCenterMove = useCallback((lat: number, lon: number) => {
    setCustomCenter({
      lat,
      lon,
      label: "Custom Query Pin",
      isCustom: true,
    });
  }, []);

  const handleResetCenter = () => {
    setCustomCenter(null);
    setFitTrigger((n) => n + 1);
  };

  const handlePresetRadius = (preset: number) => {
    setRadiusKm(preset);
    setFitTrigger((n) => n + 1);
  };

  const handleFocusAssetByCode = useCallback(
    (assetCode: string) => {
      const match = gisResults.find((item) => item.asset.asset_id === assetCode);
      if (match) {
        setStatusFilter("ALL");
        setSelectedGisAsset(match);
        setRecentAlertToast(null);
        return true;
      }
      // If asset is outside current radius, locate it from realAssets and move center there
      const fallback = realAssets.find((a) => a.asset_id === assetCode && a.location);
      if (fallback?.location) {
        setCustomCenter({
          lat: fallback.location.latitude,
          lon: fallback.location.longitude,
          label: `Focus · ${fallback.asset_id}`,
          isCustom: true,
        });
        setStatusFilter("ALL");
        setAssetTypeFilter("ALL");
        setSelectedGisAsset({ asset: fallback, distance_km: 0 });
        setFitTrigger((n) => n + 1);
        setRecentAlertToast(null);
        return true;
      }
      return false;
    },
    [gisResults, realAssets]
  );

  // Honor cross-tab "View on GIS Map" requests originating from Inventory
  useEffect(() => {
    if (!focusGisAssetCode) return;
    const focused = handleFocusAssetByCode(focusGisAssetCode);
    if (focused || (!gisLoading && realAssets.length > 0)) {
      clearFocusGisAsset();
    }
  }, [
    focusGisAssetCode,
    handleFocusAssetByCode,
    clearFocusGisAsset,
    gisLoading,
    realAssets.length,
  ]);

  const handleAcknowledgeAlert = async (alert: GisUnifiedAlert) => {
    setAckBusyKey(alert.key);
    try {
      if (alert.source === "live" && alert.liveRef !== undefined) {
        await acknowledgeLiveAlert(alert.liveRef);
      } else if (alert.telemetryAlertId !== undefined) {
        await acknowledgeTelemetryAlert(alert.telemetryAlertId);
      }
      setActiveAlerts((prev) => prev.filter((a) => a.key !== alert.key));
    } catch {
      // Keep alert visible if backend rejected acknowledge
    } finally {
      setAckBusyKey(null);
    }
  };

  const selectedAlerts = useMemo(() => {
    if (!selectedGisAsset) return [];
    return activeAlerts.filter(
      (a) => a.assetCode === selectedGisAsset.asset.asset_id
    );
  }, [selectedGisAsset, activeAlerts]);

  const selectedReading = selectedGisAsset
    ? telemetryByCode[selectedGisAsset.asset.asset_id]
    : undefined;

  const alertingAssetsInView = useMemo(
    () =>
      gisResults.filter(
        (i) =>
          Boolean(alertsByAssetCode[i.asset.asset_id]) ||
          i.asset.status === "Fault"
      ).length,
    [gisResults, alertsByAssetCode]
  );

  const sqlQueryPreview = useMemo(() => {
    const clauses = [
      `ST_DWithin(geom, ST_MakePoint(${effectiveCenter.lon.toFixed(4)}, ${effectiveCenter.lat.toFixed(4)})::geography, ${(radiusKm * 1000).toFixed(0)})`,
    ];
    if (assetTypeFilter !== "ALL") {
      clauses.push(`asset_type = '${assetTypeFilter}'`);
    }
    if (selectedSubstationId) {
      clauses.push(`substation_id = ${selectedSubstationId}`);
    }
    return `SELECT id, asset_id, name, asset_type, status,\n       ROUND(ST_Distance(geom, ST_MakePoint(${effectiveCenter.lon.toFixed(4)}, ${effectiveCenter.lat.toFixed(4)})::geography) / 1000.0, 2) AS distance_km\nFROM assets\nWHERE ${clauses.join("\n  AND ")}\nORDER BY distance_km ASC;`;
  }, [effectiveCenter.lat, effectiveCenter.lon, radiusKm, assetTypeFilter, selectedSubstationId]);

  return (
    <div
      data-testid="gis-map-panel"
      className="p-4 sm:p-6 rounded-3xl border border-[#E2EAF2] bg-white shadow-[0_2px_14px_-2px_rgba(13,27,42,0.06)] space-y-5"
    >
      {/* Top Header & Operational Status Badges */}
      <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-4 pb-4 border-b border-[#EEF3FA]">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-[#E3F2FD] text-[#1565C0] flex items-center justify-center shrink-0">
              <Compass className="w-5 h-5" />
            </div>
            <h3 className="text-lg font-extrabold text-[#0D1B2A]">
              Interactive PostGIS Grid Map (SRID 4326)
            </h3>
            <span
              className={`inline-flex items-center gap-1.5 text-[10px] font-bold px-2.5 py-1 rounded-full border ${
                wsConnected
                  ? "bg-[#E8F5E9] text-[#2E7D32] border-[#A5D6A7]"
                  : "bg-[#F1F5F9] text-[#475569] border-[#CBD5E1]"
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  wsConnected ? "bg-[#2E7D32] animate-pulse" : "bg-[#64748B]"
                }`}
              />
              {wsConnected ? "Live Alerts WS" : "Alerts Synced"}
            </span>
            <Link
              href="/map"
              className="inline-flex items-center gap-1 text-[10px] font-extrabold px-2.5 py-1 rounded-full bg-[#EFF6FF] text-[#1565C0] border border-[#BFDBFE] hover:bg-[#1565C0] hover:text-white transition"
            >
              <Compass className="w-3 h-3" />
              <span>Territory Cluster Map (1,000+)</span>
            </Link>
            {activeAlerts.length > 0 && (
              <button
                type="button"
                onClick={() => handleFocusAssetByCode(activeAlerts[0].assetCode)}
                className="inline-flex items-center gap-1.5 text-[10px] font-extrabold px-2.5 py-1 rounded-full bg-[#FEF2F2] text-[#DC2626] border border-[#FCA5A5] hover:bg-[#FEE2E2] transition cursor-pointer"
              >
                <BellRing className="w-3 h-3 animate-bounce" />
                <span>
                  {activeAlerts.length} Live Alert{activeAlerts.length > 1 ? "s" : ""} · Focus
                </span>
              </button>
            )}
          </div>
          <p className="text-xs text-[#546E7A] mt-1.5 flex flex-wrap items-center gap-1.5">
            <span>Query center:</span>
            <span className="font-bold text-[#14243A]">{effectiveCenter.label}</span>
            <code className="font-mono font-bold text-[#1565C0]">
              ({effectiveCenter.lat.toFixed(4)}° N, {effectiveCenter.lon.toFixed(4)}° E)
            </code>
            <span className="text-[#94A3B8]">· Click anywhere on map or drag center pin</span>
            {customCenter && (
              <button
                type="button"
                data-testid="gis-reset-center-btn"
                onClick={handleResetCenter}
                className="inline-flex items-center gap-1 ml-1 px-2 py-0.5 rounded-lg bg-[#E3F2FD] text-[#0D47A1] hover:bg-[#1565C0] hover:text-white font-bold text-[11px] transition cursor-pointer"
              >
                <RotateCcw className="w-3 h-3" />
                <span>Reset to Substation</span>
              </button>
            )}
          </p>
        </div>

        {/* Radius Presets & Slider (1 - 100 km) */}
        <div className="flex flex-col sm:flex-row sm:items-center gap-2.5 shrink-0">
          <div className="flex flex-wrap items-center gap-1 bg-[#F4F7FC] p-1 rounded-2xl border border-[#E2EAF2]">
            {RADIUS_PRESETS.map((preset) => (
              <button
                key={preset}
                type="button"
                onClick={() => handlePresetRadius(preset)}
                className={`px-2.5 py-1 text-xs font-mono font-bold rounded-xl transition cursor-pointer ${
                  radiusKm === preset
                    ? "bg-[#1565C0] text-white shadow-sm"
                    : "text-[#546E7A] hover:text-[#0D47A1] hover:bg-white"
                }`}
              >
                {preset}km
              </button>
            ))}
          </div>

          <div className="flex items-center gap-2.5 bg-[#F4F7FC] px-3 py-1.5 rounded-2xl border border-[#E2EAF2]">
            <span className="text-[11px] font-semibold text-[#546E7A]">Radius:</span>
            <span className="font-mono font-extrabold text-[#1565C0] text-xs min-w-[54px]">
              {radiusKm.toFixed(1)} km
            </span>
            <input
              type="range"
              aria-label="Search radius in kilometers"
              min="1"
              max="100"
              step="0.5"
              value={radiusKm}
              onChange={(e) => setRadiusKm(parseFloat(e.target.value))}
              className="w-28 accent-[#1565C0] cursor-pointer"
            />
          </div>
        </div>
      </div>

      {/* Spatial Filter Bar: Asset Type + Operational Status */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[11px] font-bold uppercase tracking-wider text-[#546E7A] mr-1">
            Type:
          </span>
          {ASSET_TYPE_OPTIONS.map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => setAssetTypeFilter(t)}
              className={`px-2.5 py-1 rounded-xl text-xs font-bold border transition cursor-pointer ${
                assetTypeFilter === t
                  ? "bg-[#0D1B2A] text-white border-[#0D1B2A]"
                  : "bg-white text-[#526174] border-[#DCE3EC] hover:border-[#1565C0] hover:text-[#1565C0]"
              }`}
            >
              {t === "ALL" ? "All Equipment" : t}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[11px] font-bold uppercase tracking-wider text-[#546E7A] mr-1">
            Status:
          </span>
          {(
            [
              { id: "ALL", label: "All" },
              { id: "Active", label: "Active" },
              { id: "Maintenance", label: "Maintenance" },
              { id: "Fault", label: "Fault" },
              { id: "ALERTING", label: `Alerting (${alertingAssetsInView})` },
            ] as Array<{ id: GisStatusFilter; label: string }>
          ).map((opt) => (
            <button
              key={opt.id}
              type="button"
              onClick={() => setStatusFilter(opt.id)}
              className={`px-2.5 py-1 rounded-xl text-xs font-bold border transition cursor-pointer ${
                statusFilter === opt.id
                  ? opt.id === "Fault" || opt.id === "ALERTING"
                    ? "bg-[#DC2626] text-white border-[#DC2626]"
                    : opt.id === "Maintenance"
                      ? "bg-[#E65100] text-white border-[#E65100]"
                      : opt.id === "Active"
                        ? "bg-[#2E7D32] text-white border-[#2E7D32]"
                        : "bg-[#1565C0] text-white border-[#1565C0]"
                  : "bg-white text-[#526174] border-[#DCE3EC] hover:border-[#1565C0]"
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>

      {/* Main Interactive Map Stage + Overlaid Side Inspector Drawer */}
      <div className="relative h-[520px] rounded-2xl border border-[#D0DCE8] overflow-hidden bg-[#0F172A] shadow-sm">
        <GisLeafletMap
          center={effectiveCenter}
          radiusKm={radiusKm}
          assets={filteredResults}
          selectedAssetId={selectedGisAsset?.asset.id ?? null}
          tileLayer={tileLayer}
          alertsByAssetCode={alertsByAssetCode}
          fitTrigger={fitTrigger}
          onSelectAsset={(item) => setSelectedGisAsset(item)}
          onCenterChange={handleCenterMove}
        />

        {/* Top-Left Floating Map Layer Switcher & Fit Bounds */}
        <div className="absolute top-3 left-3 z-[25] flex flex-wrap items-center gap-2">
          <div className="inline-flex items-center gap-1 p-1 rounded-xl bg-[#0B1117]/90 backdrop-blur-md border border-white/15 shadow-lg">
            <Layers className="w-3.5 h-3.5 text-[#90CAF9] ml-1.5 mr-0.5" />
            {(
              [
                { id: "street", label: "Street" },
                { id: "dark", label: "Dark Ops" },
                { id: "satellite", label: "Satellite" },
              ] as Array<{ id: GisTileLayerId; label: string }>
            ).map((layer) => (
              <button
                key={layer.id}
                type="button"
                onClick={() => setTileLayer(layer.id)}
                className={`px-2.5 py-1 rounded-lg text-[11px] font-bold transition cursor-pointer ${
                  tileLayer === layer.id
                    ? "bg-[#1565C0] text-white shadow-sm"
                    : "text-[#CBD5E1] hover:text-white hover:bg-white/10"
                }`}
              >
                {layer.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => setFitTrigger((n) => n + 1)}
            title="Fit map to active search radius"
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-[#0B1117]/90 hover:bg-[#1565C0] backdrop-blur-md border border-white/15 text-white text-[11px] font-bold shadow-lg transition cursor-pointer"
          >
            <Maximize2 className="w-3.5 h-3.5" />
            <span>Fit Radius</span>
          </button>
        </div>

        {/* Live WebSocket Alert Toast inside Map */}
        {recentAlertToast && (
          <div className="absolute top-14 left-3 z-[28] max-w-sm rounded-2xl bg-[#7F1D1D]/95 backdrop-blur-md border border-[#FCA5A5]/60 text-white p-3 shadow-2xl flex items-start gap-2.5">
            <ShieldAlert className="w-4 h-4 text-[#FCA5A5] shrink-0 mt-0.5 animate-pulse" />
            <div className="min-w-0 flex-1 text-xs">
              <div className="font-extrabold flex items-center justify-between gap-2">
                <span className="truncate">
                  {recentAlertToast.assetCode} · {recentAlertToast.severity}
                </span>
                <button
                  type="button"
                  onClick={() => setRecentAlertToast(null)}
                  className="text-white/70 hover:text-white cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
              <p className="text-[11px] text-[#FECACA] mt-0.5 line-clamp-2">
                {recentAlertToast.title}
              </p>
              <button
                type="button"
                onClick={() => handleFocusAssetByCode(recentAlertToast.assetCode)}
                className="mt-1.5 px-2.5 py-1 rounded-lg bg-white text-[#991B1B] font-extrabold text-[10px] hover:bg-[#FEE2E2] transition cursor-pointer"
              >
                Focus Asset on Map
              </button>
            </div>
          </div>
        )}

        {/* Bottom-Left Legend & Live Spatial Count Pill */}
        <div className="absolute bottom-3 left-3 z-[25] flex flex-col gap-1.5 pointer-events-none">
          <div className="bg-[#0B1117]/90 backdrop-blur-md border border-white/15 px-3 py-1.5 rounded-xl text-[11px] font-mono text-white flex items-center gap-2 shadow-lg">
            <span
              className={`w-2 h-2 rounded-full ${
                gisLoading ? "bg-[#FFB74D] animate-pulse" : "bg-[#4CAF50]"
              }`}
            />
            <span>{gisLoading ? "Querying PostGIS..." : "Matched:"}</span>
            <strong className="text-[#64B5F6]">
              {filteredResults.length} / {gisResults.length} within {radiusKm.toFixed(1)} km
            </strong>
          </div>
          <div className="hidden sm:flex items-center gap-3 bg-[#0B1117]/85 backdrop-blur-md border border-white/15 px-3 py-1 rounded-xl text-[10px] font-semibold text-[#E2E8F0] shadow-md">
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-full bg-[#2E7D32] border border-white" />
              Active
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-full bg-[#F57C00] border border-white" />
              Maintenance
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-full bg-[#D32F2F] border border-white" />
              Fault / Alert Pulse
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-full bg-[#1565C0] border border-white" />
              Search Center
            </span>
          </div>
        </div>

        {/* Map-Integrated Side Inspector Drawer (keeps map visible on the left!) */}
        {selectedGisAsset && (
          <aside
            data-testid="gis-side-inspector"
            className="absolute top-3 right-3 bottom-3 z-[30] w-[calc(100%-24px)] sm:w-[350px] rounded-2xl border border-[#263240] bg-[#0B1117]/95 backdrop-blur-md text-white shadow-2xl flex flex-col overflow-hidden"
          >
            {/* Inspector Header */}
            <div className="px-4 py-3 bg-[#101B29] border-b border-[#1E2D40] flex items-center justify-between gap-2 shrink-0">
              <div className="flex items-center gap-2 min-w-0">
                <span className="font-mono text-xs font-extrabold text-[#90CAF9] truncate">
                  {selectedGisAsset.asset.asset_id}
                </span>
                <span
                  className={`text-[10px] font-extrabold px-2 py-0.5 rounded-full shrink-0 ${
                    selectedGisAsset.asset.status === "Fault"
                      ? "bg-[#C62828] text-white"
                      : selectedGisAsset.asset.status === "Maintenance"
                        ? "bg-[#E65100] text-white"
                        : "bg-[#2E7D32] text-white"
                  }`}
                >
                  {selectedGisAsset.asset.status.toUpperCase()}
                </span>
              </div>
              <button
                type="button"
                aria-label="Close inspector"
                onClick={() => setSelectedGisAsset(null)}
                className="p-1 rounded-lg text-[#94A3B8] hover:text-white hover:bg-white/10 transition cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* Inspector Scrollable Body */}
            <div className="p-4 space-y-3.5 overflow-y-auto flex-1">
              {/* Equipment Summary */}
              <div className="p-3 rounded-xl bg-[#131B24] border border-[#243244]">
                <h4 className="text-sm font-bold text-white leading-snug">
                  {selectedGisAsset.asset.name}
                </h4>
                <p className="text-[11px] text-[#64B5F6] mt-0.5 font-medium">
                  {selectedGisAsset.asset.asset_type} · {selectedGisAsset.asset.manufacturer}
                  {selectedGisAsset.asset.voltage_rating_kv
                    ? ` · ${selectedGisAsset.asset.voltage_rating_kv} kV`
                    : ""}
                </p>
                <div className="mt-2.5 grid grid-cols-2 gap-2 text-[11px]">
                  <div className="p-2 rounded-lg bg-[#0B1117] border border-[#1E293B]">
                    <span className="text-[#94A3B8] block text-[10px]">Distance</span>
                    <span className="font-mono font-bold text-[#64B5F6]">
                      {selectedGisAsset.distance_km.toFixed(2)} km
                    </span>
                  </div>
                  <div className="p-2 rounded-lg bg-[#0B1117] border border-[#1E293B]">
                    <span className="text-[#94A3B8] block text-[10px]">Health Score</span>
                    <span
                      className={`font-mono font-bold ${
                        selectedGisAsset.asset.health_score >= 80
                          ? "text-[#81C784]"
                          : selectedGisAsset.asset.health_score >= 60
                            ? "text-[#FFB74D]"
                            : "text-[#EF5350]"
                      }`}
                    >
                      {selectedGisAsset.asset.health_score.toFixed(0)}%
                    </span>
                  </div>
                </div>
                {selectedGisAsset.asset.location && (
                  <div className="mt-2 flex items-center justify-between text-[11px] text-[#CBD5E1] font-mono">
                    <span className="inline-flex items-center gap-1 text-[#94A3B8] font-sans">
                      <MapPin className="w-3 h-3 text-[#64B5F6]" />
                      GPS
                    </span>
                    <span>
                      {selectedGisAsset.asset.location.latitude.toFixed(4)}° N,{" "}
                      {selectedGisAsset.asset.location.longitude.toFixed(4)}° E
                    </span>
                  </div>
                )}
              </div>

              {/* Live Sensor Telemetry Card */}
              <div className="p-3 rounded-xl bg-[#131B24] border border-[#243244] space-y-2">
                <div className="flex items-center justify-between text-[11px]">
                  <span className="font-bold text-[#E2E8F0] inline-flex items-center gap-1.5">
                    <Radio className="w-3.5 h-3.5 text-[#64B5F6]" />
                    Live Sensor Telemetry
                  </span>
                  {selectedReading?.recorded_at && (
                    <span className="text-[10px] font-mono text-[#94A3B8]">
                      {new Date(selectedReading.recorded_at).toLocaleTimeString()}
                    </span>
                  )}
                </div>

                {selectedTelemetryLoading && !selectedReading ? (
                  <p className="text-[11px] text-[#94A3B8]">Loading latest telemetry...</p>
                ) : selectedReading ? (
                  <div className="grid grid-cols-2 gap-2 text-[11px]">
                    <div className="p-2 rounded-lg bg-[#0B1117] border border-[#1E293B]">
                      <span className="text-[#94A3B8] flex items-center gap-1 text-[10px]">
                        <Thermometer className="w-3 h-3 text-[#FFB74D]" />
                        Temperature
                      </span>
                      <span
                        className={`font-mono font-bold ${
                          (selectedReading.temperature_c ?? 0) > 85
                            ? "text-[#EF5350]"
                            : "text-white"
                        }`}
                      >
                        {selectedReading.temperature_c != null
                          ? `${selectedReading.temperature_c.toFixed(1)} °C`
                          : "—"}
                      </span>
                    </div>
                    <div className="p-2 rounded-lg bg-[#0B1117] border border-[#1E293B]">
                      <span className="text-[#94A3B8] flex items-center gap-1 text-[10px]">
                        <Gauge className="w-3 h-3 text-[#64B5F6]" />
                        Feeder Load
                      </span>
                      <span
                        className={`font-mono font-bold ${
                          (selectedReading.load_percent ?? 0) > 90
                            ? "text-[#EF5350]"
                            : "text-white"
                        }`}
                      >
                        {selectedReading.load_percent != null
                          ? `${selectedReading.load_percent.toFixed(1)} %`
                          : "—"}
                      </span>
                    </div>
                    <div className="p-2 rounded-lg bg-[#0B1117] border border-[#1E293B]">
                      <span className="text-[#94A3B8] flex items-center gap-1 text-[10px]">
                        <Zap className="w-3 h-3 text-[#81C784]" />
                        Voltage RMS
                      </span>
                      <span className="font-mono font-bold text-white">
                        {selectedReading.voltage_rms != null
                          ? `${selectedReading.voltage_rms.toFixed(1)} V`
                          : "—"}
                      </span>
                    </div>
                    <div className="p-2 rounded-lg bg-[#0B1117] border border-[#1E293B]">
                      <span className="text-[#94A3B8] flex items-center gap-1 text-[10px]">
                        <Activity className="w-3 h-3 text-[#A5B4FC]" />
                        Current
                      </span>
                      <span className="font-mono font-bold text-white">
                        {selectedReading.current_a != null
                          ? `${selectedReading.current_a.toFixed(2)} A`
                          : "—"}
                      </span>
                    </div>
                  </div>
                ) : (
                  <p className="text-[11px] text-[#94A3B8]">
                    No live SCADA sensor packet ingested for this asset yet.
                  </p>
                )}
              </div>

              {/* Active Alerts for Selected Asset */}
              <div className="p-3 rounded-xl bg-[#131B24] border border-[#243244] space-y-2">
                <div className="flex items-center justify-between text-[11px]">
                  <span className="font-bold text-[#E2E8F0] inline-flex items-center gap-1.5">
                    <AlertTriangle
                      className={`w-3.5 h-3.5 ${
                        selectedAlerts.length > 0 ? "text-[#EF5350]" : "text-[#81C784]"
                      }`}
                    />
                    Active Alerts ({selectedAlerts.length})
                  </span>
                </div>

                {selectedAlerts.length === 0 ? (
                  <div className="text-[11px] text-[#81C784] flex items-center gap-1.5">
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    <span>No active threshold alerts on this asset.</span>
                  </div>
                ) : (
                  <div className="space-y-2">
                    {selectedAlerts.map((alert) => (
                      <div
                        key={alert.key}
                        className="p-2.5 rounded-lg bg-[#1F1215] border border-[#7F1D1D] space-y-1.5"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[10px] font-extrabold px-1.5 py-0.5 rounded bg-[#DC2626] text-white">
                            {alert.severity}
                          </span>
                          {alert.metricValue != null && (
                            <span className="text-[10px] font-mono font-bold text-[#FCA5A5]">
                              {alert.metricName}: {alert.metricValue}
                              {alert.unit ? ` ${alert.unit}` : ""}
                              {alert.threshold != null ? ` (limit ${alert.threshold})` : ""}
                            </span>
                          )}
                        </div>
                        <p className="text-[11px] font-bold text-white leading-snug">
                          {alert.title}
                        </p>
                        {canOperate && (
                          <button
                            type="button"
                            disabled={ackBusyKey === alert.key}
                            onClick={() => void handleAcknowledgeAlert(alert)}
                            className="w-full py-1 rounded-lg bg-[#DC2626]/20 hover:bg-[#DC2626] text-[#FECACA] hover:text-white border border-[#EF4444]/40 text-[10px] font-bold transition cursor-pointer disabled:opacity-50"
                          >
                            {ackBusyKey === alert.key ? "Acknowledging..." : "Acknowledge Alert"}
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* Inspector Sticky Action Footer */}
            <div className="p-3 bg-[#101B29] border-t border-[#1E2D40] space-y-2 shrink-0">
              <div className="flex gap-2">
                {canOperate && (
                  <button
                    type="button"
                    onClick={() => {
                      const code = selectedGisAsset.asset.asset_id;
                      setSelectedGisAsset(null);
                      requestCreateWorkOrder(code);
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
                    const target = selectedGisAsset.asset;
                    const alertContext = selectedAlerts[0]
                      ? `${selectedAlerts[0].title} (${selectedAlerts[0].metricName ?? ""} ${selectedAlerts[0].metricValue ?? ""})`
                      : "";
                    const queryText = alertContext
                      ? `${target.manufacturer} ${target.asset_type} troubleshooting for ${alertContext}`
                      : target.status === "Fault"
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
                  className="flex-1 py-2 px-2.5 rounded-xl bg-[#64B5F6] hover:bg-[#90CAF9] text-[#0D1B2A] font-extrabold text-[11px] flex items-center justify-center gap-1.5 transition cursor-pointer"
                >
                  <Sparkles className="w-3.5 h-3.5" />
                  <span>Ask AI Assistant</span>
                </button>
              </div>
              <button
                type="button"
                onClick={() => {
                  const code = selectedGisAsset.asset.asset_id;
                  setSearchQuery(code);
                  setSelectedGisAsset(null);
                  setActiveTab("inventory");
                }}
                className="w-full py-1.5 px-3 rounded-xl bg-[#131B24] hover:bg-[#1E2631] border border-[#334155] text-[#CBD5E1] hover:text-white font-bold text-[11px] transition cursor-pointer"
              >
                Open in Equipment Inventory
              </button>
            </div>
          </aside>
        )}
      </div>

      {gisError && (
        <div className="p-3.5 rounded-2xl border border-[#FCA5A5] bg-[#FEE2E2] text-[#B91C1C] text-xs font-semibold">
          {gisError}
        </div>
      )}

      {/* Collapsible PostGIS Spatial SQL Preview (Great for defense demos, unobtrusive by default) */}
      <div className="rounded-2xl bg-[#101720] border border-[#263240] overflow-hidden">
        <button
          type="button"
          data-testid="gis-sql-toggle-btn"
          onClick={() => setSqlExpanded((prev) => !prev)}
          className="w-full px-4 py-3 flex flex-wrap items-center justify-between gap-2 text-xs font-mono hover:bg-[#16202C] transition cursor-pointer"
        >
          <div className="flex items-center gap-2 text-[#64B5F6]">
            <Crosshair className="w-4 h-4 shrink-0" />
            <span className="font-bold">PostGIS Spatial Query (/assets/spatial/radius)</span>
          </div>
          <div className="flex items-center gap-4 text-[#CBD5E1] text-[11px]">
            <span>
              API Latency:{" "}
              <strong className="text-[#81C784]">
                {gisLatencyMs !== null ? `${gisLatencyMs} ms` : "—"}
              </strong>
            </span>
            <span>
              Zone Area:{" "}
              <strong className="text-[#64B5F6]">
                {(Math.PI * Math.pow(radiusKm, 2)).toFixed(1)} km²
              </strong>
            </span>
            <span className="inline-flex items-center gap-1 text-[#90CAF9] font-bold">
              {sqlExpanded ? (
                <>
                  Hide SQL <ChevronUp className="w-3.5 h-3.5" />
                </>
              ) : (
                <>
                  Show SQL <ChevronDown className="w-3.5 h-3.5" />
                </>
              )}
            </span>
          </div>
        </button>
        {sqlExpanded && (
          <div className="px-4 pb-4 pt-1 border-t border-[#263240]">
            <pre
              data-testid="gis-sql-preview"
              className="text-[11px] font-mono text-[#E2E8F0] whitespace-pre-wrap break-words p-3 bg-[#131B24] rounded-xl border border-[#263240] leading-relaxed"
            >
              {sqlQueryPreview}
            </pre>
          </div>
        )}
      </div>

      {/* Filtered In-Radius Assets Table */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="text-xs font-bold uppercase tracking-wider text-[#546E7A]">
            Assets Within {radiusKm.toFixed(1)} km ({filteredResults.length} Shown
            {filteredResults.length !== gisResults.length
              ? ` of ${gisResults.length}`
              : ""}
            )
          </h4>
          <span className="text-xs text-[#1565C0] font-mono font-bold">
            Sorted by Proximity ASC · Click any row to focus on map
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
                <th className="py-3 px-3 whitespace-nowrap">Status / Alerts</th>
                <th className="py-3 px-3 text-right whitespace-nowrap">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#EEF3FA] font-mono bg-white">
              {gisLoading && filteredResults.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-8 text-center text-[#546E7A] font-sans">
                    Querying spatial asset locations...
                  </td>
                </tr>
              ) : filteredResults.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-8 text-center text-[#546E7A] font-sans">
                    No geolocated assets matched within {radiusKm.toFixed(1)} km for the active filters. Try expanding the radius or clearing filters.
                  </td>
                </tr>
              ) : (
                filteredResults.map((item) => {
                  const asset = item.asset;
                  const alertInfo = alertsByAssetCode[asset.asset_id];
                  const isSelected = selectedGisAsset?.asset.id === asset.id;
                  return (
                    <tr
                      key={asset.id}
                      onClick={() => setSelectedGisAsset(item)}
                      className={`transition cursor-pointer ${
                        isSelected
                          ? "bg-[#E3F2FD]/70"
                          : "hover:bg-[#F4F7FC]"
                      }`}
                    >
                      <td className="py-3 px-3 font-bold text-[#0D47A1] whitespace-nowrap">
                        {asset.asset_id}
                      </td>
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
                        <div className="flex items-center gap-1.5">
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
                          {alertInfo && (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-extrabold font-sans bg-[#DC2626] text-white">
                              <BellRing className="w-2.5 h-2.5" />
                              {alertInfo.count}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="py-3 px-3 text-right whitespace-nowrap">
                        <button
                          type="button"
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
  );
}
