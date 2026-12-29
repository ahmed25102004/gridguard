import { apiFetch, getAccessToken } from "./client";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export type VerificationStatus =
  | "Verified Manual Answer"
  | "Partially Supported"
  | "General Knowledge Answer"
  | "Insufficient Evidence"
  | "Retrieval Failed";

export type OutcomeCategory =
  | "ANSWERED"
  | "NO_MANUAL_AVAILABLE"
  | "NOT_IN_MANUAL"
  | "INGESTION_PENDING"
  | "INGESTION_FAILED";

export interface CitationBadgeData {
  document_name: string;
  manual_id: string;
  manufacturer: string;
  asset_type: string;
  page_num: number;
  printed_page?: number | null;
  section_title?: string | null;
  similarity_score: number;
  relevance_score?: number | null;
  verified?: boolean;
  excerpt: string;
  images: string[];
}

export interface AssistantQueryRequest {
  query: string;
  previous_query?: string;
  language?: "en" | "ar" | "auto";
  asset_id?: number;
  session_id?: number;
  manual_id?: string;
  manufacturer?: string;
  asset_type?: string;
  top_k?: number;
}

export interface RagDebugChunk {
  chunk_id: string;
  manual_id?: string | null;
  manufacturer?: string | null;
  asset_type?: string | null;
  page_num?: number | null;
  printed_page?: number | null;
  section_title?: string | null;
  rrf_score?: number | null;
  dense_score?: number | null;
  bm25_score?: number | null;
  excerpt_preview?: string | null;
}

export interface RagDebugTrace {
  original_query: string;
  rewritten_query?: string;
  intent?: string;
  requested_filter?: Record<string, string>;
  filter_scope_used?: string;
  filter_cascade?: Array<{
    scope: string;
    filter: Record<string, string>;
    candidates_after_filter: number;
    relevant_count: number;
    max_relevance: number;
  }>;
  candidates_before_filter?: number;
  candidates_after_filter?: number;
  relevant_chunks_used?: number;
  top_k_chunks?: RagDebugChunk[];
  outcome_category?: string;
  stage_latencies_ms?: Record<string, number>;
}

export interface AssistantQueryResponse {
  log_id: number;
  session_id?: number | null;
  session_title?: string | null;
  query: string;
  answer: string;
  citations: CitationBadgeData[];
  is_grounded: boolean;
  outcome_category?: OutcomeCategory;
  verification_status?: VerificationStatus;
  status_reason?: string | null;
  scope_used?: string | null;
  scope_explanation?: string | null;
  closest_sections?: Array<{
    manual_id: string;
    page_num: number;
    section_title: string;
    score: number;
  }>;
  telemetry_warnings?: string[];
  debug_trace?: RagDebugTrace | null;
  max_similarity: number;
  asset_id?: number | null;
  latency_ms: number;
  timestamp: string;
}

export interface QALogItem {
  id: number;
  user_id: number;
  session_id?: number | null;
  asset_id?: number | null;
  query: string;
  ai_response: string;
  citations: CitationBadgeData[];
  is_grounded: boolean;
  verification_status?: VerificationStatus;
  status_reason?: string | null;
  max_similarity: number;
  latency_ms?: number | null;
  timestamp: string;
}

