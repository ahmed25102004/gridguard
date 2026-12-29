import { apiFetch, getAccessToken } from "./client";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface DriftFeatureMetric {
  id: number;
  feature: string;
  feature_type: "continuous" | "categorical" | "prediction" | string;
  asset_type?: string | null;
  test: "ks" | "psi" | string;
  status: "STABLE" | "DRIFT" | "INSUFFICIENT_DATA" | string;
  drift_detected: boolean;
  n_reference: number;
  n_current: number;
  ks_statistic?: number | null;
  p_value?: number | null;
  psi?: number | null;
  reference_mean?: number | null;
  current_mean?: number | null;
  baseline_source: "benchmark_csv" | "synthetic_reference" | string;
  message?: string | null;
}

export interface DriftRunSummary {
  id: number;
  report_id: string;
  scope_type: "fleet" | "substation" | string;
  substation_id?: number | null;
  scope_label?: string | null;
  trigger_source: string;
  triggered_by_id?: number | null;
  window_start?: string | null;
  window_end?: string | null;
  n_readings: number;
  status: "STABLE" | "DRIFT" | "INSUFFICIENT_DATA" | string;
  drifted_features_count: number;
  max_ks_statistic?: number | null;
  max_psi?: number | null;
  prediction_drift_status?: string | null;
  prediction_ks_statistic?: number | null;
  prediction_p_value?: number | null;
  concept_drift_status: "STABLE" | "DRIFT" | "INSUFFICIENT_LABELS" | string;
  concept_n_labels: number;
  concept_live_brier?: number | null;
  concept_reference_brier?: number | null;
  concept_brier_delta?: number | null;
  evaluation_ms: number;
  created_at: string;
}

export interface DriftRunDetail extends DriftRunSummary {
  feature_metrics: DriftFeatureMetric[];
  thresholds?: {
    ks_pvalue_threshold?: number;
    psi_threshold?: number;
    min_samples?: number;
    min_labels?: number;
    concept_brier_delta?: number;
  } | null;
  notes: string[];
  warnings: Array<{
    feature: string;
    asset_type?: string | null;
    test: string;
    severity: string;
    ks_statistic?: number | null;
    p_value?: number | null;
    psi?: number | null;
    message: string;
  }>;
}

export interface DriftTrendPoint {
  id: number;
  report_id: string;
  created_at: string;
  status: string;
  n_readings: number;
  drifted_features_count: number;
  max_ks_statistic?: number | null;
  max_psi?: number | null;
  concept_drift_status: string;
  concept_brier_delta?: number | null;
}

export interface DriftConfig {
  enabled: boolean;
  window_size: number;
  window_minutes: number;
  min_samples: number;
  ks_pvalue_threshold: number;
  psi_threshold: number;
  min_labels: number;
  concept_brier_delta: number;
  buffered_readings: number;
}

function buildScopeQuery(params?: {
  scope_type?: "fleet" | "substation";
  substation_id?: number;
  limit?: number;
  run_id?: number;
}): string {
  const qs = new URLSearchParams();
  if (params?.scope_type) qs.set("scope_type", params.scope_type);
  if (params?.substation_id !== undefined) {
    qs.set("substation_id", String(params.substation_id));
  }
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.run_id !== undefined) qs.set("run_id", String(params.run_id));
  const s = qs.toString();
  return s ? `?${s}` : "";
}

export async function fetchDriftConfig(): Promise<DriftConfig> {
  return apiFetch<DriftConfig>("/api/v1/drift/config");
}

export async function fetchLatestDriftRun(params?: {
  scope_type?: "fleet" | "substation";
  substation_id?: number;
}): Promise<DriftRunDetail | null> {
  return apiFetch<DriftRunDetail | null>(
    `/api/v1/drift/runs/latest${buildScopeQuery(params)}`
  );
}

export async function fetchDriftRuns(params?: {
  scope_type?: "fleet" | "substation";
  substation_id?: number;
  limit?: number;
}): Promise<DriftRunSummary[]> {
  return apiFetch<DriftRunSummary[]>(
    `/api/v1/drift/runs${buildScopeQuery(params)}`
  );
}

export async function fetchDriftTrend(params?: {
  scope_type?: "fleet" | "substation";
  substation_id?: number;
  limit?: number;
}): Promise<DriftTrendPoint[]> {
  return apiFetch<DriftTrendPoint[]>(
    `/api/v1/drift/trend${buildScopeQuery(params)}`
  );
}

export async function triggerDriftRunNow(payload: {
  scope_type: "fleet" | "substation";
  substation_id?: number;
  window_size?: number;
}): Promise<DriftRunDetail> {
  return apiFetch<DriftRunDetail>("/api/v1/drift/run-now", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function downloadDriftReport(
  fmt: "png" | "pdf",
  params?: {
    scope_type?: "fleet" | "substation";
    substation_id?: number;
    run_id?: number;
  }
): Promise<void> {
  const token = getAccessToken();
  const url = `${API_BASE_URL}/api/v1/drift/report.${fmt}${buildScopeQuery(params)}`;
  const res = await fetch(url, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) {
    let detail = `Failed to download ${fmt.toUpperCase()} report (HTTP ${res.status})`;
    try {
      const errJson = await res.json();
      if (typeof errJson?.detail === "string") detail = errJson.detail;
    } catch {
      // ignore non-json error
    }
    throw new Error(detail);
  }
  const blob = await res.blob();
  const blobUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = blobUrl;
  link.download = `gridguard_drift_report_${Date.now()}.${fmt}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(blobUrl);
}
