"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  Layers,
  MapPin,
  Radio,
  RefreshCw,
  ShieldAlert,
  X,
  Zap,
} from "lucide-react";
import {
  fetchSubstationDetail,
  fetchSubstations,
  SubstationDetail,
  SubstationItem,
} from "../../lib/api/substations";
import { useDashboard } from "../layout/DashboardContext";

export function SubstationsPanel() {
  const { selectedSubstationId, setSelectedSubstationId, setActiveTab } =
    useDashboard();
  const [substations, setSubstations] = useState<SubstationItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [detail, setDetail] = useState<SubstationDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const loadSubstations = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await fetchSubstations();
      setSubstations(list);
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to load substations."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSubstations();
  }, [loadSubstations]);

  const handleInspect = async (id: number) => {
    setLoadingDetail(true);
    try {
      const data = await fetchSubstationDetail(id);
      setDetail(data);
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Unable to load substation details."
      );
    } finally {
      setLoadingDetail(false);
    }
  };

  return (
    <div className="space-y-5" data-testid="substations-panel">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-lg font-extrabold text-[#14243A]">
            Authorized Substations &amp; Zones
          </h3>
          <p className="text-xs text-[#526174]">
            Select an active substation scope or inspect regional feeders and equipment distribution.
          </p>
        </div>

        <div className="flex items-center gap-2">
          {selectedSubstationId !== undefined && (
            <button
              type="button"
              onClick={() => setSelectedSubstationId(undefined)}
              className="px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#14243A] cursor-pointer"
            >
              Show All Substations
            </button>
          )}
          <button
            type="button"
            onClick={() => void loadSubstations()}
            disabled={loading}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#14243A] cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="p-4 rounded-2xl border border-[#FCA5A5] bg-[#FEE2E2] text-[#B91C1C] text-xs font-semibold flex items-center gap-2"
        >
          <ShieldAlert className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {loading && substations.length === 0 ? (
        <div className="p-10 rounded-2xl border border-[#DCE3EC] bg-white text-center text-xs text-[#526174]">
          Loading authorized substations...
        </div>
      ) : substations.length === 0 ? (
        <div className="p-10 rounded-2xl border border-[#DCE3EC] bg-white text-center text-xs text-[#526174]">
          No substations are currently available within your assigned scope.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {substations.map((sub) => {
            const isSelected = selectedSubstationId === sub.id;
            return (
              <div
                key={sub.id}
                className={`p-6 rounded-2xl border bg-white shadow-sm space-y-4 transition ${
                  isSelected
                    ? "border-[#1769C2] ring-2 ring-[#1769C2]/15"
                    : "border-[#DCE3EC]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="px-3 py-1 rounded-full text-xs font-mono font-bold bg-[#E8F1FB] text-[#123D78]">
                    {sub.code}
                  </span>
                  <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-[#DCFCE7] text-[#15803D]">
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    {sub.status}
                  </span>
                </div>

                <div>
                  <h4 className="text-base font-extrabold text-[#14243A]">
                    {sub.name}
                  </h4>
                  <p className="text-xs text-[#526174] mt-1 flex items-center gap-1.5">
                    <MapPin className="w-3.5 h-3.5 text-[#1769C2]" />
                    <span>{sub.location}</span>
                  </p>
                </div>

                <div className="grid grid-cols-3 gap-3 pt-2 border-t border-[#E5EBF3] text-xs">
                  <div className="p-3 rounded-xl bg-[#F3F6FA]">
                    <span className="text-[10px] text-[#526174] font-semibold block">
                      Voltage Class
                    </span>
                    <span className="font-extrabold text-[#14243A] font-mono">
                      {sub.voltage_level_kv} kV
                    </span>
                  </div>
                  <div className="p-3 rounded-xl bg-[#F3F6FA]">
                    <span className="text-[10px] text-[#526174] font-semibold block">
                      Feeders
                    </span>
                    <span className="font-extrabold text-[#14243A]">
                      {sub.feeder_count}
                    </span>
                  </div>
                  <div className="p-3 rounded-xl bg-[#F3F6FA]">
                    <span className="text-[10px] text-[#526174] font-semibold block">
                      Assets
                    </span>
                    <span className="font-extrabold text-[#1769C2]">
                      {sub.asset_count}
                    </span>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => void handleInspect(sub.id)}
                    disabled={loadingDetail}
                    className="px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#14243A] cursor-pointer"
                  >
                    Substation Details
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedSubstationId(sub.id);
                      setActiveTab("inventory");
                    }}
                    className="px-3.5 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white text-xs font-bold inline-flex items-center gap-1.5 cursor-pointer"
                  >
                    <Layers className="w-3.5 h-3.5" />
                    <span>{isSelected ? "Active Zone · View Assets" : "Select & View Assets"}</span>
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Substation Detail Modal */}
      {detail && (
        <div
          onClick={() => setDetail(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#14243A]/50 backdrop-blur-sm p-4"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-lg rounded-3xl border border-[#DCE3EC] bg-white text-[#14243A] shadow-2xl overflow-hidden"
          >
            <div className="px-6 py-4 bg-[#123D78] text-white flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <Radio className="w-4 h-4 text-[#93C5FD]" />
                <span className="font-extrabold text-sm">
                  {detail.name} ({detail.code})
                </span>
              </div>
              <button
                type="button"
                onClick={() => setDetail(null)}
                aria-label="Close substation details"
                className="p-1 rounded-lg hover:bg-white/15 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 space-y-4 text-xs">
              <div className="grid grid-cols-2 gap-3">
                <div className="p-3 rounded-xl bg-[#F3F6FA]">
                  <span className="text-[#526174] block">Voltage Rating</span>
                  <span className="font-extrabold text-[#14243A]">
                    {detail.voltage_level_kv} kV
                  </span>
                </div>
                <div className="p-3 rounded-xl bg-[#F3F6FA]">
                  <span className="text-[#526174] block">Registered Assets</span>
                  <span className="font-extrabold text-[#1769C2]">
                    {detail.asset_count}
                  </span>
                </div>
                <div className="p-3 rounded-xl bg-[#F3F6FA] col-span-2">
                  <span className="text-[#526174] block">Location</span>
                  <span className="font-bold text-[#14243A]">{detail.location}</span>
                </div>
              </div>

              <div className="space-y-2">
                <h5 className="font-extrabold text-[#14243A] flex items-center gap-1.5">
                  <Zap className="w-3.5 h-3.5 text-[#1769C2]" />
                  <span>Feeders ({detail.feeders.length})</span>
                </h5>
                {detail.feeders.length === 0 ? (
                  <p className="text-[#526174] p-3 rounded-xl bg-[#F8FAFC] border border-[#DCE3EC]">
                    No individual distribution feeders registered for this substation yet.
                  </p>
                ) : (
                  <div className="space-y-2">
                    {detail.feeders.map((f) => (
                      <div
                        key={f.id}
                        className="p-3 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] flex items-center justify-between"
                      >
                        <div>
                          <div className="font-bold text-[#14243A]">{f.name}</div>
                          <div className="text-[11px] font-mono text-[#526174]">
                            {f.code} · {f.voltage_level_kv} kV
                          </div>
                        </div>
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-[#DCFCE7] text-[#15803D]">
                          {f.status}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
