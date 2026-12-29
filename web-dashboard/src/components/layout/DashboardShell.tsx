"use client";

import React, { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useDashboard, NavTab, getLiveAlertKey } from "./DashboardContext";
import { LiveAlertCard, LiveAlertToastStack } from "../telemetry/LiveAlertToastBanner";

const AssistantDrawer = dynamic(
  () => import("../assistant/AssistantDrawer").then((mod) => mod.AssistantDrawer),
  { ssr: false }
);
import { LiveAlertPayload } from "../../lib/api/telemetry";
import { AuthUser, getCurrentUser, logout } from "../../lib/api/auth";
import { getAccessToken } from "../../lib/api/client";
import { fetchSubstations, SubstationItem } from "../../lib/api/substations";
import {
  Zap,
  Layers,
  MapPin,
  Sparkles,
  BookOpen,
  History,
  ShieldCheck,
  Search,
  ChevronDown,
  Menu,
  X,
  CheckCircle2,
  Home,
  LogOut,
  LogIn,
  Mail,
  Shield,
  Lock,
  LayoutDashboard,
  Radio,
  Wrench,
  MessageSquareText,
  Activity,
  Bell,
  Gauge,
  Database,
  TrendingUp,
} from "lucide-react";

const TAB_LABELS: Record<NavTab, string> = {
  overview: "Overview",
  substations: "Substations",
  inventory: "Assets",
  "work-orders": "Work Orders",
  audit: "Audit Logs",
  "qa-logs": "AI Q&A History",
  gis: "Spatial Radar (GIS)",
  scada: "SCADA Telemetry",
  manuals: "OEM K-Base",
};

