"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Bot,
  Bug,
  Check,
  Copy,
  GripVertical,
  History,
  Languages,
  Maximize2,
  MessageSquare,
  Minimize2,
  Pencil,
  RefreshCw,
  Search,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  SquarePen,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import {
  AssistantQueryResponse,
  ChatSessionSummary,
  CitationBadgeData,
  OutcomeCategory,
  QALogItem,
  RagDebugTrace,
  VerificationStatus,
  deleteChatSession,
  getChatSessionDetail,
  listChatSessions,
  queryAssistant,
  renameChatSession,
} from "../../lib/api/assistant";
import { ApiError, getAccessToken } from "../../lib/api/client";
import { CitationBadge } from "./CitationBadge";

const ACTIVE_SESSION_STORAGE_KEY = "gridguard_active_chat_session_id";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  citations?: CitationBadgeData[];
  isGrounded?: boolean;
  outcomeCategory?: OutcomeCategory;
  verificationStatus?: VerificationStatus;
  statusReason?: string | null;
  scopeUsed?: string | null;
  scopeExplanation?: string | null;
  telemetryWarnings?: string[];
  debugTrace?: RagDebugTrace | null;
  latencyMs?: number;
  queryForRetry?: string;
}

interface ChatWindowProps {
  theme?: "dark" | "light";
  isOpen?: boolean;
  isExpanded?: boolean;
  onToggleExpand?: () => void;
  onClose?: () => void;
  assetId?: number;
  onAssetIdChange?: (assetId: number | undefined) => void;
  initialMessages?: ChatMessage[];
  onCitationOpen?: (citation: CitationBadgeData) => void;
  contextLabel?: string | null;
  contextQuery?: string | null;
  pendingQuery?: string | null;
  onPendingQueryConsumed?: () => void;
  onClearContext?: () => void;
  activeWorkOrderTitle?: string | null;
  onInsertToWorkOrder?: (noteText: string) => void;
}

function formatMessageTime(isoOrDate: string): string {
  const parsed = new Date(isoOrDate);
  if (Number.isNaN(parsed.getTime())) return isoOrDate;
  return parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function formatSessionTimestamp(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "";
  return parsed.toLocaleString([], {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function mapQALogsToChatMessages(items: QALogItem[]): ChatMessage[] {
  const mapped: ChatMessage[] = [];
  for (const item of items) {
    const formattedTime = formatMessageTime(item.timestamp);
    mapped.push({
      id: `user-log-${item.id}`,
      role: "user",
      content: item.query,
      timestamp: formattedTime,
    });
    mapped.push({
      id: `ai-log-${item.id}`,
      role: "assistant",
      content: item.ai_response,
      timestamp: formattedTime,
      citations: item.citations ?? [],
      isGrounded: item.is_grounded,
      verificationStatus:
        item.verification_status ??
        (item.is_grounded ? "Verified Manual Answer" : "Insufficient Evidence"),
      statusReason: item.status_reason ?? null,
      latencyMs: item.latency_ms ?? undefined,
      queryForRetry: item.query,
    });
  }
  return mapped;
}

/**
 * Render inline rich tokens inside text (`**bold**`, `` `code` ``, and `[Document: ... | Page: N]`).
 */
function renderInlineTokens(text: string): React.ReactNode[] {
  const tokenRegex =
    /(\[Document:\s*([^|\]]+?)\s*\|\s*Page:\s*(\d+)\]|`[^`]+`|\*\*[^*]+\*\*)/g;
  const parts: React.ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let keyIdx = 0;

  while ((match = tokenRegex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parts.push(text.slice(lastIndex, match.index));
    }
    const token = match[0];
    if (match[2] && match[3]) {
      parts.push(
        <span
          key={`cit-${keyIdx++}`}
          title={`${match[2].trim()} — Page ${match[3]}`}
          className="inline-flex items-center mx-0.5 px-1.5 py-0.5 rounded-md bg-[#1B2029] border border-[#2C3342] text-[#93C5FD] font-mono text-[11px] align-baseline"
        >
          p.{match[3]}
        </span>
      );
    } else if (token.startsWith("`") && token.endsWith("`")) {
      parts.push(
        <code
          key={`code-${keyIdx++}`}
          className="mx-0.5 px-1.5 py-0.5 rounded-md bg-[#1B2029] border border-[#2C3342] text-[#E5E7EB] font-mono text-[12px]"
        >
          {token.slice(1, -1)}
        </code>
      );
    } else if (token.startsWith("**") && token.endsWith("**")) {
      parts.push(
        <strong key={`bold-${keyIdx++}`} className="font-semibold text-white">
          {token.slice(2, -2)}
        </strong>
      );
    }
    lastIndex = match.index + token.length;
  }

  if (lastIndex < text.length) {
    parts.push(text.slice(lastIndex));
  }
  return parts;
}

function FormattedAnswerBody({ content }: { content: string }) {
  const lines = content.split("\n");
  const elements: React.ReactNode[] = [];
  let listItems: { ordered: boolean; text: string }[] = [];
  let blockKey = 0;

  const flushList = () => {
    if (listItems.length === 0) return;
    const isOrdered = listItems[0].ordered;
    const ListTag = isOrdered ? "ol" : "ul";
    elements.push(
      <ListTag
        key={`list-${blockKey++}`}
        className={`${
          isOrdered ? "list-decimal" : "list-disc"
        } pl-5 space-y-2 text-[13.5px] leading-[1.65] text-[#D1D5DB] marker:text-[#8B949E]`}
      >
        {listItems.map((item, idx) => (
          <li key={idx} dir="auto" className="pl-1">
            {renderInlineTokens(item.text)}
          </li>
        ))}
      </ListTag>
    );
    listItems = [];
  };

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      flushList();
      continue;
    }

    const bulletMatch = trimmed.match(/^(?:[-*•]\s+)(.+)$/);
    const orderedMatch = trimmed.match(/^(?:\d+[.)]\s+)(.+)$/);

    if (bulletMatch) {
      if (listItems.length > 0 && listItems[0].ordered) flushList();
      listItems.push({ ordered: false, text: bulletMatch[1] });
      continue;
    }

    if (orderedMatch) {
      if (listItems.length > 0 && !listItems[0].ordered) flushList();
      listItems.push({ ordered: true, text: orderedMatch[1] });
      continue;
    }

    flushList();

    if (trimmed.startsWith("### ") || trimmed.startsWith("## ")) {
      const headingText = trimmed.replace(/^#{2,3}\s+/, "");
      elements.push(
        <h4
          key={`h-${blockKey++}`}
          dir="auto"
          className="text-[14px] font-semibold text-white pt-1"
        >
          {renderInlineTokens(headingText)}
        </h4>
      );
    } else if (trimmed.startsWith("📄")) {
      elements.push(
        <div
          key={`src-${blockKey++}`}
          dir="auto"
          className="text-[12px] font-semibold text-[#93C5FD] pt-1"
        >
          {renderInlineTokens(trimmed)}
        </div>
      );
    } else {
      elements.push(
        <p
          key={`p-${blockKey++}`}
          dir="auto"
          className="text-[13.5px] leading-[1.68] text-[#E5E7EB]"
        >
          {renderInlineTokens(trimmed)}
        </p>
      );
    }
  }

  flushList();

  return <div className="space-y-3">{elements}</div>;
}

