"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Wrench,
  Languages,
} from "lucide-react";
import {
  AssistantQueryResponse,
  CitationBadgeData,
  queryAssistant,
} from "../../lib/api/assistant";
import { ApiError } from "../../lib/api/client";
import { CitationBadge } from "./CitationBadge";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  citations?: CitationBadgeData[];
  isGrounded?: boolean;
  latencyMs?: number;
  queryForRetry?: string;
}

interface ChatWindowProps {
  theme?: "dark" | "light";
  assetId?: number;
  onAssetIdChange?: (assetId: number | undefined) => void;
  initialMessages?: ChatMessage[];
  onCitationOpen?: (citation: CitationBadgeData) => void;
  contextLabel?: string | null;
  contextQuery?: string | null;
  pendingQuery?: string | null;
  onPendingQueryConsumed?: () => void;
  onClearContext?: () => void;
}

const SUGGESTED_PROMPTS = [
  "Buchholz relay gas alarm troubleshooting",
  "Siemens 8DA10 SF6 gas pressure density monitor",
  "Transformer oil BDV dielectric breakdown limit",
];

export function ChatWindow({
  theme = "light",
  assetId,
  onAssetIdChange,
  initialMessages = [],
  onCitationOpen,
  contextLabel,
  contextQuery,
  pendingQuery,
  onPendingQueryConsumed,
  onClearContext,
}: ChatWindowProps) {
  const [messages, setMessages] = useState<ChatMessage[]>(initialMessages);
  const [inputValue, setInputValue] = useState("");
  const [assetInput, setAssetInput] = useState<string>(
    assetId ? String(assetId) : ""
  );
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const lastConsumedPendingRef = useRef<string | null>(null);

  useEffect(() => {
    setAssetInput(assetId ? String(assetId) : "");
  }, [assetId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  const handleSubmitQuery = async (
    overrideQuery?: string,
    opts?: { language?: "en" | "ar" | "auto"; previousQuery?: string }
  ) => {
    const rawText = (overrideQuery ?? inputValue).trim();
    if (!rawText || loading) return;

    const parsedAsset =
      assetInput.trim() && Number(assetInput.trim()) > 0
        ? Number(assetInput.trim())
        : undefined;

    const lastTechnicalQuery =
      opts?.previousQuery ??
      [...messages]
        .reverse()
        .find(
          (m) =>
            m.role === "user" &&
            !/(عربي|بالعربي|تشرح|اشرح|ترجم|المشكل|ايه المشك|explain|translate|arabic)/i.test(
              m.content
            )
        )?.content ??
      contextQuery ??
      [...messages].reverse().find((m) => m.role === "user")?.content;

    const userMsg: ChatMessage = {
      id: `user-${Date.now()}`,
      role: "user",
      content: rawText,
      timestamp: new Date().toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
      }),
    };

    setMessages((prev) => [...prev, userMsg]);
    if (!overrideQuery) setInputValue("");
    setErrorMsg(null);
    setLoading(true);

    try {
      const res: AssistantQueryResponse = await queryAssistant({
        query: rawText,
        ...(lastTechnicalQuery ? { previous_query: lastTechnicalQuery } : {}),
        ...(opts?.language ? { language: opts.language } : {}),
        asset_id: parsedAsset,
      });

      const assistantMsg: ChatMessage = {
        id: `ai-${res.log_id}-${Date.now()}`,
        role: "assistant",
        content: res.answer,
        timestamp: new Date(res.timestamp).toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
        }),
        citations: res.citations,
        isGrounded: res.is_grounded,
        latencyMs: res.latency_ms,
        queryForRetry:
          lastTechnicalQuery &&
          /[\u0600-\u06FF]/.test(rawText) &&
          rawText.length < 40
            ? lastTechnicalQuery
            : rawText,
      };
      setMessages((prev) => [...prev, assistantMsg]);
    } catch (err: unknown) {
      if (err instanceof ApiError) {
        if (err.status === 403) {
          setErrorMsg(
            "Permission denied: Only Technicians, Engineers, and Admins may query equipment manuals."
          );
        } else if (err.status === 504) {
          setErrorMsg(
            "Request timed out (4.0s limit). Try narrowing your query or specifying an Asset ID."
          );
        } else {
          setErrorMsg(err.detail);
        }
      } else {
        setErrorMsg("Unable to reach AI Maintenance Assistant right now.");
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!pendingQuery || pendingQuery === lastConsumedPendingRef.current || loading) {
      return;
    }
    lastConsumedPendingRef.current = pendingQuery;
    onPendingQueryConsumed?.();
    void handleSubmitQuery(pendingQuery);
  }, [pendingQuery]);

  const canSend = !loading && inputValue.trim().length >= 3;

  return (
    <div className="flex flex-col h-full min-h-0 bg-[#0B1117] text-white">
      {/* Asset Context Filter Strip (High Contrast) */}
      <div className="px-5 py-3 border-b border-[#263240] bg-[#101720] flex items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2 text-[#CBD5E1]">
          <Wrench className="w-3.5 h-3.5 text-[#64B5F6]" />
          <span className="font-semibold">Asset Context ID:</span>
        </div>
        <input
          type="number"
          min={1}
          placeholder="Optional (e.g. 1)"
          aria-label="Asset Context ID"
          value={assetInput}
          onChange={(e) => {
            setAssetInput(e.target.value);
            const val = Number(e.target.value);
            onAssetIdChange?.(val > 0 ? val : undefined);
          }}
          className="w-36 px-3 py-1.5 rounded-xl border border-[#334155] bg-[#131B24] text-white placeholder:text-[#94A3B8] text-xs focus:outline-none focus:ring-1 focus:ring-[#64B5F6] [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none"
        />
      </div>

      {/* Royal Blue Sync/Focus Banner (Matching Mobile Work Queue Banner) */}
      {contextLabel && (
        <div className="mx-4 mt-3 px-4 py-2.5 rounded-2xl bg-[#0D47A1] border border-[#1E88E5]/60 flex items-center justify-between gap-2 text-[11px] text-white shadow-sm">
          <span className="truncate font-medium">
            <strong>Focused Asset:</strong> {contextLabel}
          </span>
          {onClearContext && (
            <button
              type="button"
              onClick={onClearContext}
              aria-label="Clear focused asset context"
              className="text-[#E3F2FD] hover:text-white shrink-0 px-1 cursor-pointer"
            >
              ✕
            </button>
          )}
        </div>
      )}

      {/* Scrollable Chat Messages */}
      <div className="flex-1 overflow-y-auto p-5 space-y-4">
        {messages.length === 0 && (
          <div className="space-y-4 py-1">
            <div className="p-5 rounded-2xl border border-[#263240] bg-[#131B24] space-y-2">
              <div className="flex items-center gap-2 text-xs font-bold text-[#64B5F6]">
                <Sparkles className="w-4 h-4" />
                <span>Substation AI Maintenance Copilot</span>
              </div>
              <p className="text-xs text-[#CBD5E1] leading-relaxed">
                Ask diagnostic or repair questions across ABB, Siemens, and
                Schneider OEM manuals. Answers include clickable citations that
                jump directly to the source manual page.
              </p>
            </div>

            <div className="space-y-2.5">
              <div className="text-[11px] font-bold uppercase tracking-wider text-[#94A3B8]">
                Quick Technician Prompts
              </div>
              <div className="flex flex-col gap-2">
                {SUGGESTED_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => handleSubmitQuery(prompt)}
                    className="text-left px-4 py-3 rounded-2xl border border-[#263240] bg-[#131B24] text-white hover:border-[#64B5F6] hover:bg-[#1E2631] text-xs font-medium transition cursor-pointer"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}

        {messages.map((msg) =>
          msg.role === "user" ? (
            <div key={msg.id} className="flex flex-col items-end space-y-1">
              <div className="max-w-[85%] px-4 py-3 rounded-2xl rounded-br-sm bg-[#1565C0] text-white text-xs font-medium leading-relaxed shadow-sm">
                {msg.content}
              </div>
              <span className="text-[10px] text-[#94A3B8] px-1">
                {msg.timestamp}
              </span>
            </div>
          ) : (
            <div key={msg.id} className="flex flex-col items-start space-y-1.5">
              <div className="w-full p-4 rounded-2xl rounded-tl-sm border border-[#263240] bg-[#131B24] text-white space-y-3 shadow-sm">
                {/* Grounding Header */}
                <div className="flex items-center justify-between gap-2 text-[11px]">
                  <span
                    className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full font-bold ${
                      msg.isGrounded
                        ? "bg-[#2E7D32]/25 text-[#81C784] border border-[#4CAF50]/40"
                        : "bg-[#E65100]/25 text-[#FFB74D] border border-[#FFA726]/40"
                    }`}
                  >
                    {msg.isGrounded ? (
                      <>
                        <ShieldCheck className="w-3.5 h-3.5" />
                        <span>Verified Manual Answer</span>
                      </>
                    ) : (
                      <>
                        <ShieldAlert className="w-3.5 h-3.5" />
                        <span>Low Confidence / Fallback</span>
                      </>
                    )}
                  </span>
                  {msg.latencyMs !== undefined && (
                    <span className="font-mono text-[10px] text-[#94A3B8]">
                      {Math.round(msg.latencyMs)} ms
                    </span>
                  )}
                </div>

                {/* Structured Answer Body */}
                <div className="space-y-2.5 text-xs leading-relaxed text-[#E2E8F0]">
                  {msg.content
                    .split(/\n{2,}/)
                    .map((block) => block.trim())
                    .filter(Boolean)
                    .map((block, idx) => {
                      const lines = block.split("\n").map((l) => l.trim()).filter(Boolean);
                      const isCard =
                        idx > 0 &&
                        lines.length >= 1 &&
                        (block.startsWith("📄") || block.startsWith("- ") || block.startsWith("• "));
                      if (!isCard) {
                        return (
                          <p key={idx} dir="auto" className="text-[#E2E8F0] font-medium">
                            {block}
                          </p>
                        );
                      }
                      return (
                        <div
                          key={idx}
                          className="p-3 rounded-xl border border-[#263240] bg-[#0B1117] space-y-1.5"
                        >
                          {lines.map((line, lIdx) => (
                            <div
                              key={lIdx}
                              dir="auto"
                              className={
                                lIdx === 0 && line.startsWith("📄")
                                  ? "text-[11px] font-bold text-[#64B5F6]"
                                  : "text-[12px] text-[#E2E8F0] leading-relaxed"
                              }
                            >
                              {line}
                            </div>
                          ))}
                        </div>
                      );
                    })}
                </div>

                {/* Clickable Citation Badges */}
                {msg.citations && msg.citations.length > 0 && (
                  <div className="pt-2.5 border-t border-[#263240] space-y-2">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-[#94A3B8]">
                      Manual Citations (Click to inspect PDF page)
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {msg.citations.map((cit, idx) => (
                        <CitationBadge
                          key={`${cit.document_name}-${cit.page_num}-${idx}`}
                          citation={cit}
                          theme={theme}
                          onOpenModal={onCitationOpen}
                        />
                      ))}
                    </div>
                  </div>
                )}

                {/* Actions */}
                {msg.queryForRetry && (
                  <div className="flex items-center justify-between pt-1.5 text-[11px] text-[#94A3B8]">
                    <span>{msg.timestamp}</span>
                    <div className="flex items-center gap-3">
                      {!/[\u0600-\u06FF]/.test(msg.content) && msg.isGrounded && (
                        <button
                          type="button"
                          disabled={loading}
                          onClick={() =>
                            handleSubmitQuery("اشرح لي الإجابة السابقة بالعربي", {
                              language: "ar",
                              previousQuery: msg.queryForRetry,
                            })
                          }
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-xl bg-[#1E2631] border border-[#334155] text-[#64B5F6] hover:text-white transition disabled:opacity-40 cursor-pointer font-semibold"
                        >
                          <Languages className="w-3.5 h-3.5" />
                          <span>شرح بالعربي</span>
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={loading}
                        onClick={() => handleSubmitQuery(msg.queryForRetry)}
                        className="inline-flex items-center gap-1 hover:text-[#64B5F6] transition disabled:opacity-40 cursor-pointer"
                      >
                        <RefreshCw className="w-3 h-3" />
                        <span>Re-Analyze</span>
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>
          )
        )}

        {loading && (
          <div
            data-testid="assistant-loading"
            className="p-4 rounded-2xl border border-[#263240] bg-[#131B24] space-y-2.5"
          >
            <div className="flex items-center justify-between text-[11px] text-[#64B5F6] font-bold">
              <span>Searching OEM equipment manuals...</span>
              <span className="font-mono">≤ 4.0s</span>
            </div>
            <div className="w-full h-2 rounded-full overflow-hidden bg-[#0B1117]">
              <div className="h-full w-2/3 bg-[#64B5F6] animate-pulse rounded-full" />
            </div>
          </div>
        )}

        {errorMsg && (
          <div
            role="alert"
            className="p-3.5 rounded-2xl border border-[#EF5350]/50 bg-[#C62828]/20 text-[#FFCDD2] text-xs flex items-start gap-2.5"
          >
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-[#EF5350]" />
            <span>{errorMsg}</span>
          </div>
        )}

        <div ref={bottomRef} />
      </div>

      {/* Bottom Query Input Form (High-Contrast Input + Crisp Visible Send Icon) */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          handleSubmitQuery();
        }}
        className="p-4 border-t border-[#263240] bg-[#101720]"
      >
        <div className="flex items-end gap-2.5">
          <textarea
            rows={2}
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSubmitQuery();
              }
            }}
            placeholder="Ask an equipment fault or repair question..."
            aria-label="Ask equipment manual question"
            className="flex-1 resize-none rounded-2xl border border-[#334155] bg-[#131B24] text-white placeholder:text-[#94A3B8] px-3.5 py-2.5 text-xs focus:outline-none focus:ring-1 focus:ring-[#64B5F6] focus:border-[#64B5F6]"
          />
          <button
            type="submit"
            disabled={!canSend}
            aria-label="Send query"
            className={`p-3 rounded-2xl transition ${
              canSend
                ? "bg-[#64B5F6] hover:bg-[#90CAF9] text-[#0D1B2A] shadow-sm cursor-pointer"
                : "bg-[#1E2631] text-[#CBD5E1] border border-[#334155] opacity-70 cursor-not-allowed"
            }`}
          >
            <Send className="w-4 h-4" />
          </button>
        </div>
      </form>
    </div>
  );
}
