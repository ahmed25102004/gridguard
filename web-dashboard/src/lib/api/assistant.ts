import { apiFetch, getAccessToken } from "./client";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface CitationBadgeData {
  document_name: string;
  manual_id: string;
  manufacturer: string;
  asset_type: string;
  page_num: number;
  similarity_score: number;
  excerpt: string;
  images: string[];
}

export interface AssistantQueryRequest {
  query: string;
  previous_query?: string;
  language?: "en" | "ar" | "auto";
  asset_id?: number;
  manual_id?: string;
  manufacturer?: string;
  asset_type?: string;
  top_k?: number;
}

export interface AssistantQueryResponse {
  log_id: number;
  query: string;
  answer: string;
  citations: CitationBadgeData[];
  is_grounded: boolean;
  max_similarity: number;
  asset_id?: number | null;
  latency_ms: number;
  timestamp: string;
}

export interface QALogItem {
  id: number;
  user_id: number;
  asset_id?: number | null;
  query: string;
  ai_response: string;
  citations: CitationBadgeData[];
  is_grounded: boolean;
  max_similarity: number;
  latency_ms?: number | null;
  timestamp: string;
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
