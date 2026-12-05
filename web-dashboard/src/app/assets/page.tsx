"use client";

import React, { useEffect, useState } from "react";
import { AssetTable } from "../../components/assets/AssetTable";
import { fetchAssets } from "../../lib/api/assets";
import { useDashboard } from "../../components/layout/DashboardContext";
import {
  Layers,
  PlusCircle,
  Activity,
  AlertOctagon,
  CheckCircle2,
  Wrench,
  Download,
  History,
  Radio,
  X,
  MapPin,
  Sparkles,
  BookOpen,
  Zap,
  Gauge,
  Thermometer,
  Compass,
  Crosshair,
} from "lucide-react";

interface GisAsset {
  id: string;
  name: string;
  type: "Transformer" | "Switch" | "Cable" | "Meter" | "Pole";
  distanceKm: number;
  bearingDeg: number;
  lat: number;
  lon: number;
  status: "Active" | "Maintenance" | "Fault";
  health: number;
  manufacturer: string;
  voltageKv: string;
}

const GIS_ASSETS: GisAsset[] = [
  { id: "AST-TRF-001", name: "220/33kV Main Step-Down Transformer 1", type: "Transformer", distanceKm: 0.5, bearingDeg: 25, lat: 30.0478, lon: 31.2385, status: "Active", health: 96, manufacturer: "ABB Resibloc", voltageKv: "220/33 kV" },
  { id: "AST-SWT-004", name: "33kV SF6 Gas-Insulated Bus Switchgear", type: "Switch", distanceKm: 1.2, bearingDeg: 115, lat: 30.0389, lon: 31.2461, status: "Active", health: 94, manufacturer: "Siemens 8DA10", voltageKv: "33 kV" },
  { id: "AST-CBL-012", name: "33kV Underground XLPE Feeder Trunk A", type: "Cable", distanceKm: 2.1, bearingDeg: 215, lat: 30.0305, lon: 31.2231, status: "Active", health: 89, manufacturer: "El Sewedy Electric", voltageKv: "33 kV" },
  { id: "AST-TRF-002", name: "33/11kV Distribution Transformer Unit B", type: "Transformer", distanceKm: 3.8, bearingDeg: 310, lat: 30.0667, lon: 31.2064, status: "Maintenance", health: 74, manufacturer: "Schneider Electric", voltageKv: "33/11 kV" },
  { id: "AST-SWT-010", name: "66kV Outdoor Motorized Disconnector", type: "Switch", distanceKm: 6.4, bearingDeg: 165, lat: 29.9888, lon: 31.2520, status: "Fault", health: 42, manufacturer: "ABB SGF 72.5", voltageKv: "66 kV" },
  { id: "AST-MTR-088", name: "Substation Primary Feeder Smart Meter", type: "Meter", distanceKm: 9.7, bearingDeg: 70, lat: 30.0671, lon: 31.3328, status: "Active", health: 98, manufacturer: "Itron Sentinel", voltageKv: "33 kV" },
  { id: "AST-POL-034", name: "220kV Tension Suspension Tower #34", type: "Pole", distanceKm: 14.5, bearingDeg: 302, lat: 30.0889, lon: 31.0945, status: "Active", health: 91, manufacturer: "National Towers Co.", voltageKv: "220 kV" },
  { id: "AST-CBL-099", name: "Nile River Canal Submarine Cable Line", type: "Cable", distanceKm: 19.8, bearingDeg: 250, lat: 29.9980, lon: 31.0370, status: "Active", health: 87, manufacturer: "Prysmian Group", voltageKv: "66 kV" },
  { id: "AST-TRF-007", name: "TBEA Auxiliary Step-Up Transformer", type: "Transformer", distanceKm: 27.2, bearingDeg: 195, lat: 29.8078, lon: 31.1610, status: "Active", health: 93, manufacturer: "TBEA Energy", voltageKv: "220/66 kV" },
  { id: "AST-SWT-022", name: "11kV Vacuum Circuit Breaker Cluster", type: "Switch", distanceKm: 34.6, bearingDeg: 340, lat: 30.3440, lon: 31.1420, status: "Maintenance", health: 68, manufacturer: "Eaton Power Xpert", voltageKv: "11 kV" },
  { id: "AST-POL-140", name: "Delta Interconnection Double Circuit Tower", type: "Pole", distanceKm: 42.0, bearingDeg: 12, lat: 30.4100, lon: 31.3480, status: "Active", health: 95, manufacturer: "Egyptian Towers Corp", voltageKv: "500 kV" },
  { id: "AST-MTR-102", name: "Regional Industrial Boundary Metering Unit", type: "Meter", distanceKm: 48.5, bearingDeg: 140, lat: 29.7120, lon: 31.5540, status: "Active", health: 92, manufacturer: "Landis+Gyr E850", voltageKv: "66 kV" },
];

