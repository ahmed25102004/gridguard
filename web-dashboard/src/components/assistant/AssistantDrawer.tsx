"use client";

import React from "react";
import { Bot, Sparkles, X } from "lucide-react";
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
  } = useDashboard();

  return (
    <>
      {/* Mobile-only Floating Action Button (Desktop uses single clean Header AI Copilot button) */}
      {!assistantOpen && (
        <button
          type="button"
          onClick={toggleAssistant}
          data-testid="open-assistant-drawer-btn"
          aria-label="Open AI Maintenance Assistant"
          className="md:hidden fixed bottom-5 right-5 z-40 flex items-center gap-2 px-4 py-3 rounded-2xl bg-[#101720] hover:bg-[#1E2631] border border-[#263240] text-white text-xs font-bold shadow-xl transition cursor-pointer"
        >
          <Sparkles className="w-4 h-4 text-[#64B5F6]" />
          <span>AI Copilot</span>
        </button>
      )}

      {/* Dimmed Backdrop separating drawer cleanly from light dashboard */}
      {assistantOpen && (
        <div
          onClick={() => setAssistantOpen(false)}
          className="fixed inset-0 z-40 bg-[#0D1B2A]/45 backdrop-blur-[2px] transition-opacity"
        />
      )}

      {/* Slide-out Right Sidebar Drawer — Matching Mobile Work Orders Dark Screenshots (3-5) */}
      <aside
        aria-label="AI Maintenance Assistant Drawer"
        data-testid="assistant-drawer"
        className={`fixed inset-y-0 right-0 z-50 w-full sm:w-[430px] md:w-[460px] border-l border-[#263240] bg-[#0B1117] text-white shadow-[-12px_0_40px_rgba(9,18,30,0.45)] flex flex-col transition-transform duration-300 ease-in-out ${
          assistantOpen ? "translate-x-0" : "translate-x-full pointer-events-none"
        }`}
      >
        {/* Sky Electric Blue Top Banner Matching Mobile Screenshots 3-5 */}
        <div className="px-5 py-4 bg-[#64B5F6] text-[#0D1B2A] flex items-center justify-between shadow-sm">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-2xl bg-[#0D47A1]/15 flex items-center justify-center text-[#0D1B2A]">
              <Bot className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-sm font-extrabold leading-tight text-[#0D1B2A]">
                GridGuard AI Copilot
              </h2>
              <p className="text-[11px] font-semibold text-[#0D47A1]">
                Grounded OEM Equipment Manual Assistant
              </p>
            </div>
          </div>

          <button
            type="button"
            aria-label="Close AI Assistant"
            onClick={() => setAssistantOpen(false)}
            className="p-2 rounded-xl text-[#0D1B2A] hover:bg-[#0D1B2A]/10 transition cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Embedded Chat Window */}
        <div className="flex-1 min-h-0">
          <ChatWindow
            theme={theme}
            assetId={assistantAssetId}
            onAssetIdChange={setAssistantAssetId}
            contextLabel={assistantContextLabel}
            contextQuery={assistantContextQuery}
            pendingQuery={pendingAssistantQuery}
            onPendingQueryConsumed={() => setPendingAssistantQuery(null)}
            onClearContext={clearAssistantContext}
          />
        </div>
      </aside>
    </>
  );
}