export function ChatWindow({
  theme = "light",
  isOpen = true,
  isExpanded = false,
  onToggleExpand,
  onClose,
  assetId,
  onAssetIdChange,
  initialMessages = [],
  onCitationOpen,
  contextLabel,
  contextQuery,
  pendingQuery,
  onPendingQueryConsumed,
  onClearContext,
  activeWorkOrderTitle,
  onInsertToWorkOrder,
}: ChatWindowProps) {
  const [messages, setMessages] = useState<ChatMessage[]>(initialMessages);
  const [inputValue, setInputValue] = useState("");
  const [assetInput, setAssetInput] = useState<string>(
    assetId ? String(assetId) : ""
  );
  const [loading, setLoading] = useState(false);
  const [debugMode, setDebugMode] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [copiedMsgId, setCopiedMsgId] = useState<string | null>(null);

  // Multi-chat & per-user persistent session state
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<number | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyFilter, setHistoryFilter] = useState("");
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [loadingSessionId, setLoadingSessionId] = useState<number | null>(null);
  const [editingSessionId, setEditingSessionId] = useState<number | null>(null);
  const [editingTitle, setEditingTitle] = useState("");

  const bottomRef = useRef<HTMLDivElement | null>(null);
  const lastConsumedPendingRef = useRef<string | null>(null);
  const restoredOnceRef = useRef(false);

  useEffect(() => {
    setAssetInput(assetId ? String(assetId) : "");
  }, [assetId]);

  useEffect(() => {
    if (!historyOpen) {
      bottomRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages, loading, historyOpen]);

  const activeSessionTitle = useMemo(() => {
    if (!activeSessionId) return "GridGuard AI Assistant";
    return (
      sessions.find((s) => s.id === activeSessionId)?.title ??
      "GridGuard AI Assistant"
    );
  }, [activeSessionId, sessions]);

  const filteredSessions = useMemo(() => {
    const q = historyFilter.trim().toLowerCase();
    if (!q) return sessions;
    return sessions.filter(
      (s) =>
        s.title.toLowerCase().includes(q) ||
        (s.last_query ?? "").toLowerCase().includes(q)
    );
  }, [sessions, historyFilter]);

  const loadSession = useCallback(
    async (sessionId: number) => {
      setLoadingSessionId(sessionId);
      setErrorMsg(null);
      try {
        const detail = await getChatSessionDetail(sessionId);
        setActiveSessionId(detail.id);
        setMessages(mapQALogsToChatMessages(detail.messages));
        if (detail.asset_id) {
          setAssetInput(String(detail.asset_id));
          onAssetIdChange?.(detail.asset_id);
        }
        if (typeof window !== "undefined") {
          localStorage.setItem(ACTIVE_SESSION_STORAGE_KEY, String(detail.id));
        }
        setHistoryOpen(false);
      } catch (err: unknown) {
        if (err instanceof ApiError && err.status === 404) {
          if (typeof window !== "undefined") {
            localStorage.removeItem(ACTIVE_SESSION_STORAGE_KEY);
          }
          setSessions((prev) => prev.filter((s) => s.id !== sessionId));
        } else if (err instanceof ApiError) {
          setErrorMsg(err.detail);
        } else {
          setErrorMsg("Unable to load saved chat conversation.");
        }
      } finally {
        setLoadingSessionId(null);
      }
    },
    [onAssetIdChange]
  );

  const refreshSessions = useCallback(
    async (opts?: { autoRestore?: boolean }) => {
      if (!getAccessToken()) return;
      setLoadingHistory(true);
      try {
        const list = await listChatSessions(undefined, 50);
        setSessions(list);

        if (opts?.autoRestore && !restoredOnceRef.current && list.length > 0) {
          restoredOnceRef.current = true;
          const savedRaw =
            typeof window !== "undefined"
              ? localStorage.getItem(ACTIVE_SESSION_STORAGE_KEY)
              : null;
          const savedId = savedRaw ? Number(savedRaw) : NaN;
          const match = list.find((s) => s.id === savedId) ?? list[0];
          if (match) {
            await loadSession(match.id);
          }
        }
      } catch {
        // Ignore transient history sync failures so chat stays usable.
      } finally {
        setLoadingHistory(false);
      }
    },
    [loadSession]
  );

  useEffect(() => {
    if (!isOpen || !getAccessToken()) return;
    const shouldRestore =
      !restoredOnceRef.current && messages.length === 0 && !pendingQuery;
    void refreshSessions({ autoRestore: shouldRestore });
  }, [isOpen, messages.length, pendingQuery, refreshSessions]);

  const handleStartNewChat = () => {
    setActiveSessionId(null);
    setMessages([]);
    setErrorMsg(null);
    setHistoryOpen(false);
    setEditingSessionId(null);
    restoredOnceRef.current = true;
    if (typeof window !== "undefined") {
      localStorage.removeItem(ACTIVE_SESSION_STORAGE_KEY);
    }
  };

  const handleRenameSubmit = async (sessionId: number) => {
    const clean = editingTitle.trim();
    if (!clean) {
      setEditingSessionId(null);
      return;
    }
    try {
      const updated = await renameChatSession(sessionId, clean);
      setSessions((prev) =>
        prev.map((s) => (s.id === sessionId ? updated : s))
      );
      setEditingSessionId(null);
    } catch (err: unknown) {
      setErrorMsg(
        err instanceof ApiError ? err.detail : "Failed to rename chat thread."
      );
    }
  };

  const handleDeleteSession = async (
    e: React.MouseEvent,
    sessionId: number
  ) => {
    e.stopPropagation();
    try {
      await deleteChatSession(sessionId);
      setSessions((prev) => prev.filter((s) => s.id !== sessionId));
      if (activeSessionId === sessionId) {
        handleStartNewChat();
      }
    } catch (err: unknown) {
      setErrorMsg(
        err instanceof ApiError ? err.detail : "Failed to delete chat thread."
      );
    }
  };

  const handleCopyMessage = async (msgId: string, content: string) => {
    try {
      await navigator.clipboard?.writeText(content);
      setCopiedMsgId(msgId);
      setTimeout(() => {
        setCopiedMsgId((curr) => (curr === msgId ? null : curr));
      }, 1800);
    } catch {
      // Clipboard unavailable in restricted browser contexts.
    }
  };

  const handleSubmitQuery = async (
    overrideQuery?: string,
    opts?: {
      language?: "en" | "ar" | "auto";
      previousQuery?: string;
      forceNewSession?: boolean;
    }
  ) => {
    const rawText = (overrideQuery ?? inputValue).trim();
    if (!rawText || loading) return;

    const targetSessionId = opts?.forceNewSession ? null : activeSessionId;
    if (opts?.forceNewSession) {
      setActiveSessionId(null);
      setMessages([]);
      if (typeof window !== "undefined") {
        localStorage.removeItem(ACTIVE_SESSION_STORAGE_KEY);
      }
    }
    setHistoryOpen(false);

    const parsedAsset =
      assetInput.trim() && Number(assetInput.trim()) > 0
        ? Number(assetInput.trim())
        : undefined;

    const priorMsgs = opts?.forceNewSession ? [] : messages;
    const lastTechnicalQuery =
      opts?.previousQuery ??
      [...priorMsgs]
        .reverse()
        .find(
          (m) =>
            m.role === "user" &&
            !/(عربي|بالعربي|تشرح|اشرح|ترجم|المشكل|ايه المشك|explain|translate|arabic)/i.test(
              m.content
            )
        )?.content ??
      contextQuery ??
      [...priorMsgs].reverse().find((m) => m.role === "user")?.content;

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
        ...(targetSessionId !== null ? { session_id: targetSessionId } : {}),
        ...(lastTechnicalQuery ? { previous_query: lastTechnicalQuery } : {}),
        ...(opts?.language ? { language: opts.language } : {}),
        asset_id: parsedAsset,
      });

      const assistantMsg: ChatMessage = {
        id: `ai-${res.log_id}-${Date.now()}`,
        role: "assistant",
        content: res.answer,
        timestamp: formatMessageTime(res.timestamp),
        citations: res.citations,
        isGrounded: res.is_grounded,
        outcomeCategory: res.outcome_category,
        verificationStatus:
          res.verification_status ??
          (res.is_grounded ? "Verified Manual Answer" : "Insufficient Evidence"),
        statusReason: res.status_reason ?? null,
        scopeUsed: res.scope_used ?? null,
        scopeExplanation: res.scope_explanation ?? null,
        telemetryWarnings: res.telemetry_warnings ?? [],
        debugTrace: res.debug_trace ?? null,
        latencyMs: res.latency_ms,
        queryForRetry:
          lastTechnicalQuery &&
          /[\u0600-\u06FF]/.test(rawText) &&
          rawText.length < 40
            ? lastTechnicalQuery
            : rawText,
      };
      setMessages((prev) => [...prev, assistantMsg]);

      if (res.session_id) {
        setActiveSessionId(res.session_id);
        restoredOnceRef.current = true;
        if (typeof window !== "undefined") {
          localStorage.setItem(
            ACTIVE_SESSION_STORAGE_KEY,
            String(res.session_id)
          );
        }
        if (getAccessToken()) {
          void refreshSessions({ autoRestore: false });
        }
      }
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
    void handleSubmitQuery(pendingQuery, { forceNewSession: true });
  }, [pendingQuery]);

  const canSend = !loading && inputValue.trim().length >= 3;

  return (
    <div className="flex flex-col h-full min-h-0 bg-[#0E1015] text-[#E5E7EB]">
      {/* Minimal Sleek Dark IDE-Style Header Bar */}
      <div
        data-testid="chat-session-toolbar"
        className="h-12 px-4 border-b border-[#1E222B] bg-[#0E1015] flex items-center justify-between gap-2 shrink-0"
      >
        {/* Left Controls: Grip + New Chat Icon + History Icon */}
        <div className="flex items-center gap-1">
          <span
            aria-hidden="true"
            className="p-1 text-[#6E7681] hidden sm:inline-flex"
          >
            <GripVertical className="w-4 h-4" />
          </span>
          <button
            type="button"
            data-testid="new-chat-btn"
            aria-label="Start new chat"
            title="New Chat"
            onClick={handleStartNewChat}
            className="p-2 rounded-lg text-[#9CA3AF] hover:text-white hover:bg-[#1B1F2A] transition cursor-pointer"
          >
            <SquarePen className="w-4 h-4" />
          </button>
          <button
            type="button"
            data-testid="toggle-debug-btn"
            aria-label="Toggle RAG retrieval debug info"
            title="Admin RAG Debug (chunks, scores, filter cascade)"
            onClick={() => setDebugMode((prev) => !prev)}
            className={`inline-flex items-center gap-1 px-2 py-1.5 rounded-lg text-[11px] font-semibold transition cursor-pointer ${
              debugMode
                ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                : "text-[#9CA3AF] hover:text-white hover:bg-[#1B1F2A]"
            }`}
          >
            <Bug className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Debug</span>
          </button>
          <button
            type="button"
            data-testid="toggle-history-btn"
            aria-label="Toggle chat history"
            title="Saved Chat History"
            onClick={() => {
              const next = !historyOpen;
              setHistoryOpen(next);
              if (next && getAccessToken()) {
                void refreshSessions({ autoRestore: false });
              }
            }}
            className={`relative p-2 rounded-lg transition cursor-pointer ${
              historyOpen
                ? "bg-[#1B1F2A] text-white"
                : "text-[#9CA3AF] hover:text-white hover:bg-[#1B1F2A]"
            }`}
          >
            <History className="w-4 h-4" />
            {sessions.length > 0 && (
              <span className="absolute -top-0.5 -right-0.5 min-w-[16px] h-4 px-1 rounded-full bg-[#2563EB] text-white text-[9px] font-bold flex items-center justify-center">
                {sessions.length}
              </span>
            )}
          </button>
        </div>

        {/* Center Active Thread Title */}
        <div
          dir="auto"
          title={activeSessionTitle}
          className="flex-1 min-w-0 text-center px-2 text-xs font-medium text-[#9CA3AF] truncate"
        >
          {activeSessionTitle}
        </div>

        {/* Right Window Controls: Expand + Close */}
        <div className="flex items-center gap-1">
          {onToggleExpand && (
            <button
              type="button"
              aria-label={isExpanded ? "Collapse assistant panel" : "Expand assistant panel"}
              title={isExpanded ? "Restore side panel size" : "Expand panel"}
              onClick={onToggleExpand}
              className="hidden sm:inline-flex p-2 rounded-lg text-[#9CA3AF] hover:text-white hover:bg-[#1B1F2A] transition cursor-pointer"
            >
              {isExpanded ? (
                <Minimize2 className="w-4 h-4" />
              ) : (
                <Maximize2 className="w-4 h-4" />
              )}
            </button>
          )}
          {onClose && (
            <button
              type="button"
              aria-label="Close AI Assistant"
              title="Close"
              onClick={onClose}
              className="p-2 rounded-lg text-[#9CA3AF] hover:text-white hover:bg-[#1B1F2A] transition cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          )}
        </div>
      </div>

      {/* Main Content Area: Either History Panel OR Spacious Conversation Stream */}
      {historyOpen ? (
        <div
          data-testid="chat-history-panel"
          className="flex-1 overflow-y-auto px-5 py-4 space-y-3 bg-[#0E1015]"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[#8B949E]">
              Saved Conversations
            </h3>
            <button
              type="button"
              onClick={() => setHistoryOpen(false)}
              aria-label="Close chat history"
              className="text-xs text-[#8B949E] hover:text-white p-1 cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {sessions.length > 0 && (
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-[#6E7681] absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={historyFilter}
                onChange={(e) => setHistoryFilter(e.target.value)}
                placeholder="Search saved conversations..."
                aria-label="Search saved conversations"
                className="w-full pl-8 pr-3 py-2 rounded-xl border border-[#252A36] bg-[#14171F] text-xs text-white placeholder:text-[#6E7681] focus:outline-none focus:border-[#4B5563]"
              />
            </div>
          )}

          {loadingHistory && sessions.length === 0 ? (
            <div className="p-4 rounded-xl border border-[#252A36] bg-[#14171F] text-xs text-[#8B949E]">
              Loading your saved chats...
            </div>
          ) : filteredSessions.length === 0 ? (
            <div className="p-6 rounded-xl border border-[#252A36] bg-[#14171F] text-center space-y-2">
              <MessageSquare className="w-6 h-6 text-[#93C5FD] mx-auto opacity-80" />
              <p className="text-xs text-[#9CA3AF]">
                {sessions.length === 0
                  ? "No saved chats yet. Ask any question below to start your first saved thread."
                  : "No matching chats found."}
              </p>
            </div>
          ) : (
            <div className="space-y-2">
              {filteredSessions.map((session) => {
                const isActive = session.id === activeSessionId;
                const isEditing = editingSessionId === session.id;
                const isLoadingItem = loadingSessionId === session.id;

                return (
                  <div
                    key={session.id}
                    data-testid={`chat-session-item-${session.id}`}
                    onClick={() => {
                      if (!isEditing) void loadSession(session.id);
                    }}
                    className={`group p-3.5 rounded-xl border transition cursor-pointer space-y-1.5 ${
                      isActive
                        ? "border-[#3B82F6]/70 bg-[#171D29]"
                        : "border-[#252A36] bg-[#14171F] hover:border-[#384152]"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      {isEditing ? (
                        <div
                          className="flex-1 flex items-center gap-1.5"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <input
                            type="text"
                            autoFocus
                            value={editingTitle}
                            onChange={(e) => setEditingTitle(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") {
                                void handleRenameSubmit(session.id);
                              } else if (e.key === "Escape") {
                                setEditingSessionId(null);
                              }
                            }}
                            aria-label="Edit chat title"
                            className="flex-1 px-2 py-1 rounded-lg border border-[#3B82F6] bg-[#0E1015] text-xs text-white focus:outline-none"
                          />
                          <button
                            type="button"
                            aria-label="Save chat title"
                            onClick={() => void handleRenameSubmit(session.id)}
                            className="p-1 text-[#81C784] hover:text-white cursor-pointer"
                          >
                            <Check className="w-3.5 h-3.5" />
                          </button>
                          <button
                            type="button"
                            aria-label="Cancel rename"
                            onClick={() => setEditingSessionId(null)}
                            className="p-1 text-[#8B949E] hover:text-white cursor-pointer"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      ) : (
                        <>
                          <div
                            dir="auto"
                            className="text-xs font-semibold text-[#F3F4F6] line-clamp-1 flex-1"
                          >
                            {session.title}
                          </div>
                          <div
                            className="flex items-center gap-1 shrink-0"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              aria-label={`Rename ${session.title}`}
                              onClick={() => {
                                setEditingSessionId(session.id);
                                setEditingTitle(session.title);
                              }}
                              className="p-1 rounded-lg text-[#8B949E] hover:text-white hover:bg-[#1B1F2A] transition cursor-pointer"
                            >
                              <Pencil className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              aria-label={`Delete ${session.title}`}
                              onClick={(e) =>
                                void handleDeleteSession(e, session.id)
                              }
                              className="p-1 rounded-lg text-[#8B949E] hover:text-[#F87171] hover:bg-[#1B1F2A] transition cursor-pointer"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </>
                      )}
                    </div>

                    {session.last_query && (
                      <p
                        dir="auto"
                        className="text-[11px] text-[#8B949E] line-clamp-1"
                      >
                        {session.last_query}
                      </p>
                    )}

                    <div className="flex items-center justify-between gap-2 text-[10px] text-[#6E7681]">
                      <span>{formatSessionTimestamp(session.updated_at)}</span>
                      <div className="flex items-center gap-1.5">
                        {session.asset_id && (
                          <span className="px-1.5 py-0.5 rounded bg-[#1B2433] text-[#93C5FD] font-medium">
                            Asset #{session.asset_id}
                          </span>
                        )}
                        <span className="px-1.5 py-0.5 rounded bg-[#1B1F2A] text-[#9CA3AF] font-medium">
                          {isLoadingItem
                            ? "Loading..."
                            : `${session.message_count} ${
                                session.message_count === 1 ? "turn" : "turns"
                              }`}
                        </span>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto px-5 py-5 space-y-6">
          {/* Compact Right-Aligned Context Chip (like IDE file/asset badge) */}
          {contextLabel && (
            <div className="flex justify-end">
              <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded-xl border border-[#282E3A] bg-[#14171F] text-[12px] text-[#D1D5DB]">
                <Wrench className="w-3.5 h-3.5 text-[#93C5FD]" />
                <span className="truncate max-w-[300px] font-medium">
                  {contextLabel}
                </span>
                {onClearContext && (
                  <button
                    type="button"
                    onClick={onClearContext}
                    aria-label="Clear focused asset context"
                    className="text-[#8B949E] hover:text-white cursor-pointer"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
            </div>
          )}

          {/* Clean Empty Welcome State */}
          {messages.length === 0 && (
            <div className="pt-8 pb-4 px-2 space-y-3">
              <div className="inline-flex items-center gap-2.5 text-sm font-semibold text-white">
                <span className="w-8 h-8 rounded-full bg-[#1B1F2A] border border-[#2C3342] flex items-center justify-center text-[#93C5FD]">
                  <Bot className="w-4 h-4" />
                </span>
                <span>Substation AI Maintenance Copilot</span>
              </div>
              <p className="text-[13.5px] leading-[1.65] text-[#9CA3AF] max-w-[92%]">
                Ask any diagnostic, specification, or repair question freely
                below across ingested ABB &amp; Siemens OEM manuals. Answers are
                strictly verified against indexed pages with clickable PDF
                citations and automatically saved to your personal History.
              </p>
            </div>
          )}

          {/* Spacious Editorial Conversation Stream */}
          {messages.map((msg) =>
            msg.role === "user" ? (
              <div key={msg.id} className="flex justify-end">
                <div
                  dir="auto"
                  className="max-w-[85%] px-4 py-2.5 rounded-2xl border border-[#282E3A] bg-[#1B1F2A] text-[#F3F4F6] text-[13.5px] leading-relaxed shadow-sm"
                >
                  {msg.content}
                </div>
              </div>
            ) : (
              <div key={msg.id} className="flex items-start gap-3.5">
                {/* Left Minimal Copilot Avatar */}
                <div className="w-7 h-7 rounded-full bg-[#1B1F2A] border border-[#2D3342] flex items-center justify-center text-[#D1D5DB] shrink-0 mt-0.5">
                  <Bot className="w-4 h-4" />
                </div>

                {/* Unboxed Clean Editorial Answer Body */}
                <div className="flex-1 min-w-0 space-y-3.5">
                  {msg.telemetryWarnings && msg.telemetryWarnings.length > 0 && (
                    <div
                      data-testid="telemetry-sanity-warning"
                      className="p-2.5 rounded-xl border border-amber-500/40 bg-amber-950/40 text-amber-200 text-xs space-y-1"
                    >
                      {msg.telemetryWarnings.map((w, wi) => (
                        <div key={wi} className="flex items-start gap-1.5">
                          <AlertTriangle className="w-3.5 h-3.5 text-amber-400 shrink-0 mt-0.5" />
                          <span>{w}</span>
                        </div>
                      ))}
                    </div>
                  )}

                  {msg.scopeExplanation && (
                    <div className="text-[11px] text-[#93C5FD]/90 font-mono">
                      Scope: {msg.scopeExplanation}
                    </div>
                  )}

                  <FormattedAnswerBody content={msg.content} />

                  {/* Admin/Engineer RAG Debug Trace Panel */}
                  {debugMode && msg.debugTrace && (
                    <div
                      data-testid="rag-debug-panel"
                      className="p-3 rounded-xl border border-[#2D3548] bg-[#131722] text-[11px] font-mono text-[#CBD5E1] space-y-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 text-amber-300 font-bold">
                        <span>
                          RAG Debug · Outcome: {msg.debugTrace.outcome_category} · Scope: {msg.debugTrace.filter_scope_used}
                        </span>
                        <span>
                          Candidates: {msg.debugTrace.candidates_before_filter} → {msg.debugTrace.candidates_after_filter} (used {msg.debugTrace.relevant_chunks_used})
                        </span>
                      </div>
                      <div>
                        Rewritten Query: <span className="text-sky-300">{msg.debugTrace.rewritten_query}</span>
                      </div>
                      {msg.debugTrace.stage_latencies_ms && (
                        <div className="text-[10px] text-[#94A3B8]">
                          Stages (ms): {Object.entries(msg.debugTrace.stage_latencies_ms).map(([k, v]) => `${k}=${v}`).join(" · ")}
                        </div>
                      )}
                      {msg.debugTrace.top_k_chunks && msg.debugTrace.top_k_chunks.length > 0 && (
                        <div className="space-y-1 max-h-40 overflow-y-auto pt-1 border-t border-[#1E293B]">
                          {msg.debugTrace.top_k_chunks.map((ch, ci) => (
                            <div key={ci} className="text-[10px] text-[#94A3B8]">
                              <span className="text-emerald-300">
                                [{ch.manual_id} | {ch.manufacturer} | p.{ch.page_num}
                                {ch.printed_page ? ` (printed ${ch.printed_page})` : ""}]
                              </span>{" "}
                              dense={ch.dense_score ?? "-"} bm25={ch.bm25_score ?? "-"} rrf={ch.rrf_score ?? "-"} — {ch.excerpt_preview}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}

                  {/* Clickable Citation Pills */}
                  {msg.citations && msg.citations.length > 0 && (
                    <div className="pt-1 flex flex-wrap gap-2">
                      {msg.citations.map((cit, idx) => (
                        <CitationBadge
                          key={`${cit.document_name}-${cit.page_num}-${idx}`}
                          citation={cit}
                          theme={theme}
                          onOpenModal={onCitationOpen}
                        />
                      ))}
                    </div>
                  )}

                  {/* Minimal Bottom Action Icon Strip (Copy · AR · Retry · Verified) */}
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-[#8B949E]">
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        aria-label="Copy answer"
                        title="Copy answer"
                        onClick={() =>
                          void handleCopyMessage(msg.id, msg.content)
                        }
                        className="p-1.5 rounded-lg hover:bg-[#1B1F2A] hover:text-white transition cursor-pointer"
                      >
                        {copiedMsgId === msg.id ? (
                          <Check className="w-3.5 h-3.5 text-[#81C784]" />
                        ) : (
                          <Copy className="w-3.5 h-3.5" />
                        )}
                      </button>

                      {msg.queryForRetry && (
                        <button
                          type="button"
                          disabled={loading}
                          aria-label="Re-Analyze"
                          title="Regenerate / Re-Analyze"
                          onClick={() => handleSubmitQuery(msg.queryForRetry)}
                          className="p-1.5 rounded-lg hover:bg-[#1B1F2A] hover:text-white transition disabled:opacity-40 cursor-pointer"
                        >
                          <RefreshCw className="w-3.5 h-3.5" />
                        </button>
                      )}

                      {msg.queryForRetry &&
                        !/[\u0600-\u06FF]/.test(msg.content) &&
                        msg.isGrounded && (
                          <button
                            type="button"
                            disabled={loading}
                            onClick={() =>
                              handleSubmitQuery(
                                "اشرح لي الإجابة السابقة بالعربي",
                                {
                                  language: "ar",
                                  previousQuery: msg.queryForRetry,
                                }
                              )
                            }
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg hover:bg-[#1B1F2A] text-[11px] text-[#93C5FD] hover:text-white transition disabled:opacity-40 cursor-pointer font-medium"
                          >
                            <Languages className="w-3.5 h-3.5" />
                            <span>شرح بالعربي</span>
                          </button>
                        )}

                      {activeWorkOrderTitle && onInsertToWorkOrder && (
                        <button
                          type="button"
                          onClick={() => {
                            const citRef =
                              msg.citations && msg.citations.length > 0
                                ? ` [Ref: ${msg.citations[0].document_name} p.${msg.citations[0].page_num}]`
                                : "";
                            const compact = msg.content.replace(/\s+/g, " ").trim().slice(0, 320);
                            onInsertToWorkOrder(`AI Guidance: ${compact}${citRef}`);
                          }}
                          data-testid="insert-ai-to-wo-btn"
                          className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-[#1769C2]/20 hover:bg-[#1769C2]/40 text-[11px] text-[#93C5FD] hover:text-white transition cursor-pointer font-semibold"
                        >
                          <Wrench className="w-3 h-3" />
                          <span>Add to WO Notes</span>
                        </button>
                      )}
                    </div>

                    <div className="flex items-center gap-2 text-[11px]">
                      {msg.outcomeCategory && msg.outcomeCategory !== "ANSWERED" && (
                        <span
                          data-testid="outcome-category-badge"
                          className={`px-2 py-0.5 rounded-full font-mono font-bold text-[10px] ${
                            msg.outcomeCategory === "NO_MANUAL_AVAILABLE"
                              ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                              : msg.outcomeCategory === "INGESTION_PENDING"
                                ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                                : msg.outcomeCategory === "INGESTION_FAILED"
                                  ? "bg-red-500/20 text-red-300 border border-red-500/40"
                                  : "bg-slate-600/30 text-slate-300 border border-slate-500/40"
                          }`}
                        >
                          {msg.outcomeCategory}
                        </span>
                      )}
                      {(() => {
                        const status: VerificationStatus =
                          msg.verificationStatus ??
                          (msg.isGrounded
                            ? "Verified Manual Answer"
                            : "Insufficient Evidence");

                        if (status === "Verified Manual Answer") {
                          return (
                            <span
                              data-testid="verification-status-badge"
                              title={msg.statusReason || "Supported by verified OEM manual citations"}
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full font-medium text-[#81C784] bg-[#2E7D32]/15"
                            >
                              <ShieldCheck className="w-3 h-3" />
                              <span>Verified Manual Answer</span>
                            </span>
                          );
                        }
                        if (status === "Partially Supported") {
                          return (
                            <span
                              data-testid="verification-status-badge"
                              title={msg.statusReason || "Partially supported by manual passages; verify remaining points"}
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full font-medium text-[#60A5FA] bg-[#1565C0]/20"
                            >
                              <ShieldAlert className="w-3 h-3" />
                              <span>Partially Supported</span>
                            </span>
                          );
                        }
                        if (status === "General Knowledge Answer") {
                          return (
                            <span
                              data-testid="verification-status-badge"
                              title={msg.statusReason || "Answered using general engineering knowledge (not verified by OEM manuals)"}
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full font-medium text-[#C4B5FD] bg-[#6D28D9]/20"
                            >
                              <Sparkles className="w-3 h-3" />
                              <span>General Knowledge (Unverified)</span>
                            </span>
                          );
                        }
                        if (status === "Retrieval Failed") {
                          return (
                            <span
                              data-testid="verification-status-badge"
                              title={msg.statusReason || "No sufficiently relevant source was retrieved"}
                              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full font-medium text-[#FCA5A5] bg-[#B91C1C]/20"
                            >
                              <AlertTriangle className="w-3 h-3" />
                              <span>Retrieval Failed</span>
                            </span>
                          );
                        }
                        return (
                          <span
                            data-testid="verification-status-badge"
                            title={msg.statusReason || "Available manuals do not contain sufficient relevant evidence"}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full font-medium text-[#FFB74D] bg-[#E65100]/15"
                          >
                            <ShieldAlert className="w-3 h-3" />
                            <span>Insufficient Evidence</span>
                          </span>
                        );
                      })()}
                      {msg.latencyMs !== undefined && (
                        <span className="font-mono text-[10px] text-[#6E7681]">
                          {Math.round(msg.latencyMs)} ms
                        </span>
                      )}
                    </div>
                  </div>
                  {msg.statusReason &&
                    msg.verificationStatus &&
                    msg.verificationStatus !== "Verified Manual Answer" && (
                      <p
                        data-testid="verification-status-reason"
                        className="text-[11px] text-[#9CA3AF] pt-1"
                      >
                        {msg.statusReason}
                      </p>
                    )}
                </div>
              </div>
            )
          )}

          {loading && (
            <div
              data-testid="assistant-loading"
              className="flex items-start gap-3.5"
            >
              <div className="w-7 h-7 rounded-full bg-[#1B1F2A] border border-[#2D3342] flex items-center justify-center text-[#93C5FD] shrink-0">
                <Bot className="w-4 h-4 animate-pulse" />
              </div>
              <div className="flex-1 pt-1 space-y-2.5">
                <div className="flex items-center gap-2 text-xs text-[#9CA3AF]">
                  <span>Searching OEM manuals &amp; verifying pages...</span>
                </div>
                <div className="w-48 h-1.5 rounded-full overflow-hidden bg-[#1B1F2A]">
                  <div className="h-full w-2/3 bg-[#60A5FA] animate-pulse rounded-full" />
                </div>
              </div>
            </div>
          )}

          {errorMsg && (
            <div
              role="alert"
              className="p-3.5 rounded-xl border border-[#EF5350]/40 bg-[#C62828]/15 text-[#FFCDD2] text-xs flex items-start gap-2.5"
            >
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-[#EF5350]" />
              <span>{errorMsg}</span>
            </div>
          )}

          <div ref={bottomRef} />
        </div>
      )}

      {/* Sleek Floating Bottom Composer Card (Matching IDE Reference) */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void handleSubmitQuery();
        }}
        className="px-4 pb-4 pt-2 bg-[#0E1015] shrink-0"
      >
        <div className="rounded-2xl border border-[#282E3A] bg-[#14171F] focus-within:border-[#4B5563] transition shadow-lg">
          <textarea
            rows={2}
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void handleSubmitQuery();
              }
            }}
            placeholder="Ask anything about your substations or OEM manuals..."
            aria-label="Ask equipment manual question"
            className="w-full resize-none bg-transparent text-[#F3F4F6] placeholder:text-[#6E7681] px-4 pt-3.5 pb-2 text-[13.5px] leading-relaxed focus:outline-none"
          />

          <div className="px-3 pb-2.5 pt-1 flex items-center justify-between gap-2">
            {/* Left Compact Asset Context Selector Pill */}
            <div className="flex items-center gap-1.5">
              <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border border-[#252A36] bg-[#1B1F2A] text-[11px] text-[#9CA3AF]">
                <Wrench className="w-3 h-3 text-[#93C5FD]" />
                <span>Asset:</span>
                <input
                  type="number"
                  min={1}
                  placeholder="Optional"
                  aria-label="Asset Context ID"
                  value={assetInput}
                  onChange={(e) => {
                    setAssetInput(e.target.value);
                    const val = Number(e.target.value);
                    onAssetIdChange?.(val > 0 ? val : undefined);
                  }}
                  className="w-16 bg-transparent text-white placeholder:text-[#6E7681] text-[11px] focus:outline-none [appearance:textfield] [&::-webkit-outer-spin-button]:appearance-none [&::-webkit-inner-spin-button]:appearance-none"
                />
              </div>
            </div>

            {/* Right Status & Send Button */}
            <div className="flex items-center gap-2.5">
              <span className="hidden sm:inline-flex items-center gap-1 text-[11px] text-[#6E7681]">
                <Sparkles className="w-3 h-3 text-[#93C5FD]" />
                <span>Grounded · RAG</span>
              </span>
              <button
                type="submit"
                disabled={!canSend}
                aria-label="Send query"
                className={`p-2 rounded-xl transition ${
                  canSend
                    ? "bg-[#2563EB] hover:bg-[#3B82F6] text-white shadow-sm cursor-pointer"
                    : "bg-[#1B1F2A] text-[#6E7681] border border-[#252A36] cursor-not-allowed"
                }`}
              >
                <Send className="w-4 h-4" />
              </button>
            </div>
          </div>
        </div>
      </form>
    </div>
  );
}
