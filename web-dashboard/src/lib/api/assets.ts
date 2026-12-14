import { apiFetch } from "./client";

export type AssetType = "Transformer" | "Switch" | "Cable" | "Meter" | "Pole";
export type AssetStatus = "Active" | "Maintenance" | "Fault" | "Decommissioned";

export interface LocationData {
  id?: number;
  name?: string;
  address?: string;
  latitude: number;
  longitude: number;
  elevation_m?: number;
}

export interface SubstationBrief {
  id: number;
  name: string;
  code: string;
  voltage_level_kv: number;
}

export interface FeederBrief {
  id: number;
  name: string;
  code: string;
  voltage_level_kv: number;
}

export interface Asset {
  id: number;
  asset_id: string;
  name: string;
  asset_type: AssetType;
  manufacturer: string;
  model_number?: string;
  serial_number?: string;
  capacity_kva?: number;
  voltage_rating_kv?: number;
  status: AssetStatus;
  health_score: number;
  substation_id: number;
  feeder_id?: number;
  location_id?: number;
  installation_date?: string;
  last_inspection_date?: string;
  created_at: string;
  updated_at: string;
  location?: LocationData;
  substation?: SubstationBrief;
  feeder?: FeederBrief;
}

export interface AssetListResponse {
  total: number;
  page: number;
  limit: number;
  items: Asset[];
}

export interface AssetFilterParams {
  page?: number;
  limit?: number;
  search?: string;
  status?: string;
  asset_type?: string;
  substation_id?: number;
}

/** Fetch a paginated, filtered slice of the substation asset inventory. */
export async function fetchAssets(
  params: AssetFilterParams = {}
): Promise<AssetListResponse> {
  const query = new URLSearchParams();
  if (params.page) query.set("page", params.page.toString());
  if (params.limit) query.set("limit", params.limit.toString());
  if (params.search) query.set("search", params.search);
  if (params.status && params.status !== "ALL") query.set("status", params.status);
  if (params.asset_type && params.asset_type !== "ALL") {
    query.set("asset_type", params.asset_type);
  }
  if (params.substation_id) {
    query.set("substation_id", params.substation_id.toString());
  }

  return apiFetch<AssetListResponse>(`/assets?${query.toString()}`);
}

export interface AssetCreatePayload {
  asset_id: string;
  name: string;
  asset_type: AssetType;
  manufacturer: string;
  model_number?: string;
  serial_number?: string;
  capacity_kva?: number;
  voltage_rating_kv?: number;
  status?: AssetStatus;
  health_score?: number;
  substation_id: number;
  location?: {
    name?: string;
    address?: string;
    latitude: number;
    longitude: number;
  };
}

export interface AssetUpdatePayload {
  name?: string;
  asset_type?: AssetType;
  manufacturer?: string;
  model_number?: string;
  serial_number?: string;
  capacity_kva?: number;
  voltage_rating_kv?: number;
  status?: AssetStatus;
  health_score?: number;
  substation_id?: number;
  location?: {
    name?: string;
    address?: string;
    latitude: number;
    longitude: number;
  };
}

/** Create a new electrical asset via POST /assets. */
export async function createAsset(payload: AssetCreatePayload): Promise<Asset> {
  return apiFetch<Asset>("/assets", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Update an existing electrical asset via PUT /assets/{id}. */
export async function updateAsset(
  id: number,
  payload: AssetUpdatePayload
): Promise<Asset> {
  return apiFetch<Asset>(`/assets/${id}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

/** Decommission and remove an asset. Throws ApiError if the backend rejects it. */
export async function deleteAsset(id: number): Promise<void> {
  await apiFetch(`/assets/${id}`, { method: "DELETE" });
}

export interface AssetSummaryResponse {
  total: number;
  active: number;
  maintenance: number;
  fault: number;
  decommissioned: number;
}

/** Fetch exact DB-aggregated asset counts per operational status within user scope. */
export async function fetchAssetSummary(
  substationId?: number
): Promise<AssetSummaryResponse> {
  const qs = substationId ? `?substation_id=${substationId}` : "";
  return apiFetch<AssetSummaryResponse>(`/assets/summary${qs}`);
}

export interface SpatialRadiusAssetItem {
  asset: Asset;
  distance_km: number;
}

/** Query real grid assets within a geographic radius via GET /assets/spatial/radius. */
export async function fetchAssetsInRadius(params: {
  lat: number;
  lon: number;
  radius_km: number;
  asset_type?: string;
  substation_id?: number;
}): Promise<SpatialRadiusAssetItem[]> {
  const query = new URLSearchParams({
    lat: String(params.lat),
    lon: String(params.lon),
    radius_km: String(params.radius_km),
  });
  if (params.asset_type && params.asset_type !== "ALL") {
    query.set("asset_type", params.asset_type);
  }
  if (params.substation_id) {
    query.set("substation_id", String(params.substation_id));
  }
  return apiFetch<SpatialRadiusAssetItem[]>(
    `/assets/spatial/radius?${query.toString()}`
  );
}