export function DashboardShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const isPublicPage =
    pathname === "/" ||
    pathname === "/login" ||
    pathname === "/signup" ||
    pathname === "/register";

  const {
    sidebarOpen,
    toggleSidebar,
    setSidebarOpen,
    activeTab,
    setActiveTab,
    selectedSubstationId,
    setSelectedSubstationId,
    searchQuery,
    setSearchQuery,
    toggleAssistant,
    assistantOpen,
    wsConnected,
    activeLiveAlerts,
    toastAlerts,
    acknowledgeLiveAlertItem,
    dismissToastAlert,
    openAssistantWithContext,
    requestCreateWorkOrder,
  } = useDashboard();

  const [substationMenuOpen, setSubstationMenuOpen] = useState(false);
  const [substations, setSubstations] = useState<SubstationItem[]>([]);
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const [alertsMenuOpen, setAlertsMenuOpen] = useState(false);
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [authChecked, setAuthChecked] = useState(isPublicPage);
  const profileContainerRef = useRef<HTMLDivElement | null>(null);
  const alertsContainerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (isPublicPage) {
      setAuthChecked(true);
      return;
    }
    const token = getAccessToken();
    if (!token) {
      setCurrentUser(null);
      setAuthChecked(false);
      router.replace("/login");
      return;
    }

    let active = true;
    setAuthChecked(true);

    getCurrentUser()
      .then((user) => {
        if (!active) return;
        setCurrentUser(user);
        if (
          user.substation_id != null &&
          user.role !== "Admin" &&
          user.role !== "SuperAdmin"
        ) {
          setSelectedSubstationId(user.substation_id);
        }
      })
      .catch(() => {
        if (active) setCurrentUser(null);
      });

    fetchSubstations()
      .then((subs) => {
        if (active) setSubstations(subs);
      })
      .catch(() => {
        // Leave fallback empty if offline
      });

    return () => {
      active = false;
    };
  }, [isPublicPage, pathname, router]);

  useEffect(() => {
    if (!profileMenuOpen && !alertsMenuOpen) return;
    const handleOutside = (e: MouseEvent) => {
      if (
        profileMenuOpen &&
        profileContainerRef.current &&
        !profileContainerRef.current.contains(e.target as Node)
      ) {
        setProfileMenuOpen(false);
      }
      if (
        alertsMenuOpen &&
        alertsContainerRef.current &&
        !alertsContainerRef.current.contains(e.target as Node)
      ) {
        setAlertsMenuOpen(false);
      }
    };
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setProfileMenuOpen(false);
        setAlertsMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", handleOutside);
    window.addEventListener("keydown", handleEsc);
    return () => {
      window.removeEventListener("mousedown", handleOutside);
      window.removeEventListener("keydown", handleEsc);
    };
  }, [profileMenuOpen, alertsMenuOpen]);

  const canOperateAlerts =
    !currentUser?.role ||
    ["Admin", "SuperAdmin", "Engineer"].includes(currentUser.role);

  const handleAskAssistantForAlert = (alert: LiveAlertPayload) => {
    setAlertsMenuOpen(false);
    const unitLabel = alert.unit ? ` ${alert.unit}` : "";
    openAssistantWithContext({
      label: `${alert.asset_id} (${alert.rule_code})`,
      contextQuery: `${alert.asset_id} ${alert.metric_name} ${alert.title}`,
      autoAskQuery: `Equipment ${alert.asset_id} triggered ${alert.severity} alert "${alert.title}" (${alert.metric_name} reached ${alert.metric_value}${unitLabel}, threshold ${alert.threshold}${unitLabel}). What inspection or mitigation steps do the OEM manuals specify?`,
    });
  };

  const handleWorkOrderForAlert = (assetId: string) => {
    setAlertsMenuOpen(false);
    requestCreateWorkOrder(assetId);
  };

  if (isPublicPage) {
    return <>{children}</>;
  }

  if (!authChecked) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#F3F6FA] text-[#14243A] text-xs font-semibold">
        Verifying authenticated session...
      </div>
    );
  }

  const userInitials = (() => {
    const name = currentUser?.full_name?.trim();
    if (name) {
      const parts = name.split(/\s+/).filter(Boolean);
      if (parts.length >= 2) {
        return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
      }
      return name.slice(0, 2).toUpperCase();
    }
    const emailPrefix = currentUser?.email?.split("@")[0]?.trim();
    if (emailPrefix) return emailPrefix.slice(0, 2).toUpperCase();
    return "GG";
  })();

  const handleSignOut = () => {
    logout();
    setCurrentUser(null);
    setProfileMenuOpen(false);
    router.push("/login");
  };

  const handleNavClick = (id: NavTab) => {
    if (pathname !== "/assets" && pathname !== "/dashboard") {
      router.push("/assets");
    }
    setActiveTab(id);
    if (typeof window !== "undefined" && window.innerWidth < 1024) {
      setSidebarOpen(false);
    }
  };

  const selectedSubObj = substations.find((s) => s.id === selectedSubstationId);
  const isAdmin =
    currentUser?.role === "Admin" || currentUser?.role === "SuperAdmin";
  const isSubstationLocked =
    !isAdmin && currentUser?.substation_id != null;
  const isTechnician = currentUser?.role === "Technician";
  const canUseAssistant =
    !currentUser?.role ||
    ["Admin", "SuperAdmin", "Engineer", "Technician"].includes(currentUser.role);

  const navItems: {
    id: NavTab;
    label: string;
    icon: React.ReactNode;
    group: "operations" | "intelligence";
    adminOnly?: boolean;
    hideForTechnician?: boolean;
  }[] = [
    {
      id: "overview",
      label: isTechnician ? "Dashboard" : "Overview",
      icon: <LayoutDashboard className="w-4 h-4" />,
      group: "operations",
    },
    {
      id: "substations",
      label: "Substations",
      icon: <Radio className="w-4 h-4" />,
      group: "operations",
      hideForTechnician: true,
    },
    {
      id: "inventory",
      label: isTechnician ? "Asset Details" : "Assets",
      icon: <Layers className="w-4 h-4" />,
      group: "operations",
    },
    {
      id: "work-orders",
      label: isTechnician ? "My Work Orders" : "Work Orders",
      icon: <Wrench className="w-4 h-4" />,
      group: "operations",
    },
    {
      id: "gis",
      label: "Spatial Radar (GIS)",
      icon: <MapPin className="w-4 h-4" />,
      group: "operations",
      hideForTechnician: true,
    },
    {
      id: "scada",
      label: "SCADA Telemetry",
      icon: <Activity className="w-4 h-4" />,
      group: "operations",
    },
    {
      id: "audit",
      label: "Audit Logs",
      icon: <History className="w-4 h-4" />,
      group: "intelligence",
      adminOnly: true,
      hideForTechnician: true,
    },
    {
      id: "qa-logs",
      label: "AI Q&A History",
      icon: <MessageSquareText className="w-4 h-4" />,
      group: "intelligence",
    },
    {
      id: "manuals",
      label: "OEM K-Base",
      icon: <BookOpen className="w-4 h-4" />,
      group: "intelligence",
      hideForTechnician: true,
    },
  ];

  const visibleItems = navItems.filter(
    (item) => (!item.adminOnly || isAdmin) && !(item.hideForTechnician && isTechnician)
  );

  return (
    <div className="min-h-screen flex w-full bg-[#F3F6FA] text-[#14243A]">
      {sidebarOpen && (
        <div
          onClick={toggleSidebar}
          className="fixed inset-0 z-30 bg-[#14243A]/40 backdrop-blur-[1px] lg:hidden"
        />
      )}

      {/* Left Operations Navigation Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 h-full flex flex-col shrink-0 transition-all duration-300 ease-in-out border-r border-[#DCE3EC] bg-white shadow-sm ${
          sidebarOpen
            ? "w-72 translate-x-0"
            : "-translate-x-full lg:translate-x-0 lg:w-0 lg:border-transparent lg:overflow-hidden"
        }`}
      >
        <div className="flex-1 min-h-0 p-4 space-y-4 overflow-y-auto w-72">
          {/* Brand Header */}
          <div className="flex items-center justify-between px-1 pt-0.5">
            <Link href="/" className="flex items-center gap-2.5 group">
              <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-[#123D78] to-[#1769C2] flex items-center justify-center text-white shadow-sm shrink-0">
                <Zap className="w-4 h-4 fill-white text-white" />
              </div>
              <div>
                <div className="flex items-center gap-1.5">
                  <span className="font-extrabold tracking-tight text-sm text-[#14243A]">
                    GridGuard
                  </span>
                  <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#E8F1FB] text-[#123D78]">
                    {currentUser?.role || "Console"}
                  </span>
                </div>
                <p className="text-[11px] text-[#526174] font-medium">
                  ← Platform Home
                </p>
              </div>
            </Link>

            <button
              onClick={toggleSidebar}
              aria-label="Close sidebar"
              className="lg:hidden p-1.5 rounded-xl text-[#526174] hover:text-[#14243A] hover:bg-[#F3F6FA]"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {/* Live Tenant/Substation Scope Selector */}
          <div className="relative">
            <button
              type="button"
              disabled={isSubstationLocked}
              onClick={() => {
                if (!isSubstationLocked) {
                  setSubstationMenuOpen(!substationMenuOpen);
                }
              }}
              className={`w-full p-3 rounded-2xl border border-[#DCE3EC] bg-[#F8FAFC] flex items-center justify-between transition text-left ${
                isSubstationLocked
                  ? "opacity-90 cursor-default"
                  : "hover:border-[#1769C2] cursor-pointer"
              }`}
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <div className="w-8 h-8 rounded-xl bg-[#E8F1FB] text-[#123D78] font-extrabold text-xs flex items-center justify-center font-mono shrink-0">
                  {selectedSubObj ? selectedSubObj.code.slice(-2) : "ALL"}
                </div>
                <div className="truncate">
                  <h4 className="text-xs font-bold truncate text-[#14243A]">
                    {selectedSubObj
                      ? `${selectedSubObj.name} (${selectedSubObj.voltage_level_kv}kV)`
                      : "All Permitted Substations"}
                  </h4>
                  <p className="text-[10px] text-[#526174] font-mono">
                    {isSubstationLocked
                      ? "Assigned Zone · Scoped"
                      : `${substations.length} Active Zone${substations.length === 1 ? "" : "s"}`}
                  </p>
                </div>
              </div>
              {isSubstationLocked ? (
                <Lock className="w-3.5 h-3.5 text-[#1769C2] shrink-0" />
              ) : (
                <ChevronDown
                  className={`w-4 h-4 text-[#526174] shrink-0 transition-transform ${
                    substationMenuOpen ? "rotate-180" : ""
                  }`}
                />
              )}
            </button>

            {substationMenuOpen && !isSubstationLocked && (
              <div className="absolute top-full left-0 right-0 mt-1.5 p-1.5 rounded-2xl border border-[#DCE3EC] bg-white shadow-xl z-50 text-xs space-y-1">
                <button
                  type="button"
                  onClick={() => {
                    setSelectedSubstationId(undefined);
                    setSubstationMenuOpen(false);
                  }}
                  className={`w-full px-3 py-2 text-left rounded-xl transition font-semibold flex items-center justify-between cursor-pointer ${
                    selectedSubstationId === undefined
                      ? "bg-[#123D78] text-white"
                      : "text-[#14243A] hover:bg-[#F3F6FA]"
                  }`}
                >
                  <span>All Permitted Substations</span>
                  <span className="font-mono text-[10px]">ALL</span>
                </button>
                {substations.map((sub) => (
                  <button
                    key={sub.id}
                    type="button"
                    onClick={() => {
                      setSelectedSubstationId(sub.id);
                      setSubstationMenuOpen(false);
                    }}
                    className={`w-full px-3 py-2 text-left rounded-xl transition font-semibold flex items-center justify-between cursor-pointer ${
                      selectedSubstationId === sub.id
                        ? "bg-[#123D78] text-white"
                        : "text-[#14243A] hover:bg-[#F3F6FA]"
                    }`}
                  >
                    <span className="truncate">{sub.name}</span>
                    <span className="font-mono text-[10px] ml-2 shrink-0">
                      {sub.voltage_level_kv}kV
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Admin Navigation Sections */}
          <nav className="space-y-4 text-xs font-semibold">
            <div className="space-y-1.5">
              <span className="px-1 text-[10px] font-bold tracking-wider uppercase text-[#526174]">
                Grid Operations
              </span>
              {visibleItems
                .filter((i) => i.group === "operations")
                .map((item) => {
                  const isActive =
                    pathname !== "/map" &&
                    pathname !== "/ai-observability" &&
                    pathname !== "/data-onboarding" &&
                    pathname !== "/drift-monitoring" &&
                    activeTab === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => handleNavClick(item.id)}
                      className={`w-full flex items-center gap-2.5 p-2.5 rounded-2xl border transition text-left cursor-pointer ${
                        isActive
                          ? "bg-[#E8F1FB] border-[#1769C2] text-[#123D78] shadow-sm"
                          : "bg-white border-[#DCE3EC] text-[#14243A] hover:border-[#1769C2]/50 hover:bg-[#F8FAFC]"
                      }`}
                    >
                      <div
                        className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 ${
                          isActive
                            ? "bg-[#123D78] text-white"
                            : "bg-[#F3F6FA] text-[#1769C2]"
                        }`}
                      >
                        {item.icon}
                      </div>
                      <span className="text-xs font-bold truncate">{item.label}</span>
                    </button>
                  );
                })}
              <Link
                href="/map"
                className={`w-full flex items-center gap-2.5 p-2.5 rounded-2xl border transition text-left ${
                  pathname === "/map"
                    ? "bg-[#E8F1FB] border-[#1769C2] text-[#123D78] shadow-sm"
                    : "bg-white border-[#DCE3EC] text-[#14243A] hover:border-[#1769C2]/50 hover:bg-[#F8FAFC]"
                }`}
              >
                <div
                  className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 ${
                    pathname === "/map"
                      ? "bg-[#123D78] text-white"
                      : "bg-[#F3F6FA] text-[#1769C2]"
                  }`}
                >
                  <MapPin className="w-4 h-4" />
                </div>
                <span className="text-xs font-bold truncate">
                  Territory GIS Map
                </span>
              </Link>
            </div>

            <div className="space-y-1.5">
              <span className="px-1 text-[10px] font-bold tracking-wider uppercase text-[#526174]">
                {isAdmin ? "Governance & AI" : "Knowledge & AI"}
              </span>
              {visibleItems
                .filter((i) => i.group === "intelligence")
                .map((item) => {
                  const isActive =
                    pathname !== "/map" &&
                    pathname !== "/ai-observability" &&
                    pathname !== "/data-onboarding" &&
                    pathname !== "/drift-monitoring" &&
                    activeTab === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => handleNavClick(item.id)}
                      className={`w-full flex items-center gap-2.5 p-2.5 rounded-2xl border transition text-left cursor-pointer ${
                        isActive
                          ? "bg-[#E8F1FB] border-[#1769C2] text-[#123D78] shadow-sm"
                          : "bg-white border-[#DCE3EC] text-[#14243A] hover:border-[#1769C2]/50 hover:bg-[#F8FAFC]"
                      }`}
                    >
                      <div
                        className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 ${
                          isActive
                            ? "bg-[#123D78] text-white"
                            : "bg-[#F3F6FA] text-[#1769C2]"
                        }`}
                      >
                        {item.icon}
                      </div>
                      <span className="text-xs font-bold truncate">{item.label}</span>
                    </button>
                  );
                })}

              {!isTechnician && (
                <Link
                  href="/data-onboarding"
                  className={`w-full flex items-center gap-2.5 p-2.5 rounded-2xl border transition text-left ${
                    pathname === "/data-onboarding"
                      ? "bg-[#E8F1FB] border-[#1769C2] text-[#123D78] shadow-sm"
                      : "bg-white border-[#DCE3EC] text-[#14243A] hover:border-[#1769C2]/50 hover:bg-[#F8FAFC]"
                  }`}
                >
                  <div
                    className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 ${
                      pathname === "/data-onboarding"
                        ? "bg-[#123D78] text-white"
                        : "bg-[#F3F6FA] text-[#1769C2]"
                    }`}
                  >
                    <Database className="w-4 h-4" />
                  </div>
                  <span className="text-xs font-bold truncate">
                    Station Data Import
                  </span>
                </Link>
              )}

              {canUseAssistant && (
                <Link
                  href="/ai-observability"
                  className={`w-full flex items-center gap-2.5 p-2.5 rounded-2xl border transition text-left ${
                    pathname === "/ai-observability"
                      ? "bg-[#E8F1FB] border-[#1769C2] text-[#123D78] shadow-sm"
                      : "bg-white border-[#DCE3EC] text-[#14243A] hover:border-[#1769C2]/50 hover:bg-[#F8FAFC]"
                  }`}
                >
                  <div
                    className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 ${
                      pathname === "/ai-observability"
                        ? "bg-[#123D78] text-white"
                        : "bg-[#F3F6FA] text-[#1769C2]"
                    }`}
                  >
                    <Gauge className="w-4 h-4" />
                  </div>
                  <span className="text-xs font-bold truncate">
                    AI Observability
                  </span>
                </Link>
              )}

              {!isTechnician && (
                <Link
                  href="/drift-monitoring"
                  className={`w-full flex items-center gap-2.5 p-2.5 rounded-2xl border transition text-left ${
                    pathname === "/drift-monitoring"
                      ? "bg-[#E8F1FB] border-[#1769C2] text-[#123D78] shadow-sm"
                      : "bg-white border-[#DCE3EC] text-[#14243A] hover:border-[#1769C2]/50 hover:bg-[#F8FAFC]"
                  }`}
                >
                  <div
                    className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 ${
                      pathname === "/drift-monitoring"
                        ? "bg-[#123D78] text-white"
                        : "bg-[#F3F6FA] text-[#1769C2]"
                    }`}
                  >
                    <TrendingUp className="w-4 h-4" />
                  </div>
                  <span className="text-xs font-bold truncate">
                    Data Drift Monitor
                  </span>
                </Link>
              )}

              {canUseAssistant && (
                <button
                  type="button"
                  onClick={() => {
                    toggleAssistant();
                    if (typeof window !== "undefined" && window.innerWidth < 1024) {
                      setSidebarOpen(false);
                    }
                  }}
                  className="w-full flex items-center gap-2.5 p-2.5 rounded-2xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] hover:bg-[#F8FAFC] text-[#14243A] transition text-left cursor-pointer"
                >
                  <div className="w-8 h-8 rounded-xl flex items-center justify-center shrink-0 bg-[#14243A] text-[#93C5FD]">
                    <Sparkles className="w-4 h-4" />
                  </div>
                  <span className="text-xs font-bold truncate">AI Assistant</span>
                </button>
              )}
            </div>
          </nav>
        </div>

        {/* Bottom Platform Security Status Card */}
        <div className="shrink-0 p-4 border-t border-[#E5EBF3] bg-[#F8FAFC] w-72">
          <div className="p-3 rounded-2xl border border-[#DCE3EC] bg-white space-y-1.5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-bold text-xs text-[#14243A]">
                <ShieldCheck className="w-4 h-4 text-[#1769C2]" />
                <span>RBAC &amp; Tenant Scope</span>
              </div>
              <CheckCircle2 className="w-4 h-4 text-[#15803D]" />
            </div>
            <p className="text-[11px] text-[#526174] leading-snug">
              {isAdmin
                ? "Admin cross-substation access & immutable auditing active."
                : "JWT session & substation isolation active."}
            </p>
          </div>
        </div>
      </aside>

      {/* Main Workspace */}
      <div
        className={`flex-1 flex flex-col min-w-0 transition-all duration-300 ease-in-out ${
          sidebarOpen ? "lg:pl-72" : "pl-0"
        }`}
      >
        <header className="sticky top-0 z-20 h-16 px-4 lg:px-7 flex items-center justify-between gap-3 bg-[#123D78] text-white shadow-sm">
          <div className="flex items-center gap-2.5 shrink-0">
            <button
              type="button"
              onClick={toggleSidebar}
              aria-label={sidebarOpen ? "Hide sidebar" : "Show sidebar"}
              className="p-2 rounded-xl border border-white/20 bg-white/10 text-white hover:bg-white/20 transition cursor-pointer"
              title={sidebarOpen ? "Hide sidebar" : "Show sidebar"}
            >
              <Menu className="w-4 h-4" />
            </button>

            <Link
              href="/"
              title="Back to Platform Home Page"
              className="p-2 rounded-xl border border-white/20 bg-white/10 text-white hover:bg-white/20 transition"
            >
              <Home className="w-4 h-4" />
            </Link>

            <div className="hidden sm:flex items-center gap-2">
              <span className="text-sm font-bold tracking-tight text-white whitespace-nowrap">
                {TAB_LABELS[activeTab]}
              </span>
            </div>
          </div>

          <div className="relative max-w-md w-full flex-1">
            <Search className="w-4 h-4 text-[#526174] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              id="global-search-input"
              type="text"
              placeholder="Search assets, IDs, or manuals..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full pl-10 pr-11 py-2 text-xs rounded-2xl border border-white/30 bg-white text-[#14243A] placeholder-[#526174] focus:outline-none focus:ring-2 focus:ring-[#90CAF9] shadow-sm transition"
            />
            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-[10px] font-mono text-[#526174] bg-[#F3F6FA] px-1.5 py-0.5 rounded-md border border-[#DCE3EC] hidden sm:inline-block pointer-events-none">
              ⌘K
            </span>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            {canUseAssistant && (
              <button
                type="button"
                onClick={toggleAssistant}
                className="hidden md:flex items-center gap-2 px-3.5 py-2 rounded-xl bg-[#0E1015] hover:bg-[#1B1F2A] border border-[#2C3342] text-white text-xs font-bold shadow-sm transition cursor-pointer whitespace-nowrap"
              >
                <Sparkles className="w-3.5 h-3.5 text-[#93C5FD]" />
                <span>{assistantOpen ? "Hide AI Assistant" : "AI Assistant"}</span>
              </button>
            )}

            {/* Header Live WebSocket Alerts Bell */}
            <div className="relative" ref={alertsContainerRef}>
              <button
                type="button"
                onClick={() => setAlertsMenuOpen((prev) => !prev)}
                aria-label="Open live threshold alerts"
                aria-expanded={alertsMenuOpen}
                data-testid="alerts-bell-btn"
                title={
                  wsConnected
                    ? "Live WebSocket alerts connected"
                    : "WebSocket alerts reconnecting"
                }
                className="relative p-2 rounded-xl border border-white/20 bg-white/10 hover:bg-white/20 text-white transition cursor-pointer"
              >
                <Bell className="w-4 h-4" />
                <span
                  data-testid="ws-status-dot"
                  className={`absolute bottom-1 left-1 w-2 h-2 rounded-full ring-1 ring-[#123D78] ${
                    wsConnected ? "bg-[#22C55E]" : "bg-[#F59E0B]"
                  }`}
                />
                {activeLiveAlerts.length > 0 && (
                  <span
                    data-testid="alerts-bell-count"
                    className="absolute -top-1.5 -right-1.5 min-w-[18px] h-[18px] px-1 rounded-full bg-[#DC2626] text-white text-[10px] font-extrabold flex items-center justify-center shadow ring-2 ring-[#123D78]"
                  >
                    {activeLiveAlerts.length > 99 ? "99+" : activeLiveAlerts.length}
                  </span>
                )}
              </button>

              {alertsMenuOpen && (
                <div
                  data-testid="alerts-bell-dropdown"
                  className="absolute right-0 mt-2.5 w-96 max-w-[92vw] rounded-2xl border border-[#DCE3EC] bg-white text-[#14243A] shadow-2xl z-50 overflow-hidden text-xs"
                >
                  <div className="px-4 py-3 bg-[#F8FAFC] border-b border-[#E5EBF3] flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="font-extrabold text-[#14243A]">
                        Live Threshold Alerts
                      </span>
                      <span
                        className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold ${
                          wsConnected
                            ? "bg-[#DCFCE7] text-[#15803D]"
                            : "bg-[#FEF3C7] text-[#B45309]"
                        }`}
                      >
                        <span
                          className={`w-1.5 h-1.5 rounded-full ${
                            wsConnected ? "bg-[#15803D] animate-pulse" : "bg-[#B45309]"
                          }`}
                        />
                        {wsConnected ? "WS Live" : "Connecting"}
                      </span>
                    </div>
                    <span className="text-[11px] font-mono text-[#526174]">
                      {activeLiveAlerts.length} active
                    </span>
                  </div>

                  <div className="max-h-96 overflow-y-auto p-3 space-y-2.5">
                    {activeLiveAlerts.length === 0 ? (
                      <div className="py-8 text-center text-[#526174] space-y-1">
                        <CheckCircle2 className="w-6 h-6 text-[#15803D] mx-auto" />
                        <p className="font-bold text-[#14243A]">All limits nominal</p>
                        <p className="text-[11px]">
                          No unacknowledged critical threshold breaches.
                        </p>
                      </div>
                    ) : (
                      activeLiveAlerts.slice(0, 6).map((alert) => (
                        <LiveAlertCard
                          key={getLiveAlertKey(alert)}
                          alert={alert}
                          canOperate={canOperateAlerts}
                          variant="compact"
                          onAcknowledge={(item) => void acknowledgeLiveAlertItem(item)}
                          onCreateWorkOrder={handleWorkOrderForAlert}
                          onAskAssistant={handleAskAssistantForAlert}
                        />
                      ))
                    )}
                  </div>

                  <div className="p-2.5 bg-[#F8FAFC] border-t border-[#E5EBF3] flex items-center justify-between">
                    <Link
                      href="/alerts"
                      onClick={() => setAlertsMenuOpen(false)}
                      className="text-[11px] font-bold text-[#1769C2] hover:underline"
                    >
                      Open Full Alerts Console →
                    </Link>
                    <button
                      type="button"
                      onClick={() => {
                        setAlertsMenuOpen(false);
                        setActiveTab("scada");
                      }}
                      className="text-[11px] font-bold text-[#526174] hover:text-[#14243A] cursor-pointer"
                    >
                      View SCADA Telemetry
                    </button>
                  </div>
                </div>
              )}
            </div>

            <div className="relative" ref={profileContainerRef}>
              <button
                type="button"
                onClick={() => setProfileMenuOpen((prev) => !prev)}
                aria-label="Open user profile menu"
                aria-expanded={profileMenuOpen}
                data-testid="profile-menu-btn"
                title={currentUser?.full_name || currentUser?.email || "User Profile"}
                className="w-9 h-9 rounded-full bg-white hover:bg-[#E8F1FB] text-[#123D78] font-extrabold text-xs flex items-center justify-center shadow-sm ring-2 ring-white/30 hover:ring-white transition cursor-pointer"
              >
                {userInitials}
              </button>

              {profileMenuOpen && (
                <div
                  data-testid="profile-menu-dropdown"
                  className="absolute right-0 mt-2.5 w-72 rounded-2xl border border-[#DCE3EC] bg-white text-[#14243A] shadow-2xl z-50 overflow-hidden text-xs"
                >
                  {currentUser ? (
                    <>
                      <div className="p-4 bg-[#F8FAFC] border-b border-[#E5EBF3] space-y-2">
                        <div className="flex items-center gap-3">
                          <div className="w-10 h-10 rounded-full bg-[#123D78] text-white font-extrabold text-sm flex items-center justify-center shrink-0">
                            {userInitials}
                          </div>
                          <div className="min-w-0 flex-1">
                            <div className="font-extrabold text-sm text-[#14243A] truncate">
                              {currentUser.full_name || "GridGuard Operator"}
                            </div>
                            <div className="flex items-center gap-1 text-[11px] text-[#526174] truncate">
                              <Mail className="w-3 h-3 shrink-0" />
                              <span className="truncate">{currentUser.email}</span>
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center justify-between pt-1">
                          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-[#E8F1FB] text-[#123D78] font-bold text-[10px]">
                            <Shield className="w-3 h-3" />
                            {currentUser.role || "Operator"}
                          </span>
                          <span className="inline-flex items-center gap-1 text-[10px] font-bold text-[#15803D]">
                            <span className="w-1.5 h-1.5 rounded-full bg-[#15803D]" />
                            Session Active
                          </span>
                        </div>
                      </div>

                      <div className="p-3.5 space-y-2 border-b border-[#E5EBF3] bg-white">
                        <div className="flex items-start gap-2 text-[11px] text-[#526174] leading-relaxed">
                          <Lock className="w-3.5 h-3.5 text-[#1769C2] shrink-0 mt-0.5" />
                          <span>
                            Your <strong>AI Assistant chats &amp; History</strong> are private to this profile. Substation work orders &amp; assets follow role permissions.
                          </span>
                        </div>
                      </div>

                      <div className="p-2 bg-white space-y-1">
                        {canUseAssistant && (
                          <button
                            type="button"
                            onClick={() => {
                              setProfileMenuOpen(false);
                              toggleAssistant();
                            }}
                            className="w-full px-3 py-2 rounded-xl text-left font-bold text-[#14243A] hover:bg-[#F3F6FA] flex items-center gap-2 transition cursor-pointer"
                          >
                            <Sparkles className="w-3.5 h-3.5 text-[#1769C2]" />
                            <span>My Private AI Assistant Chats</span>
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={handleSignOut}
                          data-testid="profile-sign-out-btn"
                          className="w-full px-3 py-2 rounded-xl text-left font-bold text-[#B91C1C] hover:bg-[#FEE2E2] flex items-center gap-2 transition cursor-pointer"
                        >
                          <LogOut className="w-3.5 h-3.5" />
                          <span>Sign Out / Switch Account</span>
                        </button>
                      </div>
                    </>
                  ) : (
                    <div className="p-4 space-y-3">
                      <div className="space-y-1">
                        <div className="font-extrabold text-sm text-[#14243A]">
                          Not Signed In
                        </div>
                        <p className="text-[11px] text-[#526174] leading-relaxed">
                          Sign in with your GridGuard account to access dashboard operations.
                        </p>
                      </div>
                      <Link
                        href="/login"
                        onClick={() => setProfileMenuOpen(false)}
                        className="w-full px-3 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white font-bold flex items-center justify-center gap-2 transition"
                      >
                        <LogIn className="w-3.5 h-3.5" />
                        <span>Sign In</span>
                      </Link>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </header>

        <main className="flex-1 p-4 sm:p-6 lg:p-8 max-w-[1600px] w-full mx-auto">
          {children}
        </main>
      </div>

      <LiveAlertToastStack
        alerts={toastAlerts}
        canOperate={canOperateAlerts}
        onAcknowledge={(item) => void acknowledgeLiveAlertItem(item)}
        onCreateWorkOrder={handleWorkOrderForAlert}
        onAskAssistant={handleAskAssistantForAlert}
        onDismiss={dismissToastAlert}
      />

      {canUseAssistant && <AssistantDrawer />}
    </div>
  );
}
