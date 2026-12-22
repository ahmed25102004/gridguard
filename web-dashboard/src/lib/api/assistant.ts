import { apiFetch, getAccessToken } from "./client";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export type VerificationStatus =
  | "Verified Manual Answer"
  | "Partially Supported"
  | "General Knowledge Answer"
  | "Insufficient Evidence"
  | "Retrieval Failed";

export interface CitationBadgeData {
  document_name: string;
  manual_id: string;
  manufacturer: string;
  asset_type: string;
  page_num: number;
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

export interface AssistantQueryResponse {
  log_id: number;
  session_id?: number | null;
  session_title?: string | null;
  query: string;
  answer: string;
  citations: CitationBadgeData[];
  is_grounded: boolean;
  verification_status?: VerificationStatus;
  status_reason?: string | null;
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