export interface ChatSessionSummary {
  id: number;
  user_id: number;
  asset_id?: number | null;
  title: string;
  message_count: number;
  last_query?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ChatSessionDetail extends ChatSessionSummary {
  messages: QALogItem[];
}

/**
 * Forward a technician or engineer question to the Backend AI Assistant proxy.
 */
export async function queryAssistant(
  payload: AssistantQueryRequest
): Promise<AssistantQueryResponse> {
  return apiFetch<AssistantQueryResponse>("/api/v1/ai/assistant/query", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/**
 * Fetch audited Q&A history logs optionally filtered by asset_id.
 */
export async function getAssistantHistory(
  assetId?: number,
  limit: number = 30
): Promise<QALogItem[]> {
  const params = new URLSearchParams();
  if (assetId !== undefined) params.set("asset_id", String(assetId));
  params.set("limit", String(limit));
  return apiFetch<QALogItem[]>(
    `/api/v1/ai/assistant/history?${params.toString()}`
  );
}

/**
 * List persistent chat threads owned by the currently authenticated user.
 */
export async function listChatSessions(
  assetId?: number,
  limit: number = 50
): Promise<ChatSessionSummary[]> {
  const params = new URLSearchParams();
  if (assetId !== undefined) params.set("asset_id", String(assetId));
  params.set("limit", String(limit));
  return apiFetch<ChatSessionSummary[]>(
    `/api/v1/ai/assistant/sessions?${params.toString()}`
  );
}

/**
 * Create a new persistent chat thread for the currently authenticated user.
 */
export async function createChatSession(payload?: {
  title?: string;
  asset_id?: number;
}): Promise<ChatSessionSummary> {
  return apiFetch<ChatSessionSummary>("/api/v1/ai/assistant/sessions", {
    method: "POST",
    body: JSON.stringify(payload ?? {}),
  });
}

/**
 * Fetch one owned chat thread and all of its ordered Q&A turns + citations.
 */
export async function getChatSessionDetail(
  sessionId: number
): Promise<ChatSessionDetail> {
  return apiFetch<ChatSessionDetail>(
    `/api/v1/ai/assistant/sessions/${sessionId}`
  );
}

/**
 * Rename one of the authenticated user's saved chat threads.
 */
export async function renameChatSession(
  sessionId: number,
  title: string
): Promise<ChatSessionSummary> {
  return apiFetch<ChatSessionSummary>(
    `/api/v1/ai/assistant/sessions/${sessionId}`,
    {
      method: "PATCH",
      body: JSON.stringify({ title }),
    }
  );
}

/**
 * Delete one of the authenticated user's saved chat threads permanently.
 */
export async function deleteChatSession(sessionId: number): Promise<void> {
  return apiFetch<void>(`/api/v1/ai/assistant/sessions/${sessionId}`, {
    method: "DELETE",
  });
}

/**
 * Fetch an authorized equipment manual PDF as a browser Blob Object URL
 * for the embedded react-pdf Citation modal.
 */
export async function fetchManualPdfBlobUrl(
  documentName: string
): Promise<string> {
  const token = getAccessToken();
  const headers = new Headers();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const encoded = encodeURIComponent(documentName);
  const res = await fetch(
    `${API_BASE_URL}/api/v1/ai/assistant/manuals/${encoded}`,
    { headers }
  );
  if (!res.ok) {
    throw new Error(`Failed to load manual PDF (${res.status})`);
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

export interface ManualCatalogEntry {
  filename: string;
  manual_id: string;
  manufacturer: string;
  asset_type: string;
  model_name?: string | null;
  voltage_class?: string | null;
  size_bytes: number;
  status: string;
}

export interface ManualIngestResult {
  status: string;
  manual_id: string;
  document_name: string;
  asset_type: string;
  manufacturer: string;
  total_pages: number;
  chunks_ingested: number;
  images_extracted: number;
  tables_extracted: number;
  message: string;
}

export async function listManuals(): Promise<ManualCatalogEntry[]> {
  return apiFetch<ManualCatalogEntry[]>("/api/v1/ai/assistant/manuals");
}

export async function uploadManualPdf(payload: {
  file: File;
  manualId: string;
  manufacturer: string;
  assetType: string;
  version?: string;
}): Promise<ManualIngestResult> {
  const form = new FormData();
  form.append("file", payload.file);
  form.append("manual_id", payload.manualId.trim());
  form.append("manufacturer", payload.manufacturer.trim());
  form.append("asset_type", payload.assetType.trim());
  if (payload.version?.trim()) {
    form.append("version", payload.version.trim());
  }
  return apiFetch<ManualIngestResult>("/api/v1/ai/assistant/manuals/ingest", {
    method: "POST",
    body: form,
  });
}

export interface AsyncManualIngestResponse {
  job_id: string;
  manual_id: string;
  document_name: string;
  status: string;
  message: string;
}

export interface ManualIngestionJobStatus {
  job_id: string;
  manual_id: string;
  document_name: string;
  manufacturer: string;
  content_manufacturer?: string | null;
  asset_category: string;
  revision?: string | null;
  state: "queued" | "parsing" | "chunking" | "embedding" | "indexed" | "failed";
  total_pages: number;
  pages_processed: number;
  low_text_pages: number[];
  ocr_pages: number[];
  total_chunks: number;
  embedded_chunks: number;
  images_extracted: number;
  tables_extracted: number;
  last_completed_batch: number;
  error_message?: string | null;
  duration_ms: number;
  created_at: string;
  updated_at: string;
}

export interface RagHealthManualRecord {
  manual_id: string;
  document_name: string;
  manufacturer: string;
  content_manufacturer?: string | null;
  asset_category: string;
  revision?: string | null;
  status: string;
  page_count: number;
  chunk_count: number;
  embedded_chunk_count: number;
  low_text_pages_count: number;
  last_error?: string | null;
  duration_ms: number;
  updated_at: string;
  linked_assets?: Array<{
    id: number;
    asset_id: string;
    name: string;
    asset_type: string;
    manufacturer: string;
  }>;
}

export interface RagHealthReport {
  status: "healthy" | "degraded";
  total_chunks_in_store: number;
  manuals_total: number;
  manuals_indexed: number;
  manuals_failed: number;
  manuals_pending: number;
  total_assets?: number;
  linked_assets_count?: number;
  embedding_config: {
    provider: string;
    query_model: string;
    query_dimension: number | null;
    collection_model?: string | null;
    collection_dimension?: number | null;
    dimension_match: boolean;
  };
  warnings: string[];
  manuals: RagHealthManualRecord[];
  unlinked_assets?: Array<{
    id: number;
    asset_id: string;
    name: string;
    asset_type: string;
    manufacturer: string;
    substation_id?: number | null;
  }>;
}

export async function uploadManualPdfAsync(payload: {
  file: File;
  manualId: string;
  manufacturer: string;
  assetType: string;
  version?: string;
}): Promise<AsyncManualIngestResponse> {
  const form = new FormData();
  form.append("file", payload.file);
  form.append("manual_id", payload.manualId.trim());
  form.append("manufacturer", payload.manufacturer.trim());
  form.append("asset_type", payload.assetType.trim());
  if (payload.version?.trim()) {
    form.append("version", payload.version.trim());
  }
  return apiFetch<AsyncManualIngestResponse>("/api/v1/ai/assistant/manuals/ingest/async", {
    method: "POST",
    body: form,
  });
}

export async function getManualIngestionJob(
  jobId: string
): Promise<ManualIngestionJobStatus> {
  return apiFetch<ManualIngestionJobStatus>(
    `/api/v1/ai/assistant/manuals/jobs/${encodeURIComponent(jobId)}`
  );
}

export async function fetchRagHealth(): Promise<RagHealthReport> {
  return apiFetch<RagHealthReport>("/api/v1/ai/assistant/rag-health");
}

export async function deleteManual(
  manualId: string
): Promise<{ status: string; manual_id: string; unlinked_assets?: number; message: string }> {
  return apiFetch(`/api/v1/ai/assistant/manuals/${encodeURIComponent(manualId)}`, {
    method: "DELETE",
  });
}

export async function linkAssetManual(
  assetId: number,
  manualId: string | null
): Promise<unknown> {
  return apiFetch(`/assets/${assetId}/link-manual`, {
    method: "PUT",
    body: JSON.stringify({ manual_id: manualId }),
  });
}

export interface SemanticCacheStats {
  backend: string;
  similarity_threshold: number;
  ttl_seconds: number;
  total_lookups: number;
  cache_hits: number;
  cache_misses: number;
  cache_writes: number;
  hit_rate: number;
  entries_stored: number;
  avg_lookup_ms: number;
}

export interface CircuitBreakerSnapshot {
  provider: string;
  state: "CLOSED" | "OPEN" | "HALF_OPEN";
  failure_count: number;
  trip_count: number;
  last_error?: string | null;
  recovery_timeout_sec: number;
}

export interface ProviderObservabilityStats {
  model: string;
  requests: number;
  successes: number;
  failures: number;
  circuit_skips: number;
  avg_latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  circuit_breaker: CircuitBreakerSnapshot;
}

export interface FallbackEventItem {
  timestamp: string;
  from_provider: string;
  to_provider: string;
  reason: string;
  status_code?: number | null;
  switchover_ms: number;
}

export interface ProviderInvocationItem {
  timestamp: string;
  provider: string;
  model: string;
  success: boolean;
  latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  status_code?: number | null;
  error?: string | null;
}

export interface RagObservabilityDashboard {
  service: string;
  cache_enabled: boolean;
  telemetry_backend?: string;
  semantic_cache: SemanticCacheStats;
  llm_providers: Record<string, ProviderObservabilityStats>;
  total_fallback_events: number;
  recent_fallbacks: FallbackEventItem[];
  recent_invocations: ProviderInvocationItem[];
}

export async function fetchRagObservability(): Promise<RagObservabilityDashboard> {
  return apiFetch<RagObservabilityDashboard>("/api/v1/ai/assistant/observability");
}

export async function clearRagCache(): Promise<{ status: string; entries_removed: number }> {
  return apiFetch<{ status: string; entries_removed: number }>("/api/v1/ai/assistant/cache", {
    method: "DELETE",
  });
}

export async function downloadAssetInspectionBrief(
  assetId: number,
  assetCode: string,
  fmt: "pdf" | "markdown" = "pdf",
  windowDays = 30
): Promise<void> {
  const token = getAccessToken();
  const baseUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
  const url = `${baseUrl}/api/v1/ai/assistant/summarize-asset/${assetId}?format=${fmt}&window_days=${windowDays}`;
  const res = await fetch(url, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) {
    let detail = `Failed to generate ${fmt.toUpperCase()} inspection brief (HTTP ${res.status})`;
    try {
      const err = await res.json();
      if (typeof err?.detail === "string") detail = err.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  const blob = await res.blob();
  const blobUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  const ext = fmt === "pdf" ? "pdf" : "md";
  const safeCode = assetCode.replace(/[^a-zA-Z0-9_-]+/g, "_");
  link.href = blobUrl;
  link.download = `inspection_brief_${safeCode}.${ext}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(blobUrl);
}
