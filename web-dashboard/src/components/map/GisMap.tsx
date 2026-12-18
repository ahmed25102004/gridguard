"use client";

import React, { useEffect, useMemo, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import "leaflet.markercluster/dist/MarkerCluster.css";
import "leaflet.markercluster/dist/MarkerCluster.Default.css";
import "leaflet.markercluster";
import {
  MapContainer,
  ScaleControl,
  TileLayer,
  ZoomControl,
  useMap,
} from "react-leaflet";
import {
  LeafletProvider,
  extendContext,
  useLeafletContext,
} from "@react-leaflet/core";
import AssetMarker, { MapAssetNode } from "./AssetMarker";

export type TerritoryTileLayer = "street" | "dark" | "satellite";

export interface GisMapProps {
  nodes: MapAssetNode[];
  selectedNodeId?: number | null;
  tileLayer?: TerritoryTileLayer;
  center?: [number, number];
  zoom?: number;
  fitTrigger?: number;
  onSelectNode?: (node: MapAssetNode) => void;
}

const TILE_LAYERS: Record<
  TerritoryTileLayer,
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
    attribution:
      "Tiles &copy; Esri &mdash; Source: Esri, Maxar, Earthstar Geographics",
    maxZoom: 18,
  },
};

// Default utility service territory center: Cairo – Nile Delta – Alexandria grid corridor
export const UTILITY_TERRITORY_CENTER: [number, number] = [30.35, 31.05];
export const UTILITY_TERRITORY_ZOOM = 8;

function createClusterBadgeIcon(cluster: L.MarkerCluster): L.DivIcon {
  const children = cluster.getAllChildMarkers();
  const count = cluster.getChildCount();

  let hasFault = false;
  let hasWarning = false;
  for (let i = 0; i < children.length; i += 1) {
    const title = children[i].options.title || "";
    if (title.includes("tier:fault")) {
      hasFault = true;
      break;
    }
    if (title.includes("tier:warning")) {
      hasWarning = true;
    }
  }

  const bg = hasFault ? "#DC2626" : hasWarning ? "#F57C00" : "#2E7D32";
  const ring = hasFault
    ? "rgba(220, 38, 38, 0.32)"
    : hasWarning
      ? "rgba(245, 124, 0, 0.30)"
      : "rgba(46, 125, 50, 0.28)";
  const size = count >= 250 ? 48 : count >= 50 ? 42 : 36;

  return L.divIcon({
    className: "gridguard-marker-cluster-icon",
    html: `
      <div style="
        width:${size}px;
        height:${size}px;
        border-radius:9999px;
        background:${ring};
        display:flex;
        align-items:center;
        justify-content:center;
      ">
        <div style="
          width:${size - 8}px;
          height:${size - 8}px;
          border-radius:9999px;
          background:${bg};
          border:2px solid #FFFFFF;
          color:#FFFFFF;
          font-weight:800;
          font-size:${count >= 100 ? "11px" : "12px"};
          font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
          display:flex;
          align-items:center;
          justify-content:center;
          box-shadow:0 4px 12px rgba(0,0,0,0.35);
        ">${count}</div>
      </div>
    `,
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
  });
}

function MarkerClusterLayer({ children }: { children: React.ReactNode }) {
  const ctx = useLeafletContext();
  const [clusterGroup, setClusterGroup] =
    useState<L.MarkerClusterGroup | null>(null);

  useEffect(() => {
    const group = L.markerClusterGroup({
      chunkedLoading: true,
      chunkInterval: 40,
      chunkDelay: 10,
      maxClusterRadius: 52,
      spiderfyOnMaxZoom: true,
      showCoverageOnHover: false,
      zoomToBoundsOnClick: true,
      removeOutsideVisibleBounds: true,
      iconCreateFunction: createClusterBadgeIcon,
    });

    const container = ctx.layerContainer || ctx.map;
    container.addLayer(group);
    setClusterGroup(group);

    return () => {
      group.clearLayers();
      container.removeLayer(group);
      setClusterGroup(null);
    };
  }, [ctx]);

  const clusterContext = useMemo(
    () =>
      clusterGroup
        ? extendContext(ctx, { layerContainer: clusterGroup })
        : null,
    [ctx, clusterGroup]
  );

  if (!clusterContext) return null;
  return <LeafletProvider value={clusterContext}>{children}</LeafletProvider>;
}

function MapViewportSync({
  nodes,
  selectedNodeId,
  fitTrigger,
}: {
  nodes: MapAssetNode[];
  selectedNodeId?: number | null;
  fitTrigger?: number;
}) {
  const map = useMap();

  useEffect(() => {
    if (!nodes.length) return;
    try {
      const bounds = L.latLngBounds(
        nodes.map((n) => [n.latitude, n.longitude] as [number, number])
      );
      if (bounds.isValid()) {
        map.fitBounds(bounds, { padding: [36, 36], maxZoom: 14 });
      }
    } catch {
      // ignore in headless test environments
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fitTrigger]);

  useEffect(() => {
    if (selectedNodeId == null) return;
    const target = nodes.find((n) => n.id === selectedNodeId);
    if (!target) return;
    try {
      const nextZoom = Math.max(map.getZoom(), 13);
      map.setView([target.latitude, target.longitude], nextZoom, {
        animate: true,
      });
    } catch {
      // ignore in headless test environments
    }
  }, [selectedNodeId, nodes, map]);

  return null;
}

export function GisMap({
  nodes,
  selectedNodeId = null,
  tileLayer = "street",
  center = UTILITY_TERRITORY_CENTER,
  zoom = UTILITY_TERRITORY_ZOOM,
  fitTrigger = 0,
  onSelectNode,
}: GisMapProps) {
  const tileCfg = TILE_LAYERS[tileLayer];

  return (
    <div
      data-testid="sprint6-react-leaflet-map"
      data-node-count={nodes.length}
      data-tile-layer={tileLayer}
      className="gridguard-leaflet-root w-full h-full min-h-[540px] rounded-2xl overflow-hidden"
    >
      <MapContainer
        center={center}
        zoom={zoom}
        zoomControl={false}
        preferCanvas={true}
        className="w-full h-full min-h-[540px]"
      >
        <TileLayer
          key={tileLayer}
          url={tileCfg.url}
          attribution={tileCfg.attribution}
          maxZoom={tileCfg.maxZoom}
        />
        <ZoomControl position="bottomright" />
        <ScaleControl position="bottomright" imperial={false} />

        <MapViewportSync
          nodes={nodes}
          selectedNodeId={selectedNodeId}
          fitTrigger={fitTrigger}
        />

        <MarkerClusterLayer>
          {nodes.map((node) => (
            <AssetMarker
              key={node.asset_id}
              node={node}
              isSelected={selectedNodeId === node.id}
              onSelect={onSelectNode}
            />
          ))}
        </MarkerClusterLayer>
      </MapContainer>
    </div>
  );
}

export default GisMap;
