"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  FileUp,
  RefreshCw,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import {
  deleteManual,
  getManualIngestionJob,
  listManuals,
  ManualCatalogEntry,
  ManualIngestionJobStatus,
  ManualIngestResult,
  uploadManualPdfAsync,
} from "../../lib/api/assistant";
import { ApiError } from "../../lib/api/client";
import { CitationBadge } from "./CitationBadge";

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function OemKnowledgeBasePanel({
  userRole,
}: {
  userRole?: string | null;
}) {
  const [manuals, setManuals] = useState<ManualCatalogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Upload & Index Modal State
  const [uploadOpen, setUploadOpen] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [manualId, setManualId] = useState("");
  const [manufacturer, setManufacturer] = useState("");
  const [assetType, setAssetType] = useState("Transformer");
  const [version, setVersion] = useState("");
  const [uploading, setUploading] = useState(false);
  const [activeJob, setActiveJob] = useState<ManualIngestionJobStatus | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadSuccess, setUploadSuccess] = useState<ManualIngestResult | null>(
    null
  );
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const canUpload =
    !userRole || ["Admin", "SuperAdmin", "Engineer"].includes(userRole);

  const loadCatalog = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const items = await listManuals();
      setManuals(items);
    } catch (err: unknown) {
      setError(
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : "Failed to load archived OEM manuals."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadCatalog();
  }, [loadCatalog]);

  const handleFileChange = (file: File | null) => {
    setSelectedFile(file);
    setUploadError(null);
    if (file && !manualId.trim()) {
      const base = file.name
        .replace(/\.pdf$/i, "")
        .replace(/[^a-zA-Z0-9_-]+/g, "_")
        .toUpperCase()
        .slice(0, 36);
      setManualId(base);
    }
  };

  const handleUploadSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) {
      setUploadError("Please select a PDF manual file.");
      return;
    }
    if (!selectedFile.name.toLowerCase().endsWith(".pdf")) {
      setUploadError("Only PDF documents (.pdf) are supported.");
      return;
    }
    if (manualId.trim().length < 2) {
      setUploadError("Manual ID must be at least 2 characters.");
      return;
    }

    setUploading(true);
    setUploadError(null);
    setActiveJob(null);
    try {
      const queued = await uploadManualPdfAsync({
        file: selectedFile,
        manualId,
        manufacturer: manufacturer.trim() || "Unknown",
        assetType,
        version: version.trim() || undefined,
      });

      // Poll live job state until indexed or failed (no silent failures, no 60s timeout)
      let finalJob: ManualIngestionJobStatus | null = null;
      for (let attempt = 0; attempt < 300; attempt++) {
        const statusSnap = await getManualIngestionJob(queued.job_id);
        setActiveJob(statusSnap);
        if (statusSnap.state === "indexed" || statusSnap.state === "failed") {
          finalJob = statusSnap;
          break;
        }
        await new Promise((r) => setTimeout(r, 1200));
      }

      if (!finalJob) {
        throw new Error("Ingestion is still running in the background. Check RAG Health for final status.");
      }
      if (finalJob.state === "failed") {
        throw new Error(finalJob.error_message || "PDF manual ingestion failed.");
      }
      if (
        finalJob.total_chunks <= 0 ||
        finalJob.embedded_chunks !== finalJob.total_chunks
      ) {
        throw new Error(
          `Incomplete indexing: ${finalJob.embedded_chunks}/${finalJob.total_chunks} chunks embedded.`
        );
      }

      setUploadSuccess({
        status: "indexed",
        manual_id: finalJob.manual_id,
        document_name: finalJob.document_name,
        asset_type: finalJob.asset_category,
        manufacturer: finalJob.manufacturer,
        total_pages: finalJob.total_pages,
        chunks_ingested: finalJob.embedded_chunks,
        images_extracted: finalJob.images_extracted,
        tables_extracted: finalJob.tables_extracted,
        message: `Indexed ${finalJob.total_pages} pages, ${finalJob.embedded_chunks.toLocaleString()} chunks (${finalJob.tables_extracted} tables, ${finalJob.images_extracted} diagrams).`,
      });
      setUploadOpen(false);
      setSelectedFile(null);
      setManualId("");
      setManufacturer("");
      setVersion("");
      setActiveJob(null);
      await loadCatalog();
    } catch (err: unknown) {
      setUploadError(
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : "Failed to ingest PDF manual."
      );
    } finally {
      setUploading(false);
    }
  };

  const handleDeleteManual = async (targetManualId: string) => {
    setDeletingId(targetManualId);
    setError(null);
    try {
      await deleteManual(targetManualId);
      setConfirmDeleteId(null);
      await loadCatalog();
    } catch (err: unknown) {
      setError(
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : `Failed to delete manual '${targetManualId}'.`
      );
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <div
      data-testid="oem-kbase-panel"
      className="p-6 rounded-3xl border border-[#DCE3EC] bg-white shadow-sm space-y-6"
    >
      <div className="flex flex-wrap items-center justify-between border-b border-[#E5EBF3] pb-4 gap-3">
        <div>
          <h3 className="text-lg font-extrabold text-[#14243A] flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-[#E8F1FB] text-[#1769C2] flex items-center justify-center">
              <BookOpen className="w-5 h-5" />
            </div>
            <span>Archived Substation Equipment Manuals</span>
          </h3>
          <p className="text-xs text-[#526174] mt-1.5">
            PyMuPDF page-provenance PDF catalog indexed into the AI Maintenance Assistant vector store.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void loadCatalog()}
            disabled={loading}
            aria-label="Refresh OEM manual catalog"
            className="p-2.5 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-[#526174] hover:text-[#14243A] transition cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          </button>
          {canUpload && (
            <button
              type="button"
              data-testid="open-upload-manual-btn"
              onClick={() => {
                setUploadError(null);
                setUploadOpen(true);
              }}
              className="inline-flex items-center gap-2 px-4 py-2.5 bg-[#1769C2] hover:bg-[#123D78] text-white font-bold text-xs rounded-2xl shadow-sm transition cursor-pointer whitespace-nowrap"
            >
              <Upload className="w-4 h-4" />
              <span>Upload PDF Manual</span>
            </button>
          )}
        </div>
      </div>

      {uploadSuccess && (
        <div
          data-testid="manual-ingest-success"
          className="p-4 rounded-2xl border border-[#86EFAC] bg-[#DCFCE7] text-[#15803D] text-xs flex items-start justify-between gap-3"
        >
          <div className="flex items-start gap-2">
            <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
            <div>
              <strong className="block">
                Indexed {uploadSuccess.manual_id} ({uploadSuccess.document_name})
              </strong>
              <span>{uploadSuccess.message}</span>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setUploadSuccess(null)}
            className="text-[#15803D] hover:opacity-75 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="p-4 rounded-2xl border border-[#FCA5A5] bg-[#FEF2F2] text-[#B91C1C] text-xs font-semibold flex items-center gap-2"
        >
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {loading && manuals.length === 0 ? (
        <div className="p-10 text-center text-xs text-[#526174]">
          Loading OEM PDF Knowledge Base...
        </div>
      ) : manuals.length === 0 ? (
        <div className="p-10 rounded-2xl border border-[#DCE3EC] bg-[#F8FAFC] text-center text-xs text-[#526174]">
          No archived PDF manuals found. Upload an OEM PDF manual to index technical pages for the AI Assistant.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {manuals.map((m) => (
            <div
              key={m.filename}
              className="p-5 rounded-2xl border border-[#DCE3EC] bg-[#F8FAFC] flex flex-col justify-between gap-3"
            >
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="px-2.5 py-0.5 rounded-full bg-[#E8F1FB] text-[#123D78] text-[10px] font-extrabold uppercase">
                    {m.manufacturer}
                  </span>
                  <span className="text-[10px] font-mono text-[#526174]">
                    {formatBytes(m.size_bytes)}
                  </span>
                </div>
                <h4 className="text-xs font-extrabold text-[#14243A] leading-snug">
                  {m.model_name || m.filename}
                </h4>
                <p className="text-[11px] text-[#526174]">
                  {m.asset_type}
                  {m.voltage_class ? ` · ${m.voltage_class}` : ""}
                </p>
                <div className="text-[10px] font-mono font-semibold text-[#526174]">
                  ID: {m.manual_id}
                </div>
              </div>

              <div className="pt-2 border-t border-[#E5EBF3] flex items-center justify-between gap-2">
                <CitationBadge
                  theme="light"
                  citation={{
                    document_name: m.filename,
                    manual_id: m.manual_id,
                    manufacturer: m.manufacturer,
                    asset_type: m.asset_type,
                    page_num: 1,
                    similarity_score: 0,
                    excerpt: "",
                    images: [],
                  }}
                />
                {canUpload && (
                  confirmDeleteId === m.manual_id ? (
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        disabled={deletingId === m.manual_id}
                        onClick={() => void handleDeleteManual(m.manual_id)}
                        data-testid={`confirm-delete-manual-${m.manual_id}`}
                        className="px-2 py-1 rounded-lg bg-[#DC2626] hover:bg-[#B91C1C] text-white text-[10px] font-bold cursor-pointer disabled:opacity-50"
                      >
                        {deletingId === m.manual_id ? "Deleting..." : "Confirm"}
                      </button>
                      <button
                        type="button"
                        disabled={deletingId === m.manual_id}
                        onClick={() => setConfirmDeleteId(null)}
                        className="px-2 py-1 rounded-lg border border-[#DCE3EC] bg-white text-[#526174] text-[10px] font-bold cursor-pointer"
                      >
                        Cancel
                      </button>
                    </div>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmDeleteId(m.manual_id)}
                      data-testid={`delete-manual-${m.manual_id}`}
                      title={`Delete manual ${m.manual_id}`}
                      aria-label={`Delete manual ${m.manual_id}`}
                      className="p-1.5 rounded-lg text-[#DC2626] hover:bg-[#FEE2E2] transition cursor-pointer shrink-0"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Upload PDF Manual Modal */}
      {uploadOpen && (
        <div
          onClick={() => !uploading && setUploadOpen(false)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#14243A]/50 backdrop-blur-sm p-4"
        >
          <form
            onSubmit={handleUploadSubmit}
            onClick={(e) => e.stopPropagation()}
            data-testid="upload-manual-modal"
            className="w-full max-w-lg rounded-3xl border border-[#DCE3EC] bg-white text-[#14243A] shadow-2xl overflow-hidden"
          >
            <div className="px-6 py-4 bg-[#123D78] text-white flex items-center justify-between">
              <h4 className="text-sm font-extrabold flex items-center gap-2">
                <FileUp className="w-4 h-4 text-[#93C5FD]" />
                <span>Upload &amp; Index OEM PDF Manual</span>
              </h4>
              <button
                type="button"
                disabled={uploading}
                onClick={() => setUploadOpen(false)}
                className="p-1 rounded-lg hover:bg-white/15 cursor-pointer"
                aria-label="Close upload modal"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 space-y-3.5 text-xs">
              {uploadError && (
                <div
                  role="alert"
                  className="p-3 rounded-xl border border-[#FCA5A5] bg-[#FEE2E2] text-[#B91C1C] font-semibold flex items-center gap-2"
                >
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{uploadError}</span>
                </div>
              )}

              {activeJob && (
                <div
                  data-testid="ingestion-live-status"
                  className="p-3 rounded-xl border border-[#BFDBFE] bg-[#EFF6FF] text-[#123D78] space-y-1.5"
                >
                  <div className="flex items-center justify-between font-bold">
                    <span className="uppercase text-[11px]">
                      Stage: {activeJob.state}
                    </span>
                    <span className="font-mono text-[11px]">
                      Pages {activeJob.pages_processed}/{activeJob.total_pages || "?"} · Chunks {activeJob.embedded_chunks}/{activeJob.total_chunks || "?"}
                    </span>
                  </div>
                  <div className="w-full h-2 bg-white rounded-full overflow-hidden border border-[#BFDBFE]">
                    <div
                      className="h-full bg-[#1769C2] transition-all duration-300"
                      style={{
                        width: `${
                          activeJob.state === "indexed"
                            ? 100
                            : activeJob.total_chunks > 0
                              ? Math.max(15, Math.round((activeJob.embedded_chunks / activeJob.total_chunks) * 100))
                              : activeJob.total_pages > 0
                                ? Math.max(10, Math.round((activeJob.pages_processed / activeJob.total_pages) * 50))
                                : 10
                        }%`,
                      }}
                    />
                  </div>
                  {activeJob.low_text_pages.length > 0 && (
                    <div className="text-[10px] text-amber-800">
                      Low-text pages flagged for OCR fallback: {activeJob.low_text_pages.length}
                    </div>
                  )}
                </div>
              )}

              <div>
                <label
                  htmlFor="oem-pdf-file"
                  className="font-bold text-[#14243A] block mb-1"
                >
                  Equipment PDF File *
                </label>
                <input
                  id="oem-pdf-file"
                  type="file"
                  accept=".pdf,application/pdf"
                  required
                  onChange={(e) =>
                    handleFileChange(e.target.files?.[0] ?? null)
                  }
                  className="w-full px-3 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] text-xs file:mr-3 file:py-1 file:px-3 file:rounded-lg file:border-0 file:bg-[#1769C2] file:text-white file:font-bold file:cursor-pointer"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label
                    htmlFor="oem-manual-id"
                    className="font-bold text-[#14243A] block mb-1"
                  >
                    Manual ID *
                  </label>
                  <input
                    id="oem-manual-id"
                    type="text"
                    required
                    value={manualId}
                    onChange={(e) => setManualId(e.target.value)}
                    placeholder="e.g. ABB_RELION_670"
                    className="w-full px-3.5 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] focus:bg-white focus:outline-none focus:border-[#1769C2]"
                  />
                </div>

                <div>
                  <label
                    htmlFor="oem-manufacturer"
                    className="font-bold text-[#14243A] block mb-1"
                  >
                    Manufacturer *
                  </label>
                  <input
                    id="oem-manufacturer"
                    type="text"
                    required
                    value={manufacturer}
                    onChange={(e) => setManufacturer(e.target.value)}
                    placeholder="ABB / Siemens / Schneider"
                    className="w-full px-3.5 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] focus:bg-white focus:outline-none focus:border-[#1769C2]"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label
                    htmlFor="oem-asset-type"
                    className="font-bold text-[#14243A] block mb-1"
                  >
                    Asset Category *
                  </label>
                  <select
                    id="oem-asset-type"
                    value={assetType}
                    onChange={(e) => setAssetType(e.target.value)}
                    className="w-full px-3 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]"
                  >
                    <option value="Transformer">Transformer</option>
                    <option value="Switch">Switch / Circuit Breaker</option>
                    <option value="Cable">Cable</option>
                    <option value="Meter">Smart Meter</option>
                    <option value="Pole">Pole / Tower</option>
                  </select>
                </div>

                <div>
                  <label
                    htmlFor="oem-version"
                    className="font-bold text-[#14243A] block mb-1"
                  >
                    Revision (Optional)
                  </label>
                  <input
                    id="oem-version"
                    type="text"
                    value={version}
                    onChange={(e) => setVersion(e.target.value)}
                    placeholder="e.g. Rev 2.1"
                    className="w-full px-3.5 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]"
                  />
                </div>
              </div>

              <div className="flex justify-end gap-2 pt-3 border-t border-[#E5EBF3]">
                <button
                  type="button"
                  disabled={uploading}
                  onClick={() => setUploadOpen(false)}
                  className="px-4 py-2 rounded-xl border border-[#DCE3EC] text-[#526174] font-bold cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={uploading}
                  data-testid="submit-upload-manual-btn"
                  className="px-5 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white font-bold cursor-pointer disabled:opacity-50"
                >
                  {uploading ? "Indexing PDF..." : "Upload & Index"}
                </button>
              </div>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
