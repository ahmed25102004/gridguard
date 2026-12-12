import { apiFetch } from "./client";

export interface FeederSummary {
  id: number;
  name: string;
  code: string;
  voltage_level_kv: number;
  nominal_capacity_mva?: number | null;
  status: string;
}

export interface SubstationItem {
  id: number;
  name: string;
  code: string;
  location: string;
  voltage_level_kv: number;
  status: string;
  created_by_id?: number | null;
  asset_count: number;
  feeder_count: number;
  created_at: string;
  updated_at: string;
}

export interface SubstationDetail extends SubstationItem {
  feeders: FeederSummary[];
}

export async function fetchSubstations(): Promise<SubstationItem[]> {
  return apiFetch<SubstationItem[]>("/substations");
}

export async function fetchSubstationDetail(
  id: number
): Promise<SubstationDetail> {
  return apiFetch<SubstationDetail>(`/substations/${id}`);
}
