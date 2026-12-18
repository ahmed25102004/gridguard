import type { Asset, AssetType } from "../../lib/api/assets";
import type { MapAssetNode } from "./AssetMarker";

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
