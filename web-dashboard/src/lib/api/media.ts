import { apiFetch } from "./client";

export type AllowedMediaMime = "image/jpeg" | "image/png" | "application/pdf";

export const ALLOWED_MEDIA_MIMES: AllowedMediaMime[] = [
  "image/jpeg",
  "image/png",
  "application/pdf",
];

export const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024; // 10MB

export interface PresignedUploadResponse {
  file_id: string;
  work_order_id: number;
  file_path: string;
  content_type: AllowedMediaMime;
  max_file_size: number;
  upload_url: string;
  expires_in: number;
  required_headers: Record<string, string>;
}

export interface MediaAttachmentItem {
  id: number;
  file_id: string;
  work_order_id: number;
  substation_id: number | null;
  uploaded_by_id: number | null;
  original_filename: string;
  content_type: string;
  file_path: string;
  thumbnail_path: string | null;
  file_size: number;
  sha256_checksum: string;
  description: string | null;
  created_at: string;
  download_url: string | null;
  thumbnail_url: string | null;
  url_expires_in: number | null;
}

export interface WorkOrderAttachmentListResponse {
  work_order_id: number;
  total: number;
  attachments: MediaAttachmentItem[];
}

export async function requestPresignedUpload(params: {
  workOrderId: number;
  filename: string;
  contentType: AllowedMediaMime;
  fileSize: number;
}): Promise<PresignedUploadResponse> {
  return apiFetch<PresignedUploadResponse>("/media/presigned-upload", {
    method: "POST",
    body: JSON.stringify({
      work_order_id: params.workOrderId,
      filename: params.filename,
      content_type: params.contentType,
      file_size: params.fileSize,
    }),
  });
}

async function computeFileSha256Hex(file: File): Promise<string | undefined> {
  if (typeof window === "undefined" || !window.crypto?.subtle) {
    return undefined;
  }
  const buffer = await file.arrayBuffer();
  const hashBuffer = await window.crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(hashBuffer))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

/**
 * Full 2-step pre-signed upload workflow:
 * 1. Request 15-min pre-signed PUT URL from FastAPI backend
 * 2. PUT raw bytes directly to MinIO / S3
 * 3. Link object via POST /work-orders/{id}/attachments (server verifies magic bytes, SHA-256 & generates Pillow thumbnail)
 */
export async function uploadWorkOrderAttachment(
  workOrderId: number,
  file: File,
  description?: string
): Promise<MediaAttachmentItem> {
  if (!ALLOWED_MEDIA_MIMES.includes(file.type as AllowedMediaMime)) {
    throw new Error("Unsupported file type. Only JPEG, PNG, and PDF files are permitted.");
  }
  if (file.size <= 0 || file.size > MAX_ATTACHMENT_BYTES) {
    throw new Error("Attachment file size must be between 1 byte and 10MB.");
  }

  const presigned = await requestPresignedUpload({
    workOrderId,
    filename: file.name,
    contentType: file.type as AllowedMediaMime,
    fileSize: file.size,
  });

  const putRes = await fetch(presigned.upload_url, {
    method: "PUT",
    headers: {
      ...presigned.required_headers,
      "Content-Type": presigned.content_type,
    },
    body: file,
  });
  if (!putRes.ok) {
    throw new Error(`Direct MinIO upload failed (HTTP ${putRes.status}).`);
  }

  const sha256 = await computeFileSha256Hex(file);
  return apiFetch<MediaAttachmentItem>(`/work-orders/${workOrderId}/attachments`, {
    method: "POST",
    body: JSON.stringify({
      file_id: presigned.file_id,
      file_path: presigned.file_path,
      original_filename: file.name,
      content_type: presigned.content_type,
      expected_sha256: sha256,
      description: description?.trim() || undefined,
    }),
  });
}

export async function listWorkOrderAttachments(
  workOrderId: number
): Promise<WorkOrderAttachmentListResponse> {
  return apiFetch<WorkOrderAttachmentListResponse>(
    `/work-orders/${workOrderId}/attachments`
  );
}

export async function deleteWorkOrderAttachment(
  workOrderId: number,
  fileId: string
): Promise<void> {
  await apiFetch<void>(`/work-orders/${workOrderId}/attachments/${encodeURIComponent(fileId)}`, {
    method: "DELETE",
  });
}
