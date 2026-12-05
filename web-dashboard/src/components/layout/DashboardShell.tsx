"use client";

import React, { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useDashboard, NavTab } from "./DashboardContext";
import { AssistantDrawer } from "../assistant/AssistantDrawer";
import {
  Zap,
  Layers,
  MapPin,
  Sparkles,
  BookOpen,
  History,
  ShieldCheck,
  Search,
  Bell,
  ChevronDown,
  Activity,
  Menu,
  X,
  CheckCircle2,
  Home,
} from "lucide-react";

const TAB_LABELS: Record<NavTab, string> = {
  inventory: "Asset Inventory",
  gis: "Spatial Radar (GIS)",
  scada: "SCADA Telemetry",
  manuals: "OEM K-Base",
  audit: "Audit & Dispatch",
};

export function DashboardShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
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
    searchQuery,
    setSearchQuery,
    toggleAssistant,
    assistantOpen,
  } = useDashboard();

  const [substationMenuOpen, setSubstationMenuOpen] = useState(false);
  const [selectedSubstation, setSelectedSubstation] = useState("Cairo North Primary (220kV)");
  const [notificationsOpen, setNotificationsOpen] = useState(false);

  if (isPublicPage) {
    return <>{children}</>;
  }

  const handleNavClick = (id: NavTab) => {
    setActiveTab(id);
    if (typeof window !== "undefined" && window.innerWidth < 1024) {
      setSidebarOpen(false);
    }
  };

  const navItems: {
    id: NavTab;
    label: string;
    icon: React.ReactNode;
    group: "operations" | "intelligence";
    badge?: string;
    badgeColor?: string;
  }[] = [
    {
      id: "inventory",
      label: "Asset Inventory",
      icon: <Layers className="w-4 h-4" />,
      group: "operations",
      badge: "12",
      badgeColor: "bg-[#E3F2FD] text-[#0D47A1] border-[#90CAF9]",
    },
    {
      id: "gis",
      label: "Spatial Radar (GIS)",
      icon: <MapPin className="w-4 h-4" />,
      group: "operations",
      badge: "PostGIS",
      badgeColor: "bg-[#E3F2FD] text-[#1565C0] border-[#90CAF9]",
    },
    {
      id: "scada",
      label: "SCADA Telemetry",
      icon: <Activity className="w-4 h-4" />,
      group: "operations",
      badge: "Live",
      badgeColor: "bg-[#E8F5E9] text-[#2E7D32] border-[#A5D6A7]",
    },
    {
      id: "manuals",
      label: "OEM K-Base",
      icon: <BookOpen className="w-4 h-4" />,
      group: "intelligence",
      badge: "PDFs",
      badgeColor: "bg-[#ECEFF1] text-[#263238] border-[#CFD8DC]",
    },
    {
      id: "audit",
      label: "Audit & Dispatch",
      icon: <History className="w-4 h-4" />,
      group: "intelligence",
      badge: "Alerts",
      badgeColor: "bg-[#FFEBEE] text-[#C62828] border-[#EF9A9A]",
    },
  ];

  return (
    <div className="min-h-screen flex w-full bg-[#F4F7FC] text-[#0D1B2A]">
      {/* Backdrop when drawer-style sidebar is open on < 1024px */}
      {sidebarOpen && (
        <div
          onClick={toggleSidebar}
          className="fixed inset-0 z-30 bg-[#0D1B2A]/40 backdrop-blur-[1px] lg:hidden"
        />
      )}

      {/* Crisp White Sidebar (Calm Elevated Cards Matching Mobile Home) */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 h-full flex flex-col shrink-0 transition-all duration-300 ease-in-out border-r border-[#E2EAF2] bg-white shadow-sm ${
          sidebarOpen
            ? "w-72 translate-x-0"
            : "-translate-x-full lg:translate-x-0 lg:w-0 lg:border-transparent lg:overflow-hidden"
        }`}
      >
        <div className="flex-1 min-h-0 p-4 space-y-4 overflow-y-auto w-72">
          {/* Brand Header (Links back to Platform Home /) */}
          <div className="flex items-center justify-between px-1 pt-0.5">
            <Link href="/" className="flex items-center gap-2.5 group">
              <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-[#093170] via-[#1565C0] to-[#1E88E5] flex items-center justify-center text-white shadow-sm shrink-0 group-hover:scale-105 transition">
                <Zap className="w-4 h-4 fill-white text-white" />
              </div>
              <div>
                <div className="flex items-center gap-1.5">
                  <span className="font-extrabold tracking-tight text-sm text-[#0D1B2A] group-hover:text-[#1565C0] transition">
                    SmartGrid
                  </span>
                  <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#E3F2FD] text-[#0D47A1]">
                    Web
                  </span>
                </div>
                <p className="text-[11px] text-[#546E7A] font-medium">
                  ← Platform Home
                </p>
              </div>
            </Link>

            <button
              onClick={toggleSidebar}
              aria-label="Close sidebar"
              className="lg:hidden p-1.5 rounded-xl text-[#546E7A] hover:text-[#0D1B2A] hover:bg-[#EEF3FA]"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {/* Substation Selector */}
          <div className="relative">
            <button
              onClick={() => setSubstationMenuOpen(!substationMenuOpen)}
              className="w-full p-3 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] hover:border-[#1565C0] flex items-center justify-between transition cursor-pointer text-left"
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <div className="w-8 h-8 rounded-xl bg-[#E3F2FD] text-[#0D47A1] font-extrabold text-xs flex items-center justify-center font-mono shrink-0">
                  CA
                </div>
                <div className="truncate">
                  <h4 className="text-xs font-bold truncate text-[#0D1B2A]">
                    {selectedSubstation}
                  </h4>
                  <p className="text-[10px] text-[#546E7A] font-mono">
                    2 Substation Zones
                  </p>
                </div>
              </div>
              <ChevronDown
                className={`w-4 h-4 text-[#546E7A] shrink-0 transition-transform ${
                  substationMenuOpen ? "rotate-180" : ""
                }`}
              />
            </button>

            {substationMenuOpen && (
              <div className="absolute top-full left-0 right-0 mt-1.5 p-1.5 rounded-2xl border border-[#E2EAF2] bg-white shadow-xl z-50 text-xs space-y-1">
                <button
                  onClick={() => {
                    setSelectedSubstation("Cairo North Primary (220kV)");
                    setSubstationMenuOpen(false);
                  }}
                  className={`w-full px-3 py-2 text-left rounded-xl transition font-semibold flex items-center justify-between ${
                    selectedSubstation.includes("Cairo")
                      ? "bg-[#1565C0] text-white"
                      : "text-[#0D1B2A] hover:bg-[#EEF3FA]"
                  }`}
                >
                  <span>Cairo North (SUB-CAI-01)</span>
                  <span className="font-mono text-[10px]">220kV</span>
                </button>
                <button
                  onClick={() => {
                    setSelectedSubstation("Alexandria Industrial (132kV)");
                    setSubstationMenuOpen(false);
                  }}
                  className={`w-full px-3 py-2 text-left rounded-xl transition font-semibold flex items-center justify-between ${
                    selectedSubstation.includes("Alexandria")
                      ? "bg-[#1565C0] text-white"
                      : "text-[#0D1B2A] hover:bg-[#EEF3FA]"
                  }`}
                >
                  <span>Alexandria (SUB-ALX-02)</span>
                  <span className="font-mono text-[10px]">132kV</span>
                </button>
              </div>
            )}
          </div>

          {/* Navigation Cards */}
          <nav className="space-y-4 text-xs font-semibold">
            <div className="space-y-2">
              <span className="px-1 text-[10px] font-bold tracking-wider uppercase text-[#546E7A]">
                Grid Operations
              </span>
              {navItems
                .filter((i) => i.group === "operations")
                .map((item) => {
                  const isActive = activeTab === item.id;
                  return (
                    <button
                      key={item.id}
                      onClick={() => handleNavClick(item.id)}
                      className={`w-full flex items-center justify-between p-2.5 rounded-2xl border transition text-left cursor-pointer ${
                        isActive
                          ? "bg-[#E3F2FD]/85 border-[#1565C0] text-[#0D47A1] shadow-sm"
                          : "bg-white border-[#E2EAF2] text-[#0D1B2A] hover:border-[#90CAF9] hover:bg-[#F8FAFC]"
                      }`}
                    >
                      <div className="flex items-center gap-2.5 min-w-0">
                        <div
                          className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 ${
                            isActive
                              ? "bg-[#1565C0] text-white"
                              : "bg-[#E3F2FD] text-[#1565C0]"
                          }`}
                        >
                          {item.icon}
                        </div>
                        <span className="text-xs font-bold truncate">{item.label}</span>
                      </div>
                      {item.badge && (
                        <span
                          className={`text-[10px] font-bold px-2 py-0.5 rounded-full border shrink-0 ml-2 ${item.badgeColor}`}
                        >
                          {item.badge}
                        </span>
                      )}
                    </button>
                  );
                })}
            </div>

            <div className="space-y-2">
              <span className="px-1 text-[10px] font-bold tracking-wider uppercase text-[#546E7A]">
                Intelligence &amp; Safety
              </span>
              {navItems
                .filter((i) => i.group === "intelligence")
                .map((item) => {
                  const isActive = activeTab === item.id;
                  return (
                    <button
                      key={item.id}
                      onClick={() => handleNavClick(item.id)}
                      className={`w-full flex items-center justify-between p-2.5 rounded-2xl border transition text-left cursor-pointer ${
                        isActive
                          ? "bg-[#E3F2FD]/85 border-[#1565C0] text-[#0D47A1] shadow-sm"
                          : "bg-white border-[#E2EAF2] text-[#0D1B2A] hover:border-[#90CAF9] hover:bg-[#F8FAFC]"
                      }`}
                    >
                      <div className="flex items-center gap-2.5 min-w-0">
                        <div
                          className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 ${
                            isActive
                              ? "bg-[#1565C0] text-white"
                              : "bg-[#E3F2FD] text-[#1565C0]"
                          }`}
                        >
                          {item.icon}
                        </div>
                        <span className="text-xs font-bold truncate">{item.label}</span>
                      </div>
                      {item.badge && (
                        <span
                          className={`text-[10px] font-bold px-2 py-0.5 rounded-full border shrink-0 ml-2 ${item.badgeColor}`}
                        >
                          {item.badge}
                        </span>
                      )}
                    </button>
                  );
                })}
            </div>
          </nav>
        </div>

        {/* Bottom Platform Security Status Card (Pinned cleanly below scroll region, zero overlap) */}
        <div className="shrink-0 p-4 border-t border-[#EEF3FA] bg-[#F8FAFC] w-72">
          <div className="p-3 rounded-2xl border border-[#E2EAF2] bg-white space-y-1.5">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-bold text-xs text-[#0D1B2A]">
                <ShieldCheck className="w-4 h-4 text-[#1565C0]" />
                <span>Security &amp; Session</span>
              </div>
              <CheckCircle2 className="w-4 h-4 text-[#2E7D32]" />
            </div>
            <p className="text-[11px] text-[#546E7A] leading-snug">
              JWT session &amp; tenant isolation active.
            </p>
          </div>
        </div>
      </aside>

      {/* Main Container */}
      <div
        className={`flex-1 flex flex-col min-w-0 transition-all duration-300 ease-in-out ${
          sidebarOpen ? "lg:pl-72" : "pl-0"
        }`}
      >
        {/* Clean Electric Blue AppBar (Matching Mobile AppBar Calm Proportions) */}
        <header className="sticky top-0 z-20 h-16 px-4 lg:px-7 flex items-center justify-between gap-3 bg-gradient-to-r from-[#093170] via-[#0D47A1] to-[#1565C0] text-white shadow-sm">
          {/* Left: Sidebar Toggle + Clean Title + Quick Home Link */}
          <div className="flex items-center gap-2.5 shrink-0">
            <button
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

          {/* Middle: Crisp White Search Pill */}
          <div className="relative max-w-md w-full flex-1">
            <Search className="w-4 h-4 text-[#546E7A] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              id="global-search-input"
              type="text"
              placeholder="Search assets, telemetry, or manuals..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full pl-10 pr-11 py-2 text-xs rounded-2xl border border-white/30 bg-white text-[#0D1B2A] placeholder-[#78909C] focus:outline-none focus:ring-2 focus:ring-[#90CAF9] shadow-sm transition"
            />
            <span className="absolute right-3 top-1/2 -translate-y-1/2 text-[10px] font-mono text-[#546E7A] bg-[#EEF3FA] px-1.5 py-0.5 rounded-md border border-[#D0DCE8] hidden sm:inline-block pointer-events-none">
              ⌘K
            </span>
          </div>

          {/* Right: Single Desktop AI Copilot Pill, Notifications & Avatar */}
          <div className="flex items-center gap-2.5 shrink-0">
            <button
              onClick={toggleAssistant}
              className="hidden md:flex items-center gap-2 px-3.5 py-2 rounded-xl bg-[#101720] hover:bg-[#1E2631] border border-[#263240] text-white text-xs font-bold shadow-sm transition cursor-pointer whitespace-nowrap"
            >
              <Sparkles className="w-3.5 h-3.5 text-[#64B5F6]" />
              <span>{assistantOpen ? "Hide AI Copilot" : "AI Copilot"}</span>
            </button>

            <div className="relative">
              <button
                onClick={() => setNotificationsOpen(!notificationsOpen)}
                className="relative p-2 rounded-xl border border-white/20 bg-white/10 text-white hover:bg-white/20 transition cursor-pointer"
                title="Notifications"
              >
                <Bell className="w-4 h-4" />
                <span className="absolute top-1.5 right-1.5 w-2 h-2 rounded-full bg-[#FFCC80] ring-2 ring-[#0D47A1]" />
              </button>

              {notificationsOpen && (
                <div className="absolute right-0 mt-2.5 w-80 p-4 rounded-2xl border border-[#E2EAF2] bg-white text-[#0D1B2A] shadow-xl z-50 text-xs space-y-2.5">
                  <div className="flex items-center justify-between border-b border-[#EEF3FA] pb-2.5 font-bold">
                    <span>Substation Notifications</span>
                    <span className="text-[10px] text-[#1565C0] bg-[#E3F2FD] px-2 py-0.5 rounded-full font-bold">
                      2 Active
                    </span>
                  </div>
                  <div className="space-y-2">
                    <div className="p-3 rounded-xl border border-[#EF9A9A] bg-[#FFEBEE] text-[#C62828]">
                      <strong>Critical:</strong> SF6 gas low pressure on AST-SWT-010.
                    </div>
                    <div className="p-3 rounded-xl border border-[#FFCC80] bg-[#FFF8E1] text-[#E65100]">
                      <strong>Maintenance:</strong> OTI/WTI calibration due for AST-TRF-002.
                    </div>
                  </div>
                </div>
              )}
            </div>

            <div className="w-9 h-9 rounded-full bg-white text-[#0D47A1] font-extrabold text-xs flex items-center justify-center shadow-sm">
              AM
            </div>
          </div>
        </header>

        {/* Page Content Viewport */}
        <main className="flex-1 p-4 sm:p-6 lg:p-8 max-w-[1600px] w-full mx-auto">
          {children}
        </main>
      </div>

      {/* Slide-out AI Maintenance Assistant Sidebar Drawer */}
      <AssistantDrawer />
    </div>
  );
}
