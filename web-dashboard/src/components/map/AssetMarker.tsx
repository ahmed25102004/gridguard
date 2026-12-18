"use client";

import React, { useMemo } from "react";
import L from "leaflet";
import { Marker, Tooltip } from "react-leaflet";
import {
  MapAssetNode,
  MapPinTier,
  resolveMapPinTier,
} from "./mapTypes";

export { resolveMapPinTier };
export type { MapAssetNode, MapPinTier };

export interface AssetMarkerProps {
  node: MapAssetNode;
  isSelected?: boolean;
  onSelect?: (node: MapAssetNode) => void;
}

function getTypeCode(assetType: string): string {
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

const TIER_PALETTE: Record<
  MapPinTier,
  { bg: string; border: string; halo: string; label: string }
> = {
  active: {
    bg: "#2E7D32",
    border: "#C8E6C9",
    halo: "rgba(46, 125, 50, 0.35)",
    label: "Active",
  },
  warning: {
    bg: "#F57C00",
    border: "#FFE0B2",
    halo: "rgba(245, 158, 11, 0.50)",
    label: "Warning",
  },
  fault: {
    bg: "#D32F2F",
    border: "#FFCDD2",
    halo: "rgba(239, 68, 68, 0.58)",
    label: "Fault / Outage",
  },
};

// Icon cache avoids regenerating identical DivIcon HTML across 1,000+ clustered pins
const ICON_CACHE = new Map<string, L.DivIcon>();

export function buildAssetPinIcon(
  tier: MapPinTier,
  assetType: string,
  isSelected: boolean,
  alertCount: number
): L.DivIcon {
  const cappedAlerts = Math.min(alertCount, 9);
  const cacheKey = `${tier}:${assetType}:${isSelected ? 1 : 0}:${cappedAlerts}`;
  const cached = ICON_CACHE.get(cacheKey);
  if (cached) return cached;

  const palette = TIER_PALETTE[tier];
  const glyph = getTypeCode(assetType);
  const size = isSelected ? 36 : 28;
  const showHalo = tier === "fault" || cappedAlerts > 0;

  const badgeHtml =
    cappedAlerts > 0
      ? `<span style="position:absolute;top:-5px;right:-5px;min-width:16px;height:16px;padding:0 3px;border-radius:9999px;background:${
          tier === "fault" ? "#B91C1C" : "#D97706"
        };color:#FFFFFF;border:1.5px solid #FFFFFF;font-size:9px;font-weight:800;display:flex;align-items:center;justify-content:center;font-family:ui-monospace,monospace;">${cappedAlerts}</span>`
      : "";

  const icon = L.divIcon({
    className: `gridguard-cluster-pin gridguard-pin-${tier}`,
    html: `
      <div data-pin-tier="${tier}" style="position:relative;width:${size}px;height:${size}px;display:flex;align-items:center;justify-content:center;">
        ${
          showHalo
            ? `<span class="gis-alert-halo" style="background:${palette.halo};"></span>`
            : ""
        }
        <div style="
          position:relative;
          width:${size}px;
          height:${size}px;
          border-radius:9999px;
          background:${palette.bg};
          border:2.5px solid ${isSelected ? "#FFFFFF" : palette.border};
          color:#FFFFFF;
          font-size:${isSelected ? "11px" : "10px"};
          font-weight:800;
          font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
          display:flex;
          align-items:center;
          justify-content:center;
          box-shadow:${
            isSelected
              ? "0 0 0 4px rgba(21,101,192,0.45), 0 6px 14px rgba(0,0,0,0.42)"
              : "0 3px 8px rgba(0,0,0,0.34)"
          };
        ">
          ${glyph}
          ${badgeHtml}
        </div>
      </div>
    `,
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
  });

  ICON_CACHE.set(cacheKey, icon);
  return icon;
}

function AssetMarkerComponent({
  node,
  isSelected = false,
  onSelect,
}: AssetMarkerProps) {
  const tier = resolveMapPinTier(node);
  const palette = TIER_PALETTE[tier];

  const icon = useMemo(
    () =>
      buildAssetPinIcon(
        tier,
        node.asset_type,
        isSelected,
        node.alertCount ?? 0
      ),
    [tier, node.asset_type, isSelected, node.alertCount]
  );

  // Attach tier metadata to marker options so leaflet.markercluster can color clusters by worst child severity
  const markerOptions = useMemo(
    () => ({ title: `${node.asset_id} (${palette.label}|tier:${tier})` }),
    [node.asset_id, palette.label, tier]
  );

  return (
    <Marker
      position={[node.latitude, node.longitude]}
      icon={icon}
      title={markerOptions.title}
      zIndexOffset={isSelected ? 400 : tier === "fault" ? 250 : tier === "warning" ? 150 : 50}
      eventHandlers={{
        click: () => onSelect?.(node),
      }}
    >
      <Tooltip direction="top" offset={[0, -14]} opacity={0.96}>
        <div className="min-w-[165px] space-y-0.5">
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono font-extrabold text-[#90CAF9]">
              {node.asset_id}
            </span>
            <span
              className={`text-[10px] font-extrabold px-1.5 py-0.5 rounded ${
                tier === "fault"
                  ? "bg-[#DC2626] text-white"
                  : tier === "warning"
                    ? "bg-[#F57C00] text-white"
                    : "bg-[#2E7D32] text-white"
              }`}
            >
              {palette.label}
            </span>
          </div>
          <div className="font-bold text-white text-[11px] leading-snug">
            {node.name}
          </div>
          <div className="text-[10px] text-[#CBD5E1]">
            {node.asset_type} · {node.manufacturer} · Health{" "}
            {node.health_score.toFixed(0)}%
          </div>
          {node.alertCount && node.alertCount > 0 ? (
            <div className="text-[10px] font-bold text-[#FCA5A5]">
              ⚠ {node.alertCount} Alert{node.alertCount > 1 ? "s" : ""}
              {node.latestAlertTitle ? `: ${node.latestAlertTitle}` : ""}
            </div>
          ) : null}
        </div>
      </Tooltip>
    </Marker>
  );
}

export const AssetMarker = React.memo(AssetMarkerComponent);
export default AssetMarker;
