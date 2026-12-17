"use client";

import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { getAccessToken } from "../../lib/api/client";
import {
  acknowledgeLiveAlert,
  fetchLiveAlerts,
  LiveAlertPayload,
  subscribeAlertWebSocket,
} from "../../lib/api/telemetry";

export type NavTab =
  | "overview"
  | "substations"
  | "inventory"
  | "work-orders"
  | "audit"
  | "qa-logs"
  | "gis"
  | "scada"
  | "manuals";

interface DashboardContextType {
  sidebarOpen: boolean;
  toggleSidebar: () => void;
  setSidebarOpen: (open: boolean) => void;
  theme: "dark" | "light";
  toggleTheme: () => void;
  activeTab: NavTab;
  setActiveTab: (tab: NavTab) => void;
  selectedSubstationId: number | undefined;
  setSelectedSubstationId: (id: number | undefined) => void;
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
  workOrderCreateNonce: number;
  workOrderPreselectEquipmentId: string | null;
  requestCreateWorkOrder: (equipmentId?: string) => void;
  clearWorkOrderRequest: () => void;
  activeWorkOrderTitle: string | null;
  setActiveWorkOrderTitle: (title: string | null) => void;
  workOrderNoteDraft: { nonce: number; text: string } | null;
  insertNoteIntoWorkOrder: (text: string) => void;
  wsConnected: boolean;
  liveAlerts: LiveAlertPayload[];
  activeLiveAlerts: LiveAlertPayload[];
  toastAlerts: LiveAlertPayload[];
  acknowledgeLiveAlertItem: (alert: LiveAlertPayload) => Promise<void>;
  dismissToastAlert: (alertKey: string) => void;
  refreshLiveAlerts: () => Promise<void>;
  focusGisAssetCode: string | null;
  focusAssetOnGisMap: (assetCode: string) => void;
  clearFocusGisAsset: () => void;
}

export function getLiveAlertKey(alert: LiveAlertPayload): string {
  return (
    alert.alert_uid ||
    (alert.alert_id !== undefined && alert.alert_id !== null
      ? String(alert.alert_id)
      : alert.event_id)
  );
}

const DashboardContext = createContext<DashboardContextType | undefined>(undefined);

const VALID_TABS: ReadonlySet<NavTab> = new Set<NavTab>([
  "overview",
  "substations",
  "inventory",
  "work-orders",
  "audit",
  "qa-logs",
  "gis",
  "scada",
  "manuals",
]);

