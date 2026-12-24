import { apiFetch, getAccessToken } from "./client";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export type ImportEntityType = "assets" | "telemetry" | "fault_logs";

export interface ImportHeaderPreview {
  filename: string;
  entity_type: ImportEntityType;
  headers: string[];
  total_rows: number;
  suggested_mapping: Record<string, string>;
  target_fields: string[];
  sample_rows: Record<string, unknown>[];
}

export interface ImportValidationError {
  row: number;
  error: string;
}

export interface ImportExecutionResult {
  batch_id: string;
  entity_type: ImportEntityType;
  filename: string;
  file_sha256: string;
  status: string;
  dry_run: boolean;
  total_rows: number;
  valid_rows: number;
  rejected_rows: number;
  inserted_count: number;
  skipped_duplicates: number;
  column_mapping: Record<string, string>;
  errors: ImportValidationError[];
  preview_rows: Record<string, unknown>[];
}

export interface ImportBatchSummary {
  batch_id: string;
  entity_type: ImportEntityType;
  filename: string;
  file_sha256: string;
  substation_id: number | null;
  status: string;
  total_rows: number;
  valid_rows: number;
  rejected_rows: number;
  inserted_count: number;
  skipped_duplicates: number;
  created_at: string | null;
  rolled_back_at: string | null;
}

export interface AssetQualityEntry {
  asset_code: string;
  asset_name: string;
  asset_type: string;
  substation_id: number | null;
  reading_count: number;
  completeness_pct: number;
  out_of_range_count: number;
  duplicate_count: number;
  time_gap_count: number;
  latest_reading_at: string | null;
  quality_status: "HEALTHY" | "WARNING" | "CRITICAL" | "NO_DATA";
}

export interface StationDataQualityReport {
  substation_id: number | null;
  total_assets: number;
  assets_with_telemetry: number;
  total_readings: number;
  avg_completeness_pct: number;
  overall_quality_score: number;
  total_out_of_range: number;
  total_duplicates: number;
  total_time_gaps: number;
  gap_threshold_minutes: number;
  assets: AssetQualityEntry[];
}

export async function previewImportHeaders(
  entityType: ImportEntityType,
  file: File
): Promise<ImportHeaderPreview> {
  const formData = new FormData();
  formData.append("entity_type", entityType);
  formData.append("file", file);

  const token = getAccessToken();
  const res = await fetch(`${API_BASE_URL}/api/v1/imports/preview-headers`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Header preview failed (${res.status})`);
  }
  return res.json();
}

export async function executeStationImport(params: {
  entityType: ImportEntityType;
  file: File;
  columnMapping: Record<string, string>;
  dryRun: boolean;
  substationId?: number;
  timezoneOffsetHours?: number;
}): Promise<ImportExecutionResult> {
  const formData = new FormData();
  formData.append("entity_type", params.entityType);
  formData.append("file", params.file);
  formData.append("dry_run", String(params.dryRun));
  formData.append("column_mapping_json", JSON.stringify(params.columnMapping));
  if (params.substationId != null) {
    formData.append("substation_id", String(params.substationId));
  }
  if (params.timezoneOffsetHours != null) {
    formData.append("timezone_offset_hours", String(params.timezoneOffsetHours));
  }

  const token = getAccessToken();
  const res = await fetch(`${API_BASE_URL}/api/v1/imports/execute`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Import execution failed (${res.status})`);
  }
  return res.json();
}

export async function fetchImportBatches(): Promise<ImportBatchSummary[]> {
  return apiFetch<ImportBatchSummary[]>("/api/v1/imports/batches");
}

export async function rollbackImportBatch(batchId: string): Promise<{
  batch_id: string;
  deleted_count: number;
  status: string;
}> {
  return apiFetch(`/api/v1/imports/batches/${encodeURIComponent(batchId)}/rollback`, {
    method: "POST",
  });
}

export async function fetchStationDataQuality(
  substationId?: number,
  gapThresholdMinutes = 120
): Promise<StationDataQualityReport> {
  const qs = new URLSearchParams();
  if (substationId != null) qs.set("substation_id", String(substationId));
  qs.set("gap_threshold_minutes", String(gapThresholdMinutes));
  return apiFetch<StationDataQualityReport>(
    `/api/v1/imports/data-quality?${qs.toString()}`
  );
}
