"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  ExternalLink,
  FileText,
  Image as ImageIcon,
  Paperclip,
  Trash2,
  Upload,
} from "lucide-react";
import {
  deleteWorkOrderAttachment,
  listWorkOrderAttachments,
  MediaAttachmentItem,
  uploadWorkOrderAttachment,
} from "../../lib/api/media";

interface WorkOrderAttachmentsSectionProps {
  workOrderId: number;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function WorkOrderAttachmentsSection({
  workOrderId,
}: WorkOrderAttachmentsSectionProps) {
  const [items, setItems] = useState<MediaAttachmentItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [caption, setCaption] = useState("");
  const [error, setError] = useState<string | null>(null);

  const loadAttachments = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await listWorkOrderAttachments(workOrderId);
      setItems(res.attachments);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load inspection media.");
    } finally {
      setLoading(false);
    }
  }, [workOrderId]);

  useEffect(() => {
    void loadAttachments();
  }, [loadAttachments]);

  async function handleUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      await uploadWorkOrderAttachment(workOrderId, file, caption);
      setCaption("");
      await loadAttachments();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setUploading(false);
    }
  }

  async function handleDelete(fileId: string) {
    setError(null);
    try {
      await deleteWorkOrderAttachment(workOrderId, fileId);
      setItems((prev) => prev.filter((item) => item.file_id !== fileId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to delete attachment.");
    }
  }

  return (
    <div
      data-testid="wo-attachments-section"
      className="p-3.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-xs font-extrabold text-[#14243A]">
          <Paperclip className="w-3.5 h-3.5 text-[#1769C2]" />
          <span>Inspection Photos &amp; Reports ({items.length})</span>
        </div>

        <div className="flex items-center gap-2">
          <input
            type="text"
            value={caption}
            onChange={(e) => setCaption(e.target.value)}
            placeholder="Optional photo note..."
            className="px-2.5 py-1 rounded-lg border border-[#DCE3EC] bg-white text-[11px] w-40"
          />
          <label
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#123D78] hover:bg-[#0E2F5E] text-white text-[11px] font-bold cursor-pointer transition ${
              uploading ? "opacity-50 pointer-events-none" : ""
            }`}
          >
            <Upload className="w-3 h-3" />
            <span>{uploading ? "Uploading..." : "Attach Photo / PDF"}</span>
            <input
              type="file"
              accept="image/jpeg,image/png,application/pdf"
              className="hidden"
              onChange={(e) => void handleUpload(e)}
            />
          </label>
        </div>
      </div>

      <p className="text-[10px] text-[#526174]">
        JPEG, PNG, or PDF up to 10MB · Direct MinIO pre-signed upload with SHA-256 verification.
      </p>

      {error && (
        <div className="flex items-center gap-1.5 text-[11px] text-red-700 bg-red-50 border border-red-200 rounded-lg px-2.5 py-1.5">
          <AlertCircle className="w-3.5 h-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {loading ? (
        <p className="text-[11px] text-[#526174]">Loading attachments...</p>
      ) : items.length === 0 ? (
        <p className="text-[11px] text-[#526174]">No inspection media attached yet.</p>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {items.map((att) => (
            <div
              key={att.file_id}
              className="flex items-center gap-2.5 p-2 rounded-xl border border-[#DCE3EC] bg-white"
            >
              {att.thumbnail_url ? (
                <img
                  src={att.thumbnail_url}
                  alt={att.original_filename}
                  className="w-12 h-12 rounded-lg object-cover border border-[#DCE3EC] shrink-0"
                />
              ) : (
                <div className="w-12 h-12 rounded-lg bg-[#E8F1FB] text-[#123D78] flex items-center justify-center shrink-0">
                  {att.content_type === "application/pdf" ? (
                    <FileText className="w-5 h-5" />
                  ) : (
                    <ImageIcon className="w-5 h-5" />
                  )}
                </div>
              )}

              <div className="min-w-0 flex-1">
                <div className="text-[11px] font-bold text-[#14243A] truncate">
                  {att.original_filename}
                </div>
                <div className="text-[10px] text-[#526174] font-mono">
                  {formatBytes(att.file_size)} · SHA256:{att.sha256_checksum.slice(0, 8)}
                </div>
                {att.description && (
                  <div className="text-[10px] text-[#526174] truncate">{att.description}</div>
                )}
              </div>

              <div className="flex items-center gap-1 shrink-0">
                {att.download_url && (
                  <a
                    href={att.download_url}
                    target="_blank"
                    rel="noreferrer"
                    title="Open pre-signed file"
                    className="p-1.5 rounded-lg text-[#1769C2] hover:bg-[#E8F1FB]"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                )}
                <button
                  type="button"
                  onClick={() => void handleDelete(att.file_id)}
                  title="Delete attachment"
                  className="p-1.5 rounded-lg text-red-600 hover:bg-red-50 cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