export function DashboardProvider({ children }: { children: React.ReactNode }) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [theme, setTheme] = useState<"dark" | "light">("light");
  const [activeTab, setActiveTabState] = useState<NavTab>("overview");
  const [selectedSubstationId, setSelectedSubstationIdState] = useState<
    number | undefined
  >(undefined);
  const [urlHydrated, setUrlHydrated] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [assistantAssetId, setAssistantAssetId] = useState<number | undefined>(
    undefined
  );
  const [assistantContextLabel, setAssistantContextLabel] = useState<string | null>(null);
  const [assistantContextQuery, setAssistantContextQuery] = useState<string | null>(null);
  const [pendingAssistantQuery, setPendingAssistantQuery] = useState<string | null>(null);
  const [workOrderCreateNonce, setWorkOrderCreateNonce] = useState(0);
  const [workOrderPreselectEquipmentId, setWorkOrderPreselectEquipmentId] = useState<
    string | null
  >(null);
  const [activeWorkOrderTitle, setActiveWorkOrderTitle] = useState<string | null>(
    null
  );
  const [workOrderNoteDraft, setWorkOrderNoteDraft] = useState<{
    nonce: number;
    text: string;
  } | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [liveAlerts, setLiveAlerts] = useState<LiveAlertPayload[]>([]);
  const [toastAlerts, setToastAlerts] = useState<LiveAlertPayload[]>([]);
  const [focusGisAssetCode, setFocusGisAssetCode] = useState<string | null>(null);

  const focusAssetOnGisMap = (assetCode: string) => {
    const clean = assetCode.trim();
    if (!clean) return;
    setFocusGisAssetCode(clean);
    setActiveTabState("gis");
  };

  const clearFocusGisAsset = () => {
    setFocusGisAssetCode(null);
  };

  const refreshLiveAlerts = useCallback(async () => {
    if (typeof window === "undefined" || !getAccessToken()) return;
    try {
      const items = await fetchLiveAlerts({
        include_acknowledged: false,
        limit: 50,
      });
      if (Array.isArray(items)) {
        setLiveAlerts(items);
      }
    } catch {
      // Ignore offline/unmocked fetch errors cleanly
    }
  }, []);

  const dismissToastAlert = useCallback((key: string) => {
    setToastAlerts((prev) => prev.filter((a) => getLiveAlertKey(a) !== key));
  }, []);

  const acknowledgeLiveAlertItem = useCallback(
    async (alert: LiveAlertPayload) => {
      const key = getLiveAlertKey(alert);
      setLiveAlerts((prev) =>
        prev.map((a) =>
          getLiveAlertKey(a) === key
            ? { ...a, acknowledged: true, status: "ACKNOWLEDGED" }
            : a
        )
      );
      dismissToastAlert(key);
      if (alert.alert_uid || (alert.alert_id !== undefined && alert.alert_id !== null)) {
        await acknowledgeLiveAlert(alert.alert_uid || alert.alert_id!);
      }
    },
    [dismissToastAlert]
  );

  useEffect(() => {
    if (typeof window === "undefined") return;
    const path = window.location.pathname;
    if (path === "/login" || path === "/signup") return;
    if (!getAccessToken()) return;

    void refreshLiveAlerts();

    const unsubscribe = subscribeAlertWebSocket(
      (incoming) => {
        const key = getLiveAlertKey(incoming);
        if (incoming.event_type === "ALERT_ACKNOWLEDGED" || incoming.acknowledged) {
          setLiveAlerts((prev) =>
            prev.map((a) =>
              getLiveAlertKey(a) === key
                ? { ...a, acknowledged: true, status: "ACKNOWLEDGED" }
                : a
            )
          );
          setToastAlerts((prev) => prev.filter((a) => getLiveAlertKey(a) !== key));
          return;
        }

        setLiveAlerts((prev) => {
          const rest = prev.filter((a) => getLiveAlertKey(a) !== key);
          return [incoming, ...rest].slice(0, 100);
        });

        setToastAlerts((prev) => {
          const rest = prev.filter((a) => getLiveAlertKey(a) !== key);
          return [incoming, ...rest].slice(0, 4);
        });

        // Non-critical notifications auto-dismiss after 8s; CRITICAL stays pinned until closed/acked
        if (incoming.severity !== "CRITICAL") {
          setTimeout(() => {
            setToastAlerts((prev) => prev.filter((a) => getLiveAlertKey(a) !== key));
          }, 8000);
        }
      },
      setWsConnected
    );

    return () => {
      unsubscribe();
    };
  }, [refreshLiveAlerts]);

  const activeLiveAlerts = useMemo(
    () =>
      liveAlerts.filter(
        (a) =>
          !a.acknowledged &&
          a.status !== "ACKNOWLEDGED" &&
          (selectedSubstationId === undefined ||
            a.substation_id === undefined ||
            a.substation_id === null ||
            a.substation_id === selectedSubstationId)
      ),
    [liveAlerts, selectedSubstationId]
  );

  const setActiveTab = (tab: NavTab) => {
    setActiveTabState(tab);
  };

  const setSelectedSubstationId = (id: number | undefined) => {
    setSelectedSubstationIdState(id);
  };

  const insertNoteIntoWorkOrder = (text: string) => {
    const clean = text.trim();
    if (!clean) return;
    setWorkOrderNoteDraft({ nonce: Date.now(), text: clean });
    setAssistantOpen(false);
  };

  const requestCreateWorkOrder = (equipmentId?: string) => {
    setWorkOrderPreselectEquipmentId(equipmentId ?? null);
    setWorkOrderCreateNonce((n) => n + 1);
    setActiveTab("work-orders");
  };

  const clearWorkOrderRequest = () => {
    setWorkOrderPreselectEquipmentId(null);
  };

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

  useEffect(() => {
    setTheme("light");
    localStorage.setItem("gridguard_theme", "light");
    document.documentElement.classList.remove("dark");
    if (typeof window !== "undefined") {
      if (window.innerWidth >= 1024) {
        setSidebarOpen(true);
      }
      const applyFromUrl = () => {
        const params = new URLSearchParams(window.location.search);
        const tabParam = params.get("tab") as NavTab | null;
        if (tabParam && VALID_TABS.has(tabParam)) {
          setActiveTabState(tabParam);
        }
        const subParam = params.get("substation");
        if (subParam && /^\d+$/.test(subParam)) {
          setSelectedSubstationIdState(Number(subParam));
        }
      };
      applyFromUrl();
      setUrlHydrated(true);
      window.addEventListener("popstate", applyFromUrl);
      return () => window.removeEventListener("popstate", applyFromUrl);
    }
    setUrlHydrated(true);
  }, []);

  useEffect(() => {
    if (!urlHydrated || typeof window === "undefined") return;
    if (
      window.location.pathname !== "/assets" &&
      window.location.pathname !== "/dashboard"
    ) {
      return;
    }
    const params = new URLSearchParams(window.location.search);
    if (activeTab && activeTab !== "overview") {
      params.set("tab", activeTab);
    } else {
      params.delete("tab");
    }
    if (selectedSubstationId !== undefined) {
      params.set("substation", String(selectedSubstationId));
    } else {
      params.delete("substation");
    }
    const qs = params.toString();
    const nextUrl = `${window.location.pathname}${qs ? `?${qs}` : ""}`;
    const currentUrl = `${window.location.pathname}${window.location.search}`;
    if (nextUrl !== currentUrl) {
      window.history.replaceState(null, "", nextUrl);
    }
  }, [activeTab, selectedSubstationId, urlHydrated]);

  const toggleSidebar = () => setSidebarOpen((prev) => !prev);
  const toggleAssistant = () => setAssistantOpen((prev) => !prev);

  const toggleTheme = () => {
    setTheme("light");
    document.documentElement.classList.remove("dark");
  };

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
        selectedSubstationId,
        setSelectedSubstationId,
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
        workOrderCreateNonce,
        workOrderPreselectEquipmentId,
        requestCreateWorkOrder,
        clearWorkOrderRequest,
        activeWorkOrderTitle,
        setActiveWorkOrderTitle,
        workOrderNoteDraft,
        insertNoteIntoWorkOrder,
        wsConnected,
        liveAlerts,
        activeLiveAlerts,
        toastAlerts,
        acknowledgeLiveAlertItem,
        dismissToastAlert,
        refreshLiveAlerts,
        focusGisAssetCode,
        focusAssetOnGisMap,
        clearFocusGisAsset,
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
