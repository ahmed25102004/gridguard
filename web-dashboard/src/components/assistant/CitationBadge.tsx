"use client";

import React, { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import dynamic from "next/dynamic";
import {
  BookOpen,
  ChevronLeft,
  ChevronRight,
  FileText,
  RotateCcw,
  ShieldCheck,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import {
  CitationBadgeData,
  fetchManualPdfBlobUrl,
} from "../../lib/api/assistant";

// Load react-pdf components client-side only so Next.js SSR never evaluates DOMMatrix
const PdfDocument = dynamic(
  () =>
    import("react-pdf").then((mod) => {
      if (typeof window !== "undefined") {
        mod.pdfjs.GlobalWorkerOptions.workerSrc = `/pdf.worker.min.mjs?v=${mod.pdfjs.version}`;
      }
      return mod.Document;
    }),
  { ssr: false }
);

const PdfPage = dynamic(
  () => import("react-pdf").then((mod) => mod.Page),
  { ssr: false }
);

interface CitationBadgeProps {
  citation: CitationBadgeData;
  theme?: "dark" | "light";
  onOpenModal?: (citation: CitationBadgeData) => void;
}

export function formatCitationDisplayName(citation: CitationBadgeData): string {
  if (citation.manual_id && citation.manufacturer && citation.manufacturer !== "Unknown") {
    return `${citation.manufacturer} (${citation.manual_id})`;
  }
  return citation.document_name.replace(/\.pdf$/i, "").replace(/_/g, " ");
}

export function CitationBadge({
  citation,
  theme = "dark",
  onOpenModal,
}: CitationBadgeProps) {
  const isLight = theme === "light";
  const [modalOpen, setModalOpen] = useState(false);
  const [currentPage, setCurrentPage] = useState<number>(citation.page_num);
  const [numPages, setNumPages] = useState<number>(citation.page_num);
  const [scale, setScale] = useState<number>(1.05);
  const [pdfBlobUrl, setPdfBlobUrl] = useState<string | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [loadingPdf, setLoadingPdf] = useState<boolean>(false);

  // Always jump straight to the cited page when badge opens or citation changes
  useEffect(() => {
    setCurrentPage(citation.page_num);
  }, [citation.page_num, modalOpen]);

  // Allow closing the full-screen PDF modal with Escape
  useEffect(() => {
    if (!modalOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setModalOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [modalOpen]);

  useEffect(() => {
    if (!modalOpen) return;

    let active = true;
    let createdUrl: string | null = null;

    setLoadingPdf(true);
    setPdfError(null);

    fetchManualPdfBlobUrl(citation.document_name)
      .then((url) => {
        if (!active) {
          URL.revokeObjectURL(url);
          return;
        }
        createdUrl = url;
        setPdfBlobUrl(url);
        setLoadingPdf(false);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setPdfError(
          err instanceof Error ? err.message : "Unable to stream manual PDF."
        );
        setLoadingPdf(false);
      });

    return () => {
      active = false;
      if (createdUrl) {
        URL.revokeObjectURL(createdUrl);
      }
      setPdfBlobUrl(null);
    };
  }, [modalOpen, citation.document_name]);

  const handleOpen = () => {
    setCurrentPage(citation.page_num);
    setModalOpen(true);
    onOpenModal?.(citation);
  };

  const showCalibratedScore =
    citation.verified !== false &&
    citation.similarity_score >= 0.45 &&
    (citation.relevance_score === undefined ||
      citation.relevance_score === null ||
      citation.relevance_score >= 0.45);
  const similarityPct = Math.round(citation.similarity_score * 100);
  const label = formatCitationDisplayName(citation);

  return (
    <>
      <button
        type="button"
        onClick={handleOpen}
        data-testid={`citation-badge-${citation.page_num}`}
        title={`Open ${citation.document_name} at Page ${citation.page_num}`}
        className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-[11px] font-semibold border transition cursor-pointer ${
          isLight
            ? "bg-[#E8F1FB] border-[#93C5FD] text-[#123D78] hover:bg-[#DBEAFE] hover:border-[#1769C2]"
            : "bg-[#1565C0]/25 border-[#64B5F6]/45 text-[#E3F2FD] hover:bg-[#1565C0]/45 hover:border-[#90CAF9]"
        }`}
      >
        <FileText className={`w-3.5 h-3.5 shrink-0 ${isLight ? "text-[#1769C2]" : "text-[#7CB5F9]"}`} />
        <span className="truncate max-w-[165px]">{label}</span>
        <span
          className={`px-2 py-0.5 rounded-lg font-mono text-[10px] font-bold ${
            isLight ? "bg-[#123D78] text-white" : "bg-[#1565C0] text-white"
          }`}
        >
          Page {citation.page_num}
        </span>
        {showCalibratedScore && (
          <span
            title={`Calibrated relevance score: ${similarityPct}%`}
            className={`text-[10px] font-mono ${isLight ? "text-[#1769C2]" : "text-[#90CAF9]"}`}
          >
            {similarityPct}%
          </span>
        )}
      </button>

      {modalOpen &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            role="dialog"
            aria-modal="true"
            aria-label={`Manual Viewer - ${citation.document_name} Page ${currentPage}`}
            data-testid="citation-pdf-modal"
            onClick={(e) => {
              if (e.target === e.currentTarget) {
                setModalOpen(false);
              }
            }}
            className="fixed inset-0 z-[100] flex items-center justify-center bg-[#0D1B2A]/70 backdrop-blur-sm p-3 sm:p-6 lg:p-8"
          >
            <div className="w-full max-w-6xl h-[88vh] rounded-3xl border border-[#D0DCE8] bg-white text-[#0D1B2A] shadow-2xl flex flex-col overflow-hidden">
              {/* Electric Blue PDF Modal Toolbar */}
              <div className="px-5 py-3.5 bg-gradient-to-r from-[#093170] via-[#0D47A1] to-[#1565C0] text-white flex flex-wrap items-center justify-between gap-3 shrink-0">
                <div className="flex items-center gap-3 min-w-0 flex-1">
                  <div className="w-9 h-9 rounded-xl bg-white/15 border border-white/25 flex items-center justify-center text-white shrink-0">
                    <BookOpen className="w-4 h-4" />
                  </div>
                  <div className="min-w-0">
                    <h3
                      title={citation.document_name}
                      className="text-xs sm:text-sm font-extrabold truncate text-white"
                    >
                      {citation.document_name}
                    </h3>
                    <p className="text-[11px] text-[#E3F2FD]/90 truncate">
                      {citation.manufacturer} • {citation.asset_type} • Cited Page{" "}
                      <span className="text-white font-bold underline">
                        {citation.page_num}
                      </span>
                    </p>
                  </div>
                </div>

                {/* Page Jump & Zoom Controls */}
                <div className="flex items-center gap-2 shrink-0">
                  <div className="flex items-center gap-1 px-2.5 py-1 rounded-xl border border-white/25 bg-white text-[#0D1B2A] text-xs whitespace-nowrap">
                    <button
                      type="button"
                      aria-label="Previous page"
                      disabled={currentPage <= 1}
                      onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                      className="p-1 rounded-lg hover:bg-[#E3F2FD] disabled:opacity-40"
                    >
                      <ChevronLeft className="w-3.5 h-3.5" />
                    </button>
                    <span
                      data-testid="pdf-current-page"
                      className="px-2 font-mono text-xs font-bold whitespace-nowrap"
                    >
                      Page {currentPage} / {numPages}
                    </span>
                    <button
                      type="button"
                      aria-label="Next page"
                      disabled={currentPage >= numPages}
                      onClick={() =>
                        setCurrentPage((p) => Math.min(numPages, p + 1))
                      }
                      className="p-1 rounded-lg hover:bg-[#E3F2FD] disabled:opacity-40"
                    >
                      <ChevronRight className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  <button
                    type="button"
                    onClick={() => setCurrentPage(citation.page_num)}
                    title={`Jump back to cited page ${citation.page_num}`}
                    className="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-white/25 bg-white/15 text-white hover:bg-white/25 text-xs font-bold whitespace-nowrap transition cursor-pointer"
                  >
                    <RotateCcw className="w-3 h-3 shrink-0" />
                    <span>Cited p.{citation.page_num}</span>
                  </button>

                  <div className="hidden md:flex items-center gap-1 px-2.5 py-1 rounded-xl border border-white/25 bg-white text-[#0D1B2A] text-xs whitespace-nowrap">
                    <button
                      type="button"
                      aria-label="Zoom out"
                      onClick={() => setScale((s) => Math.max(0.6, +(s - 0.15).toFixed(2)))}
                      className="p-1 rounded-lg hover:bg-[#E3F2FD]"
                    >
                      <ZoomOut className="w-3.5 h-3.5" />
                    </button>
                    <span className="px-1.5 font-mono text-[11px] font-bold whitespace-nowrap">
                      {Math.round(scale * 100)}%
                    </span>
                    <button
                      type="button"
                      aria-label="Zoom in"
                      onClick={() => setScale((s) => Math.min(2.0, +(s + 0.15).toFixed(2)))}
                      className="p-1 rounded-lg hover:bg-[#E3F2FD]"
                    >
                      <ZoomIn className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  <button
                    type="button"
                    aria-label="Close PDF viewer"
                    onClick={() => setModalOpen(false)}
                    className="p-2 rounded-xl border border-white/25 bg-white/15 text-white hover:bg-[#C62828] transition shrink-0 cursor-pointer"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>
              </div>

              {/* Split Body: Embedded PDF Page Canvas + Verified Grounding Excerpt */}
              <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 min-h-0">
                <div className="lg:col-span-8 min-w-0 overflow-auto flex justify-center items-start p-6 bg-[#EEF3FA]">
                  {loadingPdf && (
                    <div className="flex flex-col items-center justify-center my-auto gap-2.5 text-xs text-[#546E7A]">
                      <div className="w-8 h-8 border-2 border-[#1565C0] border-t-transparent rounded-full animate-spin" />
                      <span className="font-semibold text-[#0D1B2A]">
                        Loading {citation.document_name} (Page {citation.page_num})...
                      </span>
                    </div>
                  )}

                  {!loadingPdf && pdfError && (
                    <div className="max-w-md my-auto p-5 rounded-2xl border border-[#FFCC80] bg-[#FFF8E1] text-[#0D1B2A] text-xs space-y-2 shadow-sm">
                      <div className="font-bold text-[#E65100]">
                        PDF Preview Unavailable ({pdfError})
                      </div>
                      <p className="leading-relaxed text-[#546E7A]">
                        Verified reference: <strong className="text-[#0D1B2A]">{citation.document_name}</strong> —{" "}
                        <strong className="text-[#0D1B2A]">Page {citation.page_num}</strong>. Inspect the grounded
                        technical excerpt in the side panel.
                      </p>
                    </div>
                  )}

                  {!loadingPdf && !pdfError && pdfBlobUrl && (
                    <PdfDocument
                      file={pdfBlobUrl}
                      onLoadSuccess={({ numPages: total }) => {
                        setNumPages(total);
                        setCurrentPage(
                          Math.min(Math.max(1, citation.page_num), total)
                        );
                      }}
                      onLoadError={(err) =>
                        setPdfError(err?.message || "Could not parse PDF document.")
                      }
                      loading={
                        <div className="text-xs text-[#546E7A] py-8 font-medium">
                          Rendering PDF document...
                        </div>
                      }
                    >
                      <PdfPage
                        pageNumber={currentPage}
                        scale={scale}
                        renderTextLayer={false}
                        renderAnnotationLayer={false}
                        className="shadow-xl rounded-2xl overflow-hidden bg-white border border-[#D0DCE8]"
                      />
                    </PdfDocument>
                  )}
                </div>

                {/* Provenance Excerpt Side Panel */}
                <div className="lg:col-span-4 min-w-0 border-t lg:border-t-0 lg:border-l border-[#D0DCE8] bg-[#F4F7FC] p-5 overflow-y-auto space-y-4">
                  <div className="flex items-center gap-2 text-xs font-extrabold text-[#2E7D32] bg-[#E8F5E9] border border-[#A5D6A7] rounded-2xl px-3.5 py-2.5">
                    <ShieldCheck className="w-4 h-4 shrink-0" />
                    <span>Verified Equipment Provenance</span>
                  </div>

                  <div className="p-4 rounded-2xl border border-[#D0DCE8] bg-white text-xs space-y-2.5 shadow-sm">
                    <div className="flex items-start justify-between gap-3">
                      <span className="text-[#546E7A] shrink-0 font-medium">Manual ID:</span>
                      <span className="font-mono font-bold text-[#0D1B2A] text-right break-all">
                        {citation.manual_id || "OEM-CATALOG"}
                      </span>
                    </div>
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-[#546E7A] shrink-0 font-medium">Cited Page:</span>
                      <span className="font-mono font-bold text-[#1565C0]">
                        Page {citation.page_num}
                      </span>
                    </div>
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-[#546E7A] shrink-0 font-medium">Relevance:</span>
                      <span className="font-mono font-bold text-[#2E7D32]">
                        {similarityPct}%
                      </span>
                    </div>
                  </div>

                  <div className="space-y-2">
                    <h4 className="text-[11px] font-bold uppercase tracking-wider text-[#546E7A]">
                      Grounded Manual Excerpt
                    </h4>
                    <blockquote className="p-4 rounded-2xl border border-[#D0DCE8] bg-white text-xs text-[#0D1B2A] leading-relaxed whitespace-pre-wrap break-words shadow-sm">
                      {citation.excerpt ||
                        "No excerpt snippet recorded for this citation."}
                    </blockquote>
                  </div>
                </div>
              </div>
            </div>
          </div>,
          document.body
        )}
    </>
  );
}