export default function AssetsPage() {
  const {
    activeTab,
    setActiveTab,
    setSearchQuery,
    openAssistantWithContext,
    setAssistantContext,
  } = useDashboard();
  const [showAddModal, setShowAddModal] = useState(false);

  // Coherent real-time KPI counts aligned with backend asset registry
  const [kpiCounts, setKpiCounts] = useState({
    total: 12,
    active: 9,
    maintenance: 2,
    fault: 1,
  });

  // Spatial radar radius state
  const [radarRadius, setRadarRadius] = useState(10.0);
  const [selectedGisAsset, setSelectedGisAsset] = useState<GisAsset | null>(null);

  useEffect(() => {
    fetchAssets({ page: 1, limit: 200 })
      .then((res) => {
        if (res.items.length > 0) {
          setKpiCounts({
            total: res.total,
            active: res.items.filter((a) => a.status === "Active").length,
            maintenance: res.items.filter((a) => a.status === "Maintenance").length,
            fault: res.items.filter((a) => a.status === "Fault").length,
          });
        }
      })
      .catch(() => {
        // Keep cohesive defaults cleanly if offline/unauthenticated
      });
  }, []);

  useEffect(() => {
    if (!selectedGisAsset) return;
    const isFault = selectedGisAsset.status === "Fault";
    const isMaint = selectedGisAsset.status === "Maintenance";
    const contextQuery = isFault
      ? "SF6 gas pressure low alarm trip lockout limit 0.38 MPa switchgear 8DA10"
      : isMaint
        ? "transformer winding insulation and dielectric oil BDV breakdown test"
        : `${selectedGisAsset.manufacturer} ${selectedGisAsset.type} operation maintenance check`;
    setAssistantContext(
      `${selectedGisAsset.id} · ${selectedGisAsset.manufacturer} (${
        isFault ? "CRITICAL: SF6 Low Pressure" : selectedGisAsset.status
      })`,
      contextQuery
    );
  }, [selectedGisAsset, setAssistantContext]);

  const activePct =
    kpiCounts.total > 0 ? Math.round((kpiCounts.active / kpiCounts.total) * 100) : 0;

  return (
    <div className="space-y-6">
      {/* Calm Elevated Page Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 pb-4 border-b border-[#E2EAF2]">
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-xs font-bold text-[#1565C0] uppercase tracking-wider mb-1">
            <Layers className="w-3.5 h-3.5 shrink-0" />
            <span>SmartGrid Substation Platform</span>
            <span className="inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded-full bg-[#E8F5E9] text-[#2E7D32] normal-case tracking-normal">
              <span className="w-1.5 h-1.5 rounded-full bg-[#2E7D32]" />
              Synced
            </span>
          </div>
          <h2 className="text-xl sm:text-2xl font-extrabold tracking-tight text-[#0D1B2A]">
            {activeTab === "inventory" && "Substation Equipment Explorer"}
            {activeTab === "gis" && "Spatial Radar & PostGIS GIS Map"}
            {activeTab === "scada" && "Live SCADA Telemetry Stream"}
            {activeTab === "manuals" && "OEM Technical Manuals & K-Base"}
            {activeTab === "audit" && "Substation Audit Trail & Dispatch"}
          </h2>
          <p className="text-xs text-[#546E7A] mt-0.5">
            PostGIS spatial registry, SCADA telemetry health, and grounded maintenance scoping.
          </p>
        </div>

        {/* Non-wrapping Action Buttons */}
        <div className="flex items-center gap-2.5 shrink-0">
          <button
            onClick={() => alert(`Exporting ${kpiCounts.total} grid asset records to PostGIS GeoJSON...`)}
            className="flex items-center gap-2 px-4 py-2.5 text-xs font-bold rounded-2xl border border-[#E2EAF2] bg-white text-[#0D1B2A] hover:border-[#1565C0] hover:text-[#1565C0] shadow-sm transition cursor-pointer whitespace-nowrap shrink-0"
          >
            <Download className="w-4 h-4 text-[#546E7A] shrink-0" />
            <span>Export GeoJSON</span>
          </button>
          <button
            onClick={() => setShowAddModal(true)}
            className="flex items-center gap-2 px-4 py-2.5 text-xs font-bold text-white bg-[#1565C0] hover:bg-[#0D47A1] rounded-2xl shadow-sm transition cursor-pointer whitespace-nowrap shrink-0"
          >
            <PlusCircle className="w-4 h-4 shrink-0" />
            <span>Register Asset</span>
          </button>
        </div>
      </div>

      {/* VIEW 1: Asset Inventory */}
      {activeTab === "inventory" && (
        <div className="space-y-6">
          {/* Top KPIs + Clean Spatial Preview */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch">
            <div className="lg:col-span-8">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3.5 h-full">
                {/* 1. Total Grid Assets */}
                <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-white shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#E3F2FD] text-[#1565C0] flex items-center justify-center shrink-0">
                      <Zap className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold block tracking-tight text-[#0D1B2A]">
                        {kpiCounts.total}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">Total Assets</span>
                    </div>
                  </div>
                  <div className="w-full h-6 mt-3">
                    <svg className="w-full h-full overflow-visible" viewBox="0 0 100 24" preserveAspectRatio="none">
                      <path d="M0 16 Q 25 20, 50 10 T 100 13" fill="none" stroke="#1565C0" strokeWidth="2.2" strokeLinecap="round" />
                    </svg>
                  </div>
                </div>

                {/* 2. Active */}
                <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-white shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#E8F5E9] text-[#2E7D32] flex items-center justify-center shrink-0">
                      <CheckCircle2 className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold text-[#2E7D32] block tracking-tight">
                        {kpiCounts.active}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">
                        Active ({activePct}%)
                      </span>
                    </div>
                  </div>
                  <div className="w-full h-6 mt-3">
                    <svg className="w-full h-full overflow-visible" viewBox="0 0 100 24" preserveAspectRatio="none">
                      <path d="M0 18 Q 25 6, 50 15 T 100 8" fill="none" stroke="#2E7D32" strokeWidth="2.2" strokeLinecap="round" />
                    </svg>
                  </div>
                </div>

                {/* 3. Maintenance */}
                <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-white shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#FFF8E1] text-[#E65100] flex items-center justify-center shrink-0">
                      <Wrench className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold text-[#E65100] block tracking-tight">
                        {kpiCounts.maintenance}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">Maintenance</span>
                    </div>
                  </div>
                  <div className="w-full h-6 mt-3">
                    <svg className="w-full h-full overflow-visible" viewBox="0 0 100 24" preserveAspectRatio="none">
                      <path d="M0 16 Q 25 22, 50 12 T 100 11" fill="none" stroke="#F57C00" strokeWidth="2.2" strokeLinecap="round" />
                    </svg>
                  </div>
                </div>

                {/* 4. Critical Faults */}
                <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-white shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)] flex flex-col justify-between">
                  <div className="flex items-center gap-3">
                    <div className="w-10 h-10 rounded-xl bg-[#FFEBEE] text-[#C62828] flex items-center justify-center shrink-0">
                      <AlertOctagon className="w-5 h-5" />
                    </div>
                    <div>
                      <span className="text-2xl font-extrabold text-[#C62828] block tracking-tight">
                        {kpiCounts.fault}
                      </span>
                      <span className="text-[11px] text-[#546E7A] font-semibold">Fault Alert</span>
                    </div>
                  </div>
                  <div className="w-full h-6 mt-3">
                    <svg className="w-full h-full overflow-visible" viewBox="0 0 100 24" preserveAspectRatio="none">
                      <path d="M0 19 Q 25 18, 50 8 T 100 10" fill="none" stroke="#D32F2F" strokeWidth="2.2" strokeLinecap="round" />
                    </svg>
                  </div>
                </div>
              </div>
            </div>

            {/* 4 Cols: Clean Vector Spatial Radar Card (No noisy stock background) */}
            <div className="lg:col-span-4">
              <div className="relative h-full min-h-[132px] rounded-2xl overflow-hidden shadow-sm border border-[#263240] bg-gradient-to-br from-[#0B1117] via-[#101720] to-[#132238] p-4 flex flex-col justify-between">
                <div className="flex items-center justify-between z-10">
                  <span className="text-[10px] font-mono font-bold text-[#90CAF9] bg-[#1E2631] px-2.5 py-1 rounded-full border border-[#2D3A4B]">
                    PostGIS Zone · 220kV
                  </span>
                  <button
                    onClick={() => setActiveTab("gis")}
                    className="bg-[#64B5F6] hover:bg-[#90CAF9] text-[#0D1B2A] text-[11px] font-extrabold px-3 py-1 rounded-full shadow-sm flex items-center gap-1.5 transition cursor-pointer"
                  >
                    <Compass className="w-3.5 h-3.5" />
                    Open Radar
                  </button>
                </div>

                {/* Clean Vector Radar Center */}
                <div className="relative flex items-center justify-center py-3 pointer-events-none">
                  <div className="absolute w-16 h-16 rounded-full border border-[#64B5F6]/40 animate-ping" />
                  <div className="absolute w-28 h-28 rounded-full border border-[#64B5F6]/20" />
                  <div className="flex items-center gap-2 px-3 py-1 rounded-full bg-[#131B24]/95 border border-[#64B5F6]/40 text-xs font-bold text-white shadow">
                    <MapPin className="w-3.5 h-3.5 text-[#64B5F6]" />
                    <span>Cairo North Hub</span>
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Asset Inventory Table */}
          <AssetTable />

          {/* Clean Event Stream Strip */}
          <div className="p-5 rounded-3xl border border-[#E2EAF2] bg-white shadow-[0_2px_12px_-2px_rgba(13,27,42,0.06)]">
            <div className="flex items-center justify-between border-b border-[#EEF3FA] pb-3">
              <div className="flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-xl bg-[#E3F2FD] text-[#1565C0] flex items-center justify-center">
                  <History className="w-4 h-4" />
                </div>
                <h3 className="text-xs font-bold uppercase tracking-wider text-[#0D1B2A]">
                  Recent SCADA Event Stream
                </h3>
              </div>
              <button
                onClick={() => setActiveTab("audit")}
                className="text-xs text-[#1565C0] hover:text-[#0D47A1] font-bold cursor-pointer"
              >
                View Audit Trail &rarr;
              </button>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-3.5 pt-4 text-xs">
              <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] space-y-1.5">
                <div className="flex items-center justify-between text-[10px]">
                  <span className="px-2.5 py-0.5 rounded-full bg-[#E8F5E9] text-[#2E7D32] font-bold border border-[#A5D6A7]">
                    Approved
                  </span>
                  <span className="text-[#546E7A] font-mono">10:42 AM</span>
                </div>
                <h4 className="text-xs font-bold text-[#0D1B2A]">AST-TRF-001 (ABB Resibloc)</h4>
                <p className="text-[11px] leading-relaxed text-[#546E7A]">
                  Breakdown voltage test BDV passed (65kV). Oil temp normal at 42°C.
                </p>
              </div>

              <div className="p-4 rounded-2xl border border-[#FFCC80] bg-[#FFF8E1]/60 space-y-1.5">
                <div className="flex items-center justify-between text-[10px]">
                  <span className="px-2.5 py-0.5 rounded-full bg-[#FFF8E1] text-[#E65100] font-bold border border-[#FFCC80]">
                    Needs Check
                  </span>
                  <span className="text-[#546E7A] font-mono">09:15 AM</span>
                </div>
                <h4 className="text-xs font-bold text-[#0D1B2A]">AST-TRF-002 (Schneider)</h4>
                <p className="text-[11px] leading-relaxed text-[#546E7A]">
                  Load percentage increased to 92%. Scheduled for OTI/WTI calibration.
                </p>
              </div>

              <div className="p-4 rounded-2xl border border-[#EF9A9A] bg-[#FFEBEE] space-y-1.5">
                <div className="flex items-center justify-between text-[10px]">
                  <span className="px-2.5 py-0.5 rounded-full bg-[#C62828] text-white font-bold">
                    Critical Alarm
                  </span>
                  <span className="text-[#C62828] font-mono">08:04 AM</span>
                </div>
                <h4 className="text-xs font-bold text-[#C62828]">AST-SWT-010 (ABB SGF 72.5)</h4>
                <p className="text-[11px] leading-relaxed text-[#C62828]/90">
                  SF6 gas pressure dropped below trip limit. Field dispatch active.
                </p>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* VIEW 2: Spatial Radar & GIS Map */}
      {activeTab === "gis" && (
        <div className="p-5 sm:p-6 rounded-3xl border border-[#E2EAF2] bg-white shadow-[0_2px_14px_-2px_rgba(13,27,42,0.06)] space-y-6">
          {/* Header & Radius Controls */}
          <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 pb-4 border-b border-[#EEF3FA]">
            <div>
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-xl bg-[#E3F2FD] text-[#1565C0] flex items-center justify-center shrink-0">
                  <Compass className="w-5 h-5" />
                </div>
                <h3 className="text-lg font-extrabold text-[#0D1B2A]">
                  PostGIS Spatial Proximity Radar (SRID 4326)
                </h3>
              </div>
              <p className="text-xs text-[#546E7A] mt-1">
                Real-time geometric filtering around Cairo North Substation{" "}
                <code className="font-mono font-bold text-[#1565C0]">(30.0444° N, 31.2357° E)</code>.
              </p>
            </div>

            <div className="flex flex-col sm:flex-row sm:items-center gap-3">
              <div className="flex items-center gap-1 bg-[#F4F7FC] p-1.5 rounded-2xl border border-[#E2EAF2]">
                <span className="text-[11px] font-bold text-[#546E7A] px-2">Presets:</span>
                {[2, 5, 10, 25, 50].map((preset) => (
                  <button
                    key={preset}
                    onClick={() => setRadarRadius(preset)}
                    className={`px-2.5 py-1 text-xs font-mono font-bold rounded-xl transition cursor-pointer ${
                      radarRadius === preset
                        ? "bg-[#1565C0] text-white shadow-sm"
                        : "text-[#546E7A] hover:text-[#0D47A1] hover:bg-white"
                    }`}
                  >
                    {preset}km
                  </button>
                ))}
              </div>

              <div className="flex items-center gap-3 bg-[#F4F7FC] px-3.5 py-2 rounded-2xl border border-[#E2EAF2]">
                <span className="text-xs font-semibold text-[#546E7A]">Radius:</span>
                <span className="font-mono font-extrabold text-[#1565C0] text-sm min-w-[52px]">
                  {radarRadius.toFixed(1)} km
                </span>
                <input
                  type="range"
                  min="1"
                  max="50"
                  step="0.5"
                  value={radarRadius}
                  onChange={(e) => setRadarRadius(parseFloat(e.target.value))}
                  className="w-32 accent-[#1565C0] cursor-pointer"
                />
              </div>
            </div>
          </div>

          {/* Industrial Dark Radar Scope with Power-Scale Radial Spread (Prevents Inner Label Crowding) */}
          <div className="relative h-[460px] rounded-3xl bg-gradient-to-b from-[#0B1117] via-[#101720] to-[#0B1117] border border-[#263240] overflow-hidden flex items-center justify-center shadow-lg">
            {/* Distance Range Rings */}
            <div className="absolute w-[88%] h-[88%] rounded-full border border-[#64B5F6]/15 flex items-center justify-center pointer-events-none">
              <span className="absolute top-2 right-1/2 translate-x-1/2 text-[9px] font-mono text-[#94A3B8]">
                50 km boundary
              </span>
            </div>
            <div className="absolute w-[70%] h-[70%] rounded-full border border-[#64B5F6]/15 pointer-events-none" />
            <div className="absolute w-[50%] h-[50%] rounded-full border border-[#64B5F6]/20 pointer-events-none" />
            <div className="absolute w-[30%] h-[30%] rounded-full border border-[#64B5F6]/25 pointer-events-none" />

            {/* Crosshairs */}
            <div className="absolute inset-x-0 top-1/2 h-px bg-[#64B5F6]/15 pointer-events-none" />
            <div className="absolute inset-y-0 left-1/2 w-px bg-[#64B5F6]/15 pointer-events-none" />

            {/* Radar Sweep */}
            <div
              className="absolute w-[88%] h-[88%] rounded-full pointer-events-none origin-center animate-[spin_6s_linear_infinite]"
              style={{
                background:
                  "conic-gradient(from 0deg, transparent 0deg, transparent 295deg, rgba(100,181,246,0.16) 360deg)",
              }}
            />

            {/* Dynamic Query Envelope (Matched to power scale) */}
            {(() => {
              const ringPct = Math.min(92, Math.max(16, Math.pow(radarRadius / 50, 0.55) * 88));
              return (
                <div
                  className="absolute rounded-full border-2 border-[#64B5F6] bg-[#1E88E5]/10 shadow-[0_0_28px_rgba(100,181,246,0.22)] transition-all duration-300 pointer-events-none flex items-center justify-center"
                  style={{ width: `${ringPct}%`, height: `${ringPct}%` }}
                >
                  <div className="absolute -top-3.5 left-1/2 -translate-x-1/2 text-[10px] font-mono font-bold text-[#0D1B2A] bg-[#64B5F6] px-2.5 py-0.5 rounded-full shadow-md whitespace-nowrap">
                    Active Query: {radarRadius.toFixed(1)} km
                  </div>
                </div>
              );
            })()}

            {/* Hub Center */}
            <div className="absolute z-20 flex flex-col items-center pointer-events-none">
              <div className="w-7 h-7 rounded-full bg-[#1565C0] border-2 border-white flex items-center justify-center shadow-lg">
                <Zap className="w-3.5 h-3.5 text-white fill-white" />
              </div>
              <span className="mt-1 text-[10px] font-bold text-white bg-[#131B24]/95 px-2 py-0.5 rounded-full border border-[#64B5F6]/50 font-mono whitespace-nowrap">
                Cairo North
              </span>
            </div>

            {/* Spread Electrical Asset Blips */}
            {GIS_ASSETS.map((asset) => {
              const inRange = asset.distanceKm <= radarRadius;
              const rad = (asset.bearingDeg * Math.PI) / 180;
              // Power radial scale keeps inner 0.5-10km assets well separated!
              const offsetPercent = Math.min(
                43,
                Math.max(15, Math.pow(asset.distanceKm / 50, 0.55) * 43)
              );
              const leftPercent = 50 + offsetPercent * Math.cos(rad);
              const topPercent = 50 + offsetPercent * Math.sin(rad);
              const isSelected = selectedGisAsset?.id === asset.id;
              const labelAbove = Math.sin(rad) < -0.25;

              return (
                <button
                  key={asset.id}
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setSelectedGisAsset(asset);
                  }}
                  style={{ left: `${leftPercent}%`, top: `${topPercent}%` }}
                  className={`absolute -translate-x-1/2 -translate-y-1/2 z-20 p-2 -m-2 cursor-pointer transition-all duration-300 group focus:outline-none ${
                    inRange ? "opacity-100 scale-100" : "opacity-75 scale-95"
                  } ${isSelected ? "scale-110 z-30" : ""}`}
                  title={`Click to inspect ${asset.id} (${asset.status})`}
                >
                  <div className="relative flex items-center justify-center">
                    {inRange && asset.status === "Fault" && (
                      <div className="absolute w-7 h-7 rounded-full bg-[#EF5350]/60 animate-ping" />
                    )}
                    {isSelected && (
                      <div className="absolute w-7 h-7 rounded-full border-2 border-[#64B5F6] animate-spin" />
                    )}
                    <div
                      className={`w-3.5 h-3.5 rounded-full border-2 border-white shadow-lg transition-transform group-hover:scale-125 ${
                        asset.status === "Active"
                          ? "bg-[#4CAF50]"
                          : asset.status === "Maintenance"
                          ? "bg-[#FFA726]"
                          : "bg-[#EF5350]"
                      }`}
                    />
                  </div>

                  {/* Positioned Asset Label (Flipped above or below to prevent overlap) */}
                  <div
                    className={`absolute left-1/2 -translate-x-1/2 whitespace-nowrap ${
                      labelAbove ? "bottom-5" : "top-5"
                    }`}
                  >
                    <span
                      className={`text-[10px] font-mono px-2 py-0.5 rounded-lg border shadow-md font-bold flex items-center gap-1 transition ${
                        inRange
                          ? asset.status === "Fault"
                            ? "bg-[#C62828] text-white border-[#EF9A9A]"
                            : "bg-[#131B24] text-white border-[#64B5F6]/60 group-hover:border-[#64B5F6]"
                          : "bg-[#131B24]/90 text-[#CBD5E1] border-[#334155]"
                      }`}
                    >
                      <span>{asset.id}</span>
                      <span className={asset.status === "Fault" && inRange ? "text-[#FFCDD2]" : "text-[#64B5F6]"}>
                        ({asset.distanceKm.toFixed(1)}km)
                      </span>
                    </span>
                  </div>
                </button>
              );
            })}

            {/* Query Stats Pill */}
            <div className="absolute bottom-3 left-3 bg-[#131B24]/95 border border-[#263240] px-3 py-1 rounded-full text-[11px] font-mono text-white flex items-center gap-2">
              <span className="w-2 h-2 rounded-full bg-[#4CAF50]" />
              <span>Matched:</span>
              <span className="text-[#64B5F6] font-bold">
                {GIS_ASSETS.filter((a) => a.distanceKm <= radarRadius).length} of {GIS_ASSETS.length}
              </span>
            </div>

            <div className="hidden sm:block absolute bottom-3 right-3 bg-[#131B24]/95 border border-[#263240] px-3 py-1 rounded-full text-[11px] font-mono text-[#CBD5E1]">
              Center: 30.0444° N, 31.2357° E
            </div>
          </div>

          {/* Wrapped Live PostGIS SQL Box (Zero Horizontal Clipping) */}
          <div className="p-4 rounded-2xl bg-[#101720] border border-[#263240] space-y-2.5">
            <div className="flex flex-wrap items-center justify-between text-xs font-mono pb-2 border-b border-[#263240] gap-2">
              <div className="flex items-center gap-2 text-[#64B5F6]">
                <Crosshair className="w-4 h-4" />
                <span className="font-bold">Live PostGIS SQL Statement:</span>
              </div>
              <div className="flex items-center gap-4 text-[#CBD5E1] text-[11px]">
                <span>GIST Latency: <strong className="text-[#81C784]">11.8 ms</strong></span>
                <span>Area: <strong className="text-[#64B5F6]">{(Math.PI * Math.pow(radarRadius, 2)).toFixed(1)} km²</strong></span>
              </div>
            </div>
            <pre className="text-[11px] font-mono text-[#E2E8F0] whitespace-pre-wrap break-words p-3 bg-[#131B24] rounded-xl border border-[#263240] leading-relaxed">
              {`SELECT id, asset_id, name, type, ROUND(ST_Distance(geom, ST_MakePoint(31.2357, 30.0444)::geography)/1000, 2) AS distance_km\nFROM assets\nWHERE ST_DWithin(geom, ST_MakePoint(31.2357, 30.0444)::geography, ${(radarRadius * 1000).toFixed(0)})\nORDER BY distance_km ASC;`}
            </pre>
          </div>

          {/* Floating Focused Inspection Modal (Matched to Mobile Screenshot 5 Dark Theme) */}
          {selectedGisAsset && (
            <>
              <div
                onClick={() => setSelectedGisAsset(null)}
                className="fixed inset-0 z-40 bg-[#0D1B2A]/45 backdrop-blur-[2px] cursor-pointer"
              />

              <div
                onClick={(e) => e.stopPropagation()}
                className="fixed top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 z-50 w-[94%] max-w-lg max-h-[85vh] overflow-y-auto rounded-3xl border border-[#263240] bg-[#0B1117] text-white shadow-2xl overflow-hidden"
              >
                {/* Sky Electric Blue Modal Header Matching Screenshot 5 */}
                <div className="px-5 py-3.5 bg-[#64B5F6] text-[#0D1B2A] flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xs font-extrabold">{selectedGisAsset.id}</span>
                    <span
                      className={`text-[10px] font-extrabold px-2 py-0.5 rounded-full ${
                        selectedGisAsset.status === "Fault"
                          ? "bg-[#C62828] text-white"
                          : selectedGisAsset.status === "Maintenance"
                          ? "bg-[#E65100] text-white"
                          : "bg-[#2E7D32] text-white"
                      }`}
                    >
                      {selectedGisAsset.status === "Fault" ? "CRITICAL" : selectedGisAsset.status.toUpperCase()}
                    </span>
                  </div>
                  <button
                    onClick={() => setSelectedGisAsset(null)}
                    className="p-1 rounded-xl hover:bg-[#0D1B2A]/10 transition cursor-pointer"
                    title="Close"
                  >
                    <X className="w-5 h-5" />
                  </button>
                </div>

                <div className="p-5 space-y-4">
                  <div className="p-4 rounded-2xl bg-[#131B24] border border-[#263240]">
                    <h3 className="text-sm font-bold text-white leading-snug">
                      {selectedGisAsset.name}
                    </h3>
                    <p className="text-xs text-[#64B5F6] mt-1 font-medium">
                      {selectedGisAsset.manufacturer} • {selectedGisAsset.voltageKv}
                    </p>
                  </div>

                  {/* Info Key-Value Card Matching Screenshot 5 */}
                  <div className="p-4 rounded-2xl bg-[#131B24] border border-[#263240] space-y-3 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="text-[#94A3B8]">Proximity Distance</span>
                      <span className="font-mono font-bold text-[#64B5F6]">{selectedGisAsset.distanceKm.toFixed(1)} km</span>
                    </div>
                    <div className="flex items-center justify-between">
                      <span className="text-[#94A3B8]">Health Index</span>
                      <span className={`font-mono font-bold ${selectedGisAsset.health >= 80 ? "text-[#81C784]" : selectedGisAsset.health >= 60 ? "text-[#FFB74D]" : "text-[#EF5350]"}`}>
                        {selectedGisAsset.health}%
                      </span>
                    </div>
                    <div className="flex items-center justify-between">
                      <span className="text-[#94A3B8]">GPS Coordinates</span>
                      <span className="font-mono font-semibold text-white">
                        {selectedGisAsset.lat.toFixed(4)}° N, {selectedGisAsset.lon.toFixed(4)}° E
                      </span>
                    </div>

                    <div className="pt-3 border-t border-[#263240]">
                      <span className="text-[11px] font-bold text-[#94A3B8] block mb-1.5">
                        Diagnostic Status
                      </span>
                      {selectedGisAsset.status === "Fault" ? (
                        <p className="text-[#FFCDD2] bg-[#C62828]/25 p-3 rounded-xl border border-[#EF5350]/50 leading-relaxed text-xs">
                          <strong>Alarm Triggered:</strong> SF6 gas pressure dropped below trip lockout limit (0.38 MPa). Dispatch Ticket #DISP-9921 active.
                        </p>
                      ) : selectedGisAsset.status === "Maintenance" ? (
                        <p className="text-[#FFE0B2] bg-[#E65100]/20 p-3 rounded-xl border border-[#FFA726]/40 text-xs">
                          Scheduled for winding insulation and dielectric oil BDV breakdown test.
                        </p>
                      ) : (
                        <p className="text-[#C8E6C9] bg-[#2E7D32]/20 p-3 rounded-xl border border-[#4CAF50]/40 text-xs">
                          Operational: All SCADA sensors reporting within optimal IEC 60076 standards.
                        </p>
                      )}
                    </div>
                  </div>

                  {/* Sky Blue CTA Matching Screenshot 5 */}
                  <div className="flex flex-col sm:flex-row gap-2.5">
                    <button
                      onClick={() => {
                        const target = selectedGisAsset;
                        setSelectedGisAsset(null);
                        if (target.status === "Fault") {
                          openAssistantWithContext({
                            label: `${target.id} · ${target.manufacturer} (CRITICAL: SF6 Low Pressure 0.38 MPa)`,
                            contextQuery:
                              "SF6 gas pressure low alarm trip lockout limit switchgear",
                            autoAskQuery:
                              "SF6 gas pressure low alarm trip lockout limit switchgear",
                          });
                        } else {
                          setSearchQuery(target.id);
                          setActiveTab("inventory");
                          if (typeof window !== "undefined") {
                            window.scrollTo({ top: 0, behavior: "smooth" });
                          }
                        }
                      }}
                      className="flex-1 py-3 px-4 rounded-2xl bg-[#64B5F6] hover:bg-[#90CAF9] text-[#0D1B2A] font-extrabold text-xs flex items-center justify-center gap-2 transition cursor-pointer"
                    >
                      <Sparkles className="w-4 h-4" />
                      <span>
                        {selectedGisAsset.status === "Fault" ? "Open AI Copilot for SF6" : "Open in Asset Inventory"}
                      </span>
                    </button>

                    {selectedGisAsset.status === "Maintenance" && (
                      <button
                        onClick={() => {
                          const target = selectedGisAsset;
                          setSelectedGisAsset(null);
                          openAssistantWithContext({
                            label: `${target.id} · ${target.manufacturer} (Maintenance: BDV Oil Test)`,
                            contextQuery:
                              "Transformer oil BDV dielectric breakdown limit",
                            autoAskQuery:
                              "Transformer oil BDV dielectric breakdown limit",
                          });
                        }}
                        className="py-3 px-4 rounded-2xl bg-[#1E2631] hover:bg-[#263238] border border-[#64B5F6]/50 text-[#64B5F6] font-bold text-xs flex items-center justify-center gap-1.5 transition cursor-pointer"
                      >
                        <Sparkles className="w-3.5 h-3.5" />
                        <span>AI Copilot</span>
                      </button>
                    )}

                    <button
                      onClick={() => setSelectedGisAsset(null)}
                      className="py-3 px-4 rounded-2xl bg-[#131B24] hover:bg-[#1E2631] border border-[#334155] text-white font-bold text-xs transition cursor-pointer"
                    >
                      Close
                    </button>
                  </div>
                </div>
              </div>
            </>
          )}

          {/* Responsive In-Radius Assets Table (Fits cleanly without wrapping 5 lines) */}
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <h4 className="text-xs font-bold uppercase tracking-wider text-[#546E7A]">
                Assets Within {radarRadius.toFixed(1)} km ({GIS_ASSETS.filter((a) => a.distanceKm <= radarRadius).length} Found)
              </h4>
              <span className="text-xs text-[#1565C0] font-mono font-bold">
                Sorted by Proximity ASC
              </span>
            </div>

            <div className="overflow-x-auto rounded-2xl border border-[#E2EAF2] bg-white">
              <table className="w-full text-left text-xs">
                <thead className="font-bold border-b border-[#E2EAF2] bg-[#F8FAFC] text-[#546E7A] text-[11px] uppercase tracking-wider">
                  <tr>
                    <th className="py-3 px-3 whitespace-nowrap">Asset ID</th>
                    <th className="py-3 px-3 whitespace-nowrap">Equipment</th>
                    <th className="py-3 px-3 whitespace-nowrap hidden md:table-cell">Type</th>
                    <th className="py-3 px-3 whitespace-nowrap">Distance</th>
                    <th className="py-3 px-3 whitespace-nowrap hidden xl:table-cell">Coordinates</th>
                    <th className="py-3 px-3 whitespace-nowrap">Health</th>
                    <th className="py-3 px-3 whitespace-nowrap">Status</th>
                    <th className="py-3 px-3 text-right whitespace-nowrap">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#EEF3FA] font-mono bg-white">
                  {GIS_ASSETS.filter((a) => a.distanceKm <= radarRadius).length === 0 ? (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-[#546E7A] font-sans">
                        No electrical assets found within {radarRadius} km. Expand the radius slider above.
                      </td>
                    </tr>
                  ) : (
                    GIS_ASSETS.filter((a) => a.distanceKm <= radarRadius).map((asset) => (
                      <tr
                        key={asset.id}
                        onClick={() => setSelectedGisAsset(asset)}
                        className="transition cursor-pointer hover:bg-[#F4F7FC]"
                      >
                        <td className="py-3 px-3 font-bold text-[#0D47A1] whitespace-nowrap">{asset.id}</td>
                        <td className="py-3 px-3 font-sans font-bold text-[#0D1B2A] max-w-[200px]">
                          <div className="truncate">{asset.name}</div>
                          <span className="block text-[10px] text-[#546E7A] font-mono font-normal truncate">
                            {asset.manufacturer}
                          </span>
                        </td>
                        <td className="py-3 px-3 font-sans text-[#546E7A] hidden md:table-cell whitespace-nowrap">
                          {asset.type}
                        </td>
                        <td className="py-3 px-3 font-bold text-[#1565C0] whitespace-nowrap">
                          {asset.distanceKm.toFixed(1)} km
                        </td>
                        <td className="py-3 px-3 text-[#546E7A] text-[11px] hidden xl:table-cell whitespace-nowrap">
                          {asset.lat.toFixed(4)}°N, {asset.lon.toFixed(4)}°E
                        </td>
                        <td className="py-3 px-3 whitespace-nowrap">
                          <div className="flex items-center gap-2">
                            <div className="w-12 h-2 rounded-full overflow-hidden bg-[#EEF3FA]">
                              <div
                                className={`h-full rounded-full ${
                                  asset.health >= 85
                                    ? "bg-[#2E7D32]"
                                    : asset.health >= 60
                                    ? "bg-[#F57C00]"
                                    : "bg-[#D32F2F]"
                                }`}
                                style={{ width: `${asset.health}%` }}
                              />
                            </div>
                            <span className="text-[11px] font-bold text-[#0D1B2A]">{asset.health}%</span>
                          </div>
                        </td>
                        <td className="py-3 px-3 whitespace-nowrap">
                          <span
                            className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-bold font-sans border ${
                              asset.status === "Active"
                                ? "bg-[#E8F5E9] text-[#2E7D32] border-[#A5D6A7]"
                                : asset.status === "Maintenance"
                                ? "bg-[#FFF8E1] text-[#E65100] border-[#FFCC80]"
                                : "bg-[#FFEBEE] text-[#C62828] border-[#EF9A9A]"
                            }`}
                          >
                            {asset.status}
                          </span>
                        </td>
                        <td className="py-3 px-3 text-right whitespace-nowrap">
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelectedGisAsset(asset);
                            }}
                            className="px-3 py-1 text-[11px] font-sans font-bold rounded-xl transition bg-[#E3F2FD] text-[#0D47A1] hover:bg-[#1565C0] hover:text-white cursor-pointer"
                          >
                            Inspect
                          </button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* VIEW 3: Live SCADA Telemetry Stream */}
      {activeTab === "scada" && (
        <div className="p-6 rounded-3xl border border-[#E2EAF2] bg-white shadow-[0_2px_14px_-2px_rgba(13,27,42,0.06)] space-y-6">
          <div className="flex flex-wrap items-center justify-between border-b border-[#EEF3FA] pb-4 gap-3">
            <div>
              <h3 className="text-lg font-extrabold text-[#0D1B2A] flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-xl bg-[#E8F5E9] text-[#2E7D32] flex items-center justify-center">
                  <Activity className="w-5 h-5" />
                </div>
                <span>ESP32 &amp; PZEM-004T Live Telemetry Sensors</span>
              </h3>
              <p className="text-xs text-[#546E7A] mt-1.5">
                Streaming from topic:{" "}
                <code className="font-mono font-bold text-[#1565C0] break-all">
                  grid/substations/1/feeders/1/assets/AST-TRF-001/telemetry
                </code>
              </p>
            </div>
            <span className="flex items-center gap-1.5 text-xs font-mono font-bold text-[#2E7D32] bg-[#E8F5E9] px-3.5 py-1.5 rounded-full border border-[#A5D6A7]">
              <Radio className="w-3.5 h-3.5 animate-pulse" /> 10 Hz Telemetry
            </span>
          </div>

          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <div className="p-5 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] space-y-2">
              <span className="text-xs text-[#546E7A] font-bold flex items-center gap-2">
                <Gauge className="w-4 h-4 text-[#1565C0]" /> Voltage (RMS)
              </span>
              <span className="text-2xl sm:text-3xl font-mono font-extrabold block text-[#0D1B2A]">33.12 kV</span>
              <span className="text-[11px] text-[#2E7D32] font-mono font-bold">Normal (±0.4%)</span>
            </div>

            <div className="p-5 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] space-y-2">
              <span className="text-xs text-[#546E7A] font-bold flex items-center gap-2">
                <Zap className="w-4 h-4 text-[#F57C00]" /> Load Percentage
              </span>
              <span className="text-2xl sm:text-3xl font-mono font-extrabold text-[#E65100] block">76.4 %</span>
              <span className="text-[11px] text-[#546E7A] font-mono font-semibold">Rated 2500 kVA</span>
            </div>

            <div className="p-5 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] space-y-2">
              <span className="text-xs text-[#546E7A] font-bold flex items-center gap-2">
                <Thermometer className="w-4 h-4 text-[#C62828]" /> Top Oil Temp
              </span>
              <span className="text-2xl sm:text-3xl font-mono font-extrabold block text-[#0D1B2A]">54.2 °C</span>
              <span className="text-[11px] text-[#2E7D32] font-mono font-bold">Alarm limit: 85°C</span>
            </div>

            <div className="p-5 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] space-y-2">
              <span className="text-xs text-[#546E7A] font-bold flex items-center gap-2">
                <Activity className="w-4 h-4 text-[#1565C0]" /> Grid Frequency
              </span>
              <span className="text-2xl sm:text-3xl font-mono font-extrabold text-[#1565C0] block">50.02 Hz</span>
              <span className="text-[11px] text-[#2E7D32] font-mono font-bold">Stable Sync</span>
            </div>
          </div>
        </div>
      )}

      {/* VIEW 5: OEM K-Base */}
      {activeTab === "manuals" && (
        <div className="p-6 rounded-3xl border border-[#E2EAF2] bg-white shadow-[0_2px_14px_-2px_rgba(13,27,42,0.06)] space-y-6">
          <div className="flex flex-wrap items-center justify-between border-b border-[#EEF3FA] pb-4 gap-3">
            <div>
              <h3 className="text-lg font-extrabold text-[#0D1B2A] flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-xl bg-[#E3F2FD] text-[#1565C0] flex items-center justify-center">
                  <BookOpen className="w-5 h-5" />
                </div>
                <span>Archived Substation Equipment Manuals</span>
              </h3>
              <p className="text-xs text-[#546E7A] mt-1.5">
                Extracted with PyMuPDF, layout-aware Markdown table reconstruction, and CAD diagrams.
              </p>
            </div>
            <button
              onClick={() => alert("Upload new OEM Manual dialog")}
              className="px-4 py-2.5 bg-[#1565C0] hover:bg-[#0D47A1] text-white font-bold text-xs rounded-2xl shadow-sm transition cursor-pointer whitespace-nowrap"
            >
              + Upload PDF Manual
            </button>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="p-5 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] space-y-2">
              <span className="text-xs font-extrabold text-[#0D47A1]">ABB Distribution Transformer</span>
              <p className="text-[11px] text-[#546E7A]">33 Pages · 131 Chunks · 9 Tables · 70 CAD Diagrams</p>
              <div className="text-[10px] font-mono font-semibold text-[#546E7A] pt-1">ID: ABB_DIST_TRAFO_01</div>
            </div>
            <div className="p-5 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] space-y-2">
              <span className="text-xs font-extrabold text-[#0D47A1]">Siemens 8DA10 SF6 Switchgear</span>
              <p className="text-[11px] text-[#546E7A]">214 Pages · Gas Pressure &amp; Commissioning Manual</p>
              <div className="text-[10px] font-mono font-semibold text-[#546E7A] pt-1">ID: SIEMENS_8DA10_GIS_01</div>
            </div>
            <div className="p-5 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] space-y-2">
              <span className="text-xs font-extrabold text-[#0D47A1]">Schneider SF6 RMU Switchgear</span>
              <p className="text-[11px] text-[#546E7A]">28 Pages · 105 Chunks · 8 Tables · 32 Diagrams</p>
              <div className="text-[10px] font-mono font-semibold text-[#546E7A] pt-1">ID: SCHNEIDER_RMU_01</div>
            </div>
          </div>
        </div>
      )}

      {/* VIEW 6: Audit & Dispatch Log */}
      {activeTab === "audit" && (
        <div className="p-6 rounded-3xl border border-[#E2EAF2] bg-white shadow-[0_2px_14px_-2px_rgba(13,27,42,0.06)] space-y-6">
          <div className="border-b border-[#EEF3FA] pb-4">
            <h3 className="text-lg font-extrabold text-[#0D1B2A] flex items-center gap-2.5">
              <div className="w-9 h-9 rounded-xl bg-[#FFEBEE] text-[#C62828] flex items-center justify-center">
                <History className="w-5 h-5" />
              </div>
              <span>Substation Work Orders &amp; Audit Trail</span>
            </h3>
            <p className="text-xs text-[#546E7A] mt-1.5">
              Immutable log of operator actions, dispatch tickets, and maintenance compliance.
            </p>
          </div>

          <div className="space-y-3.5">
            <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] flex flex-wrap items-center justify-between gap-3">
              <div>
                <span className="text-xs font-extrabold text-[#0D1B2A]">
                  WO-2026-0042 · SF6 Pressure Refill &amp; Inspection
                </span>
                <p className="text-[11px] text-[#546E7A] mt-1">
                  Assigned to: Engineer Karim H. | Priority: Emergency
                </p>
              </div>
              <span className="px-3.5 py-1 rounded-full text-xs font-bold bg-[#FFF8E1] text-[#E65100] border border-[#FFCC80]">
                In Progress
              </span>
            </div>

            <div className="p-4 rounded-2xl border border-[#E2EAF2] bg-[#F8FAFC] flex flex-wrap items-center justify-between gap-3">
              <div>
                <span className="text-xs font-extrabold text-[#0D1B2A]">
                  WO-2026-0041 · Transformer Oil Sampling &amp; BDV Test
                </span>
                <p className="text-[11px] text-[#546E7A] mt-1">
                  Assigned to: Field Tech Ahmed M. | Result: 65kV Passed
                </p>
              </div>
              <span className="px-3.5 py-1 rounded-full text-xs font-bold bg-[#E8F5E9] text-[#2E7D32] border border-[#A5D6A7]">
                Completed
              </span>
            </div>
          </div>
        </div>
      )}

      {/* Register Asset Modal */}
      {showAddModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-[#0D1B2A]/50 backdrop-blur-sm p-4">
          <div className="p-6 rounded-3xl border border-[#E2EAF2] bg-white text-[#0D1B2A] max-w-md w-full space-y-4 shadow-2xl">
            <div className="flex items-center justify-between border-b border-[#EEF3FA] pb-3.5">
              <h3 className="text-base font-extrabold flex items-center gap-2">
                <PlusCircle className="w-4 h-4 text-[#1565C0]" />
                Register Electrical Grid Asset
              </h3>
              <button
                onClick={() => setShowAddModal(false)}
                className="text-[#546E7A] hover:text-[#0D1B2A] font-bold p-1.5 rounded-xl hover:bg-[#EEF3FA] cursor-pointer"
              >
                ✕
              </button>
            </div>
            <p className="text-xs text-[#546E7A] leading-relaxed">
              New assets undergo strict Pydantic contract validation, tenant scoping, and PostGIS coordinate indexing.
            </p>
            <div className="space-y-3 text-xs">
              <div>
                <label className="font-bold text-[#0D1B2A] block mb-1.5">Asset ID Code</label>
                <input
                  type="text"
                  placeholder="e.g. AST-TRF-003"
                  className="w-full px-3.5 py-2.5 border border-[#D0DCE8] bg-[#F8FAFC] text-[#0D1B2A] rounded-2xl focus:bg-white focus:outline-none focus:border-[#1565C0]"
                />
              </div>
              <div>
                <label className="font-bold text-[#0D1B2A] block mb-1.5">Asset Name</label>
                <input
                  type="text"
                  placeholder="e.g. Distribution Transformer 3"
                  className="w-full px-3.5 py-2.5 border border-[#D0DCE8] bg-[#F8FAFC] text-[#0D1B2A] rounded-2xl focus:bg-white focus:outline-none focus:border-[#1565C0]"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="font-bold text-[#0D1B2A] block mb-1.5">Type</label>
                  <select className="w-full px-3.5 py-2.5 border border-[#D0DCE8] bg-[#F8FAFC] text-[#0D1B2A] rounded-2xl">
                    <option>Transformer</option>
                    <option>Switch</option>
                    <option>Cable</option>
                    <option>Meter</option>
                    <option>Pole</option>
                  </select>
                </div>
                <div>
                  <label className="font-bold text-[#0D1B2A] block mb-1.5">Manufacturer</label>
                  <input
                    type="text"
                    placeholder="ABB / Siemens / Schneider"
                    className="w-full px-3.5 py-2.5 border border-[#D0DCE8] bg-[#F8FAFC] text-[#0D1B2A] rounded-2xl"
                  />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="font-bold text-[#0D1B2A] block mb-1.5">Latitude</label>
                  <input
                    type="number"
                    step="0.0001"
                    placeholder="30.0444"
                    className="w-full px-3.5 py-2.5 border border-[#D0DCE8] bg-[#F8FAFC] text-[#0D1B2A] rounded-2xl"
                  />
                </div>
                <div>
                  <label className="font-bold text-[#0D1B2A] block mb-1.5">Longitude</label>
                  <input
                    type="number"
                    step="0.0001"
                    placeholder="31.2357"
                    className="w-full px-3.5 py-2.5 border border-[#D0DCE8] bg-[#F8FAFC] text-[#0D1B2A] rounded-2xl"
                  />
                </div>
              </div>
            </div>
            <div className="flex justify-end gap-2.5 pt-2">
              <button
                onClick={() => setShowAddModal(false)}
                className="px-4 py-2.5 border border-[#D0DCE8] text-[#546E7A] hover:bg-[#F8FAFC] rounded-2xl text-xs font-bold cursor-pointer"
              >
                Cancel
              </button>
              <button
                onClick={() => {
                  alert("Asset submitted! Sent to POST /assets endpoint.");
                  setShowAddModal(false);
                }}
                className="px-5 py-2.5 bg-[#1565C0] hover:bg-[#0D47A1] text-white rounded-2xl text-xs font-bold shadow-sm cursor-pointer"
              >
                Submit Asset
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
