import type { Asset } from "../../lib/api/assets";

export type MapPinTier = "active" | "warning" | "fault";

export interface MapAssetNode {
  id: number;
  asset_id: string;
  name: string;
  asset_type: Asset["asset_type"];
  manufacturer: string;
  status: Asset["status"];
  health_score: number;
  substation_id: number;
  voltage_rating_kv?: number;
  capacity_kva?: number;
  latitude: number;
  longitude: number;
  alertCount?: number;
  maxAlertSeverity?: "CRITICAL" | "WARNING" | "INFO";
  latestAlertTitle?: string;
  isSyntheticStressNode?: boolean;
  rawAsset?: Asset;
}

/**
 * Determine canonical Sprint 6 color tier for an electrical asset pin:
 *   - `fault`   (Red):   status === "Fault" or active CRITICAL alert
 *   - `warning` (Amber): status === "Maintenance", health < 70, or active WARNING alert
 *   - `active`  (Green): healthy operational equipment
 */
export function resolveMapPinTier(node: MapAssetNode): MapPinTier {
  if (
    node.status === "Fault" ||
    node.maxAlertSeverity === "CRITICAL" ||
    node.health_score < 50
  ) {
    return "fault";
  }
  if (
    node.status === "Maintenance" ||
    (node.alertCount && node.alertCount > 0) ||
    node.health_score < 75
  ) {
    return "warning";
  }
  return "active";
}
