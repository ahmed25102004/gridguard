"use client";

import React, { useState } from "react";
import { ShieldAlert, Sparkles } from "lucide-react";
import { useDashboard } from "../layout/DashboardContext";
import { ChatWindow } from "./ChatWindow";

export function AssistantDrawer() {
  const {
    theme,
    assistantOpen,
    setAssistantOpen,
    toggleAssistant,
    assistantAssetId,
    setAssistantAssetId,
    assistantContextLabel,
    assistantContextQuery,
    pendingAssistantQuery,
    setPendingAssistantQuery,
    clearAssistantContext,
    activeWorkOrderTitle,
    insertNoteIntoWorkOrder,
  } = useDashboard();

  const [expanded, setExpanded] = useState(false);

  return (
    <>
      {/* Mobile-only Floating Action Button */}
      {!assistantOpen && (
        <button
          type="button"
          onClick={toggleAssistant}
          data-testid="open-assistant-drawer-btn"
          aria-label="Open AI Maintenance Assistant"
          className="md:hidden fixed bottom-5 right-5 z-40 flex items-center gap-2 px-4 py-3 rounded-2xl bg-[#14171F] hover:bg-[#1C202B] border border-[#2A303C] text-white text-xs font-semibold shadow-xl transition cursor-pointer"
        >
          <Sparkles className="w-4 h-4 text-[#93C5FD]" />
          <span>AI Assistant</span>
        </button>
      )}

      {/* Subtle Dimmed Backdrop */}
      {assistantOpen && (
        <div
          onClick={() => setAssistantOpen(false)}
          className="fixed inset-0 z-40 bg-black/50 backdrop-blur-[2px] transition-opacity"
        />
      )}

      {/* Spacious Dark IDE-Style Copilot Panel */}
      <aside
        aria-label="AI Maintenance Assistant Drawer"
        data-testid="assistant-drawer"
        className={`fixed inset-y-0 right-0 z-50 w-full ${
          expanded
            ? "sm:w-[760px] md:w-[880px] lg:w-[960px] max-w-[96vw]"
            : "sm:w-[520px] md:w-[580px] max-w-[95vw]"
        } sm:inset-y-3 sm:rounded-2xl overflow-hidden border border-[#252A36] bg-[#0E1015] text-[#E5E7EB] shadow-[0_24px_64px_rgba(0,0,0,0.72)] flex flex-col transition-all duration-300 ease-in-out ${
          assistantOpen ? "sm:right-3 translate-x-0" : "sm:right-0 translate-x-full pointer-events-none"
        }`}
      >
        {/* Permanent Engineering Safety & Advisory Disclaimer */}
        <div
          role="note"
          data-testid="rag-safety-disclaimer"
          className="px-3.5 py-2 bg-amber-950/70 border-b border-amber-700/50 text-amber-200 text-[11px] flex items-center gap-2 shrink-0"
        >
          <ShieldAlert className="w-3.5 h-3.5 text-amber-400 shrink-0" />
          <span>
            <strong>Advisory Only:</strong> Verify against official OEM manuals &amp; station SOPs before field action.{" "}
            <span className="text-amber-300/90">(إجابات استرشادية — ارجع للكتيب الرسمي قبل أي إجراء)</span>
          </span>
        </div>

        <div className="flex-1 min-h-0">
          <ChatWindow
            theme={theme}
            isOpen={assistantOpen}
            isExpanded={expanded}
            onToggleExpand={() => setExpanded((prev) => !prev)}
            onClose={() => setAssistantOpen(false)}
            assetId={assistantAssetId}
            onAssetIdChange={setAssistantAssetId}
            contextLabel={assistantContextLabel}
            contextQuery={assistantContextQuery}
            pendingQuery={pendingAssistantQuery}
            onPendingQueryConsumed={() => setPendingAssistantQuery(null)}
            onClearContext={clearAssistantContext}
            activeWorkOrderTitle={activeWorkOrderTitle}
            onInsertToWorkOrder={insertNoteIntoWorkOrder}
          />
        </div>
      </aside>
    </>
  );
}
