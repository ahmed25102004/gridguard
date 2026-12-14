import { apiFetch } from "./client";

export interface AuditLogItem {
  id: number;
  user_id?: number | null;
  user_email?: string | null;
  user_name?: string | null;
  action_type: string;
  asset_id?: number | null;
  substation_id?: number | null;
  work_order_id?: number | null;
  ip_address?: string | null;
  timestamp: string;
  before_values?: Record<string, unknown> | null;
  after_values?: Record<string, unknown> | null;
  details?: string | null;
}

export interface AuditLogListResponse {
  total: number;
  items: AuditLogItem[];
}

export async function fetchAuditLogs(filters?: {
  search?: string;
  user_id?: number;
  action_type?: string;
  substation_id?: number;
  date_from?: string;
  date_to?: string;
  limit?: number;
  offset?: number;
}): Promise<AuditLogListResponse> {
  const params = new URLSearchParams();
  if (filters?.search?.trim()) params.set("search", filters.search.trim());
  if (filters?.user_id) params.set("user_id", String(filters.user_id));
  if (filters?.action_type && filters.action_type !== "ALL") {
    params.set("action_type", filters.action_type);
  }
  if (filters?.substation_id) {
    params.set("substation_id", String(filters.substation_id));
  }
  if (filters?.date_from) params.set("date_from", filters.date_from);
  if (filters?.date_to) params.set("date_to", filters.date_to);
  if (filters?.limit) params.set("limit", String(filters.limit));
  if (filters?.offset) params.set("offset", String(filters.offset));
  const qs = params.toString();
  return apiFetch<AuditLogListResponse>(`/audit-logs${qs ? `?${qs}` : ""}`);
}
