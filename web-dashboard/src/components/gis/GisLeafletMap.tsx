"use client";

import React, { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { SpatialRadiusAssetItem } from "../../lib/api/assets";

export type GisTileLayerId = "street" | "dark" | "satellite";

export interface GisMapCenter {
  lat: number;
  lon: number;
  label: string;
  isCustom?: boolean;
}

export interface GisAssetAlertSummary {
  count: number;
  maxSeverity: "CRITICAL" | "WARNING" | "INFO";
  latestTitle: string;
}

export interface GisLeafletMapProps {
  center: GisMapCenter;
  radiusKm: number;
  assets: SpatialRadiusAssetItem[];
  selectedAssetId: number | null;
  tileLayer: GisTileLayerId;
  alertsByAssetCode: Record<string, GisAssetAlertSummary>;
  fitTrigger: number;
  onSelectAsset: (item: SpatialRadiusAssetItem) => void;
  onCenterChange: (lat: number, lon: number) => void;
}

const TILE_CONFIGS: Record<
  GisTileLayerId,
  { url: string; attribution: string; maxZoom: number }
> = {
  street: {
    url: "https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png",
    attribution:
      '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attributions">CARTO</a>',
    maxZoom: 19,
  },
  dark: {
    url: "https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png",
    attribution:
      '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attributions">CARTO</a>',
    maxZoom: 19,
  },
  satellite: {
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    attribution: "Tiles &copy; Esri &mdash; Source: Esri, Maxar, Earthstar Geographics",
    maxZoom: 18,
  },
};

function getAssetGlyph(assetType: string): string {
  switch (assetType) {
    case "Transformer":
      return "TR";
    case "Switch":
      return "SW";
    case "Cable":
      return "CB";
    case "Meter":
      return "MT";
    case "Pole":
      return "PL";
    default:
      return "AS";
  }
}

function getStatusColors(status: string): { bg: string; border: string } {
  if (status === "Fault") {
    return { bg: "#D32F2F", border: "#FFCDD2" };
  }
  if (status === "Maintenance") {
    return { bg: "#F57C00", border: "#FFE0B2" };
  }
  if (status === "Decommissioned") {
    return { bg: "#64748B", border: "#CBD5E1" };
  }
  return { bg: "#2E7D32", border: "#C8E6C9" };
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function createAssetMarkerIcon(
  item: SpatialRadiusAssetItem,
  isSelected: boolean,
  alertSummary?: GisAssetAlertSummary
): L.DivIcon {
  const { asset } = item;
  const colors = getStatusColors(asset.status);
  const glyph = getAssetGlyph(asset.asset_type);
  const hasAlert = Boolean(alertSummary && alertSummary.count > 0);
  const isCriticalPulse =
    asset.status === "Fault" || alertSummary?.maxSeverity === "CRITICAL";
  const haloColor = isCriticalPulse
    ? "rgba(239, 68, 68, 0.55)"
    : "rgba(245, 158, 11, 0.55)";
  const showHalo = hasAlert || asset.status === "Fault";

  const size = isSelected ? 36 : 30;
  const ringStyle = isSelected
    ? "box-shadow: 0 0 0 4px rgba(21,101,192,0.45), 0 6px 14px rgba(0,0,0,0.42); transform: scale(1.08);"
    : "box-shadow: 0 4px 10px rgba(0,0,0,0.35);";

  const alertBadgeHtml = hasAlert
    ? `<span style="position:absolute;top:-6px;right:-6px;min-width:17px;height:17px;padding:0 4px;border-radius:9999px;background:${
        alertSummary!.maxSeverity === "CRITICAL" ? "#DC2626" : "#D97706"
      };color:#FFFFFF;border:1.5px solid #FFFFFF;font-size:9px;font-weight:800;display:flex;align-items:center;justify-content:center;font-family:ui-monospace,monospace;">${
        alertSummary!.count
      }</span>`
    : "";

  const html = `
    <div style="position:relative;width:${size}px;height:${size}px;display:flex;align-items:center;justify-content:center;">
      ${
        showHalo
          ? `<span class="gis-alert-halo" style="background:${haloColor};"></span>`
          : ""
      }
      <div style="
        position:relative;
        width:${size}px;
        height:${size}px;
        border-radius:9999px;
        background:${colors.bg};
        border:2.5px solid ${isSelected ? "#FFFFFF" : colors.border};
        color:#FFFFFF;
        font-size:${isSelected ? "11px" : "10px"};
        font-weight:800;
        font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
        letter-spacing:-0.03em;
        display:flex;
        align-items:center;
        justify-content:center;
        transition:transform 150ms ease;
        ${ringStyle}
      ">
        ${escapeHtml(glyph)}
        ${alertBadgeHtml}
      </div>
    </div>
  `;

  return L.divIcon({
    className: "gridguard-asset-marker-icon",
    html,
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
  });
}

function createCenterPinIcon(isCustom: boolean): L.DivIcon {
  const bg = isCustom ? "#0284C7" : "#1565C0";
  const html = `
    <div style="position:relative;width:30px;height:30px;display:flex;align-items:center;justify-content:center;">
      <div style="
        width:26px;
        height:26px;
        border-radius:9999px;
        background:${bg};
        border:3px solid #FFFFFF;
        box-shadow:0 0 0 3px rgba(21,101,192,0.35), 0 6px 14px rgba(0,0,0,0.4);
        display:flex;
        align-items:center;
        justify-content:center;
        color:#FFFFFF;
        font-size:12px;
        font-weight:900;
        cursor:grab;
      ">&#9889;</div>
    </div>
  `;
  return L.divIcon({
    className: "gridguard-center-pin-icon",
    html,
    iconSize: [30, 30],
    iconAnchor: [15, 15],
  });
}

export default function GisLeafletMap({
  center,
  radiusKm,
  assets,
  selectedAssetId,
  tileLayer,
  alertsByAssetCode,
  fitTrigger,
  onSelectAsset,
  onCenterChange,
}: GisLeafletMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const tileLayerRef = useRef<L.TileLayer | null>(null);
  const circleRef = useRef<L.Circle | null>(null);
  const centerMarkerRef = useRef<L.Marker | null>(null);
  const assetLayerGroupRef = useRef<L.LayerGroup | null>(null);

  const onSelectAssetRef = useRef(onSelectAsset);
  onSelectAssetRef.current = onSelectAsset;

  const onCenterChangeRef = useRef(onCenterChange);
  onCenterChangeRef.current = onCenterChange;

  // 1. Initialize Leaflet map instance cleanly (StrictMode-safe)
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    // Clear leftover Leaflet id if React StrictMode remounts rapidly
    if ((el as unknown as { _leaflet_id?: number })._leaflet_id) {
      delete (el as unknown as { _leaflet_id?: number })._leaflet_id;
    }

    const map = L.map(el, {
      center: [center.lat, center.lon],
      zoom: 12,
      zoomControl: false,
      preferCanvas: true,
    });

    L.control.zoom({ position: "bottomright" }).addTo(map);
    L.control.scale({ position: "bottomright", imperial: false }).addTo(map);

    const cfg = TILE_CONFIGS[tileLayer];
    tileLayerRef.current = L.tileLayer(cfg.url, {
      attribution: cfg.attribution,
      maxZoom: cfg.maxZoom,
    }).addTo(map);

    const circle = L.circle([center.lat, center.lon], {
      radius: radiusKm * 1000,
      color: "#1565C0",
      weight: 2,
      dashArray: "6 6",
      fillColor: "#1E88E5",
      fillOpacity: 0.1,
    }).addTo(map);
    circleRef.current = circle;

    const centerMarker = L.marker([center.lat, center.lon], {
      draggable: true,
      icon: createCenterPinIcon(Boolean(center.isCustom)),
      zIndexOffset: 500,
    }).addTo(map);

    centerMarker.bindTooltip(
      `<div style="font-weight:700;">${escapeHtml(center.label)}</div><div style="opacity:0.8;font-size:10px;">Drag pin or click map to move query center</div>`,
      { direction: "top", offset: [0, -14] }
    );

    centerMarker.on("dragend", () => {
      const pos = centerMarker.getLatLng();
      onCenterChangeRef.current(
        Number(pos.lat.toFixed(5)),
        Number(pos.lng.toFixed(5))
      );
    });
    centerMarkerRef.current = centerMarker;

    const assetGroup = L.layerGroup().addTo(map);
    assetLayerGroupRef.current = assetGroup;

    map.on("click", (evt: L.LeafletMouseEvent) => {
      onCenterChangeRef.current(
        Number(evt.latlng.lat.toFixed(5)),
        Number(evt.latlng.lng.toFixed(5))
      );
    });

    mapRef.current = map;

    // Fit initial search circle smoothly
    try {
      const bounds = circle.getBounds();
      if (bounds.isValid()) {
        map.fitBounds(bounds, { padding: [36, 36], maxZoom: 15 });
      }
    } catch {
      // ignore initial fit errors in non-layout environments
    }

    return () => {
      map.remove();
      mapRef.current = null;
      tileLayerRef.current = null;
      circleRef.current = null;
      centerMarkerRef.current = null;
      assetLayerGroupRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 2. Switch tile layers live without resetting map viewport
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    if (tileLayerRef.current) {
      map.removeLayer(tileLayerRef.current);
    }
    const cfg = TILE_CONFIGS[tileLayer];
    tileLayerRef.current = L.tileLayer(cfg.url, {
      attribution: cfg.attribution,
      maxZoom: cfg.maxZoom,
    }).addTo(map);
  }, [tileLayer]);

  // 3. Sync search center pin and radius circle
  useEffect(() => {
    const map = mapRef.current;
    const circle = circleRef.current;
    const centerMarker = centerMarkerRef.current;
    if (!map || !circle || !centerMarker) return;

    const latLng: L.LatLngExpression = [center.lat, center.lon];
    circle.setLatLng(latLng);
    circle.setRadius(radiusKm * 1000);

    centerMarker.setLatLng(latLng);
    centerMarker.setIcon(createCenterPinIcon(Boolean(center.isCustom)));
    centerMarker.setTooltipContent(
      `<div style="font-weight:700;">${escapeHtml(center.label)}</div><div style="opacity:0.8;font-size:10px;">${center.lat.toFixed(4)}&deg; N, ${center.lon.toFixed(4)}&deg; E &bull; Drag to move</div>`
    );
  }, [center.lat, center.lon, center.label, center.isCustom, radiusKm]);

  // 4. Re-fit viewport whenever fitTrigger increments (substation reset / preset / Fit Radius button)
  useEffect(() => {
    const map = mapRef.current;
    const circle = circleRef.current;
    if (!map || !circle) return;

    try {
      const bounds = circle.getBounds();
      if (bounds.isValid()) {
        map.fitBounds(bounds, { padding: [36, 36], maxZoom: 15, animate: true });
      }
    } catch {
      // ignore if container hidden
    }
  }, [fitTrigger]);

  // 5. Render spatial asset markers + pulsing alert halos + hover tooltips
  useEffect(() => {
    const group = assetLayerGroupRef.current;
    const map = mapRef.current;
    if (!group || !map) return;

    group.clearLayers();

    for (const item of assets) {
      const loc = item.asset.location;
      if (!loc || typeof loc.latitude !== "number" || typeof loc.longitude !== "number") {
        continue;
      }
      const isSelected = selectedAssetId === item.asset.id;
      const alertInfo = alertsByAssetCode[item.asset.asset_id];
      const marker = L.marker([loc.latitude, loc.longitude], {
        icon: createAssetMarkerIcon(item, isSelected, alertInfo),
        zIndexOffset: isSelected ? 400 : alertInfo ? 250 : 100,
      });

      const alertLine = alertInfo
        ? `<div style="margin-top:3px;color:${
            alertInfo.maxSeverity === "CRITICAL" ? "#FCA5A5" : "#FCD34D"
          };font-weight:700;">&#9888; ${alertInfo.count} Active Alert${
            alertInfo.count > 1 ? "s" : ""
          }: ${escapeHtml(alertInfo.latestTitle)}</div>`
        : "";

      marker.bindTooltip(
        `<div style="min-width:165px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
            <span style="font-family:ui-monospace,monospace;font-weight:800;color:#90CAF9;">${escapeHtml(
              item.asset.asset_id
            )}</span>
            <span style="font-size:10px;opacity:0.85;">${item.distance_km.toFixed(2)} km</span>
          </div>
          <div style="font-weight:700;margin-top:2px;">${escapeHtml(item.asset.name)}</div>
          <div style="font-size:10px;opacity:0.85;margin-top:2px;">
            ${escapeHtml(item.asset.asset_type)} &bull; ${escapeHtml(
              item.asset.status
            )} &bull; Health ${item.asset.health_score.toFixed(0)}%
          </div>
          ${alertLine}
        </div>`,
        { direction: "top", offset: [0, -16], opacity: 0.98 }
      );

      marker.on("click", (evt: L.LeafletMouseEvent) => {
        L.DomEvent.stopPropagation(evt);
        onSelectAssetRef.current(item);
      });

      marker.addTo(group);

      if (isSelected) {
        map.panTo([loc.latitude, loc.longitude], { animate: true, duration: 0.4 });
      }
    }
  }, [assets, selectedAssetId, alertsByAssetCode]);

  return (
    <div
      ref={containerRef}
      data-testid="gis-leaflet-map-canvas"
      className="gridguard-leaflet-root w-full h-full min-h-[460px] rounded-2xl overflow-hidden"
    />
  );
}
