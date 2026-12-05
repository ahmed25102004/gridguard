"use client";

import React, { createContext, useContext, useState, useEffect } from "react";

export type NavTab = "inventory" | "gis" | "scada" | "manuals" | "audit";

interface DashboardContextType {
  sidebarOpen: boolean;
  toggleSidebar: () => void;
  setSidebarOpen: (open: boolean) => void;
  theme: "dark" | "light";
  toggleTheme: () => void;
  activeTab: NavTab;
  setActiveTab: (tab: NavTab) => void;
  searchQuery: string;
  setSearchQuery: (q: string) => void;
  assistantOpen: boolean;
  setAssistantOpen: (open: boolean) => void;
  toggleAssistant: () => void;
  assistantAssetId: number | undefined;
  setAssistantAssetId: (id: number | undefined) => void;
  assistantContextLabel: string | null;
  assistantContextQuery: string | null;
  setAssistantContext: (label: string | null, contextQuery: string | null) => void;
  pendingAssistantQuery: string | null;
  setPendingAssistantQuery: (q: string | null) => void;
  openAssistantWithContext: (opts: {
    label: string;
    contextQuery: string;
    autoAskQuery?: string;
    assetId?: number;
  }) => void;
  clearAssistantContext: () => void;
}

const DashboardContext = createContext<DashboardContextType | undefined>(undefined);

export function DashboardProvider({ children }: { children: React.ReactNode }) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [theme, setTheme] = useState<"dark" | "light">("light");
  const [activeTab, setActiveTab] = useState<NavTab>("inventory");
  const [searchQuery, setSearchQuery] = useState("");
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [assistantAssetId, setAssistantAssetId] = useState<number | undefined>(
    undefined
  );
  const [assistantContextLabel, setAssistantContextLabel] = useState<string | null>(null);
  const [assistantContextQuery, setAssistantContextQuery] = useState<string | null>(null);
  const [pendingAssistantQuery, setPendingAssistantQuery] = useState<string | null>(null);

  const openAssistantWithContext = ({
    label,
    contextQuery,
    autoAskQuery,
    assetId,
  }: {
    label: string;
    contextQuery: string;
    autoAskQuery?: string;
    assetId?: number;
  }) => {
    setAssistantContextLabel(label);
    setAssistantContextQuery(contextQuery);
    if (assetId !== undefined) setAssistantAssetId(assetId);
    if (autoAskQuery) setPendingAssistantQuery(autoAskQuery);
    setAssistantOpen(true);
  };

  const clearAssistantContext = () => {
    setAssistantContextLabel(null);
    setAssistantContextQuery(null);
  };

  const setAssistantContext = (
    label: string | null,
    contextQuery: string | null
  ) => {
    setAssistantContextLabel(label);
    setAssistantContextQuery(contextQuery);
  };

  // Unified SmartGrid Light/Electric-Blue canvas + auto-collapse sidebar under 1024px
  useEffect(() => {
    setTheme("light");
    localStorage.setItem("gridguard_theme", "light");
    document.documentElement.classList.remove("dark");
    if (typeof window !== "undefined" && window.innerWidth >= 1024) {
      setSidebarOpen(true);
    }
  }, []);

  const toggleSidebar = () => setSidebarOpen((prev) => !prev);
  const toggleAssistant = () => setAssistantOpen((prev) => !prev);

  const toggleTheme = () => {
    setTheme("light");
    document.documentElement.classList.remove("dark");
  };

  // Keyboard shortcut listener for Ctrl+K / Cmd+K
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault();
        const searchInput = document.getElementById("global-search-input");
        if (searchInput) {
          searchInput.focus();
        }
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  return (
    <DashboardContext.Provider
      value={{
        sidebarOpen,
        toggleSidebar,
        setSidebarOpen,
        theme,
        toggleTheme,
        activeTab,
        setActiveTab,
        searchQuery,
        setSearchQuery,
        assistantOpen,
        setAssistantOpen,
        toggleAssistant,
        assistantAssetId,
        setAssistantAssetId,
        assistantContextLabel,
        assistantContextQuery,
        setAssistantContext,
        pendingAssistantQuery,
        setPendingAssistantQuery,
        openAssistantWithContext,
        clearAssistantContext,
      }}
    >
      {children}
    </DashboardContext.Provider>
  );
}

export function useDashboard() {
  const context = useContext(DashboardContext);
  if (!context) {
    throw new Error("useDashboard must be used within a DashboardProvider");
  }
  return context;
}
