import { apiFetch } from "./client";

export interface SyncLogEntry {
  id: number;
  device_id: string;
  user_id: number;
  direction: "pull" | "push" | string;
  sync_timestamp: string;
  records_pulled: number;
  records_pushed: number;
  conflicts: number;
  conflict_details: Array<Record<string, unknown>>;
  strategy_used: string;
  payload_compressed: boolean;
  duration_ms: number;
}

export async function fetchSyncLogs(params?: {
  device_id?: string;
  limit?: number;
}): Promise<SyncLogEntry[]> {
  const q = new URLSearchParams();
  if (params?.device_id) q.set("device_id", params.device_id);
  if (params?.limit) q.set("limit", String(params.limit));
  const qs = q.toString();
  return apiFetch<SyncLogEntry[]>(`/api/v1/sync/logs${qs ? `?${qs}` : ""}`);
}
