"use client";

import React, { useEffect, useState } from "react";
import { AlertCircle, PlusCircle, Save, X } from "lucide-react";
import {
  Asset,
  AssetStatus,
  AssetType,
  createAsset,
  updateAsset,
} from "../../lib/api/assets";
import { ApiError } from "../../lib/api/client";
import { SubstationItem } from "../../lib/api/substations";

interface AssetFormModalProps {
  mode: "create" | "edit";
  initialAsset?: Asset | null;
  substations: SubstationItem[];
  defaultSubstationId?: number;
  onClose: () => void;
  onSaved: (saved: Asset) => void;
}

const ASSET_TYPES: AssetType[] = [
  "Transformer",
  "Switch",
  "Cable",
  "Meter",
  "Pole",
];

const ASSET_STATUSES: AssetStatus[] = [
  "Active",
  "Maintenance",
  "Fault",
  "Decommissioned",
];

export function AssetFormModal({
  mode,
  initialAsset,
  substations,
  defaultSubstationId,
  onClose,
  onSaved,
}: AssetFormModalProps) {
  const [assetCode, setAssetCode] = useState(initialAsset?.asset_id ?? "");
  const [name, setName] = useState(initialAsset?.name ?? "");
  const [assetType, setAssetType] = useState<AssetType>(
    initialAsset?.asset_type ?? "Transformer"
  );
  const [manufacturer, setManufacturer] = useState(
    initialAsset?.manufacturer ?? ""
  );
  const [modelNumber, setModelNumber] = useState(
    initialAsset?.model_number ?? ""
  );
  const [serialNumber, setSerialNumber] = useState(
    initialAsset?.serial_number ?? ""
  );
  const [capacityKva, setCapacityKva] = useState(
    initialAsset?.capacity_kva !== undefined ? String(initialAsset.capacity_kva) : ""
  );
  const [voltageKv, setVoltageKv] = useState(
    initialAsset?.voltage_rating_kv !== undefined
      ? String(initialAsset.voltage_rating_kv)
      : ""
  );
  const [status, setStatus] = useState<AssetStatus>(
    initialAsset?.status ?? "Active"
  );
  const [healthScore, setHealthScore] = useState(
    initialAsset?.health_score !== undefined ? String(initialAsset.health_score) : "100"
  );
  const [substationId, setSubstationId] = useState<number>(
    initialAsset?.substation_id ??
      defaultSubstationId ??
      substations[0]?.id ??
      1
  );
  const [latitude, setLatitude] = useState(
    initialAsset?.location?.latitude !== undefined
      ? String(initialAsset.location.latitude)
      : mode === "create"
        ? "30.0444"
        : ""
  );
  const [longitude, setLongitude] = useState(
    initialAsset?.location?.longitude !== undefined
      ? String(initialAsset.location.longitude)
      : mode === "create"
        ? "31.2357"
        : ""
  );
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!initialAsset && substations.length > 0 && !substationId) {
      setSubstationId(defaultSubstationId ?? substations[0].id);
    }
  }, [initialAsset, substations, defaultSubstationId, substationId]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);

    if (mode === "create" && assetCode.trim().length < 3) {
      setErrorMsg("Asset ID Code must be at least 3 characters.");
      return;
    }
    if (name.trim().length < 2 || manufacturer.trim().length < 2) {
      setErrorMsg("Asset Name and Manufacturer must each be at least 2 characters.");
      return;
    }

    const parsedHealth = Number(healthScore);
    if (Number.isNaN(parsedHealth) || parsedHealth < 0 || parsedHealth > 100) {
      setErrorMsg("Health Score must be between 0 and 100.");
      return;
    }

    const latStr = latitude.trim();
    const lonStr = longitude.trim();
    const lat = Number(latStr);
    const lon = Number(lonStr);
    const hasPartialCoords = (latStr !== "" && lonStr === "") || (latStr === "" && lonStr !== "");
    if (hasPartialCoords) {
      setErrorMsg("Please provide both Latitude and Longitude coordinates.");
      return;
    }
    const hasValidCoords = latStr !== "" && lonStr !== "";
    if (hasValidCoords) {
      if (Number.isNaN(lat) || lat < -90 || lat > 90) {
        setErrorMsg("Latitude must be between -90 and 90.");
        return;
      }
      if (Number.isNaN(lon) || lon < -180 || lon > 180) {
        setErrorMsg("Longitude must be between -180 and 180.");
        return;
      }
    }

    setSaving(true);
    try {
      let saved: Asset;
      if (mode === "create") {
        saved = await createAsset({
          asset_id: assetCode.trim(),
          name: name.trim(),
          asset_type: assetType,
          manufacturer: manufacturer.trim(),
          ...(modelNumber.trim() ? { model_number: modelNumber.trim() } : {}),
          ...(serialNumber.trim() ? { serial_number: serialNumber.trim() } : {}),
          ...(capacityKva.trim() ? { capacity_kva: Number(capacityKva) } : {}),
          ...(voltageKv.trim() ? { voltage_rating_kv: Number(voltageKv) } : {}),
          status,
          health_score: parsedHealth,
          substation_id: substationId,
          ...(hasValidCoords
            ? {
                location: {
                  name: `${name.trim()} Site`,
                  latitude: lat,
                  longitude: lon,
                },
              }
            : {}),
        });
      } else {
        if (!initialAsset) return;
        saved = await updateAsset(initialAsset.id, {
          name: name.trim(),
          asset_type: assetType,
          manufacturer: manufacturer.trim(),
          ...(modelNumber.trim() ? { model_number: modelNumber.trim() } : {}),
          ...(serialNumber.trim() ? { serial_number: serialNumber.trim() } : {}),
          ...(capacityKva.trim() ? { capacity_kva: Number(capacityKva) } : {}),
          ...(voltageKv.trim() ? { voltage_rating_kv: Number(voltageKv) } : {}),
          status,
          health_score: parsedHealth,
          substation_id: substationId,
          ...(hasValidCoords
            ? {
                location: {
                  name: initialAsset.location?.name ?? `${name.trim()} Site`,
                  address: initialAsset.location?.address,
                  latitude: lat,
                  longitude: lon,
                },
              }
            : {}),
        });
      }
      onSaved(saved);
    } catch (err: unknown) {
      setErrorMsg(
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : "Failed to save electrical asset."
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#14243A]/50 backdrop-blur-sm p-4"
    >
      <form
        onSubmit={handleSubmit}
        onClick={(e) => e.stopPropagation()}
        data-testid="asset-form-modal"
        className="rounded-3xl border border-[#DCE3EC] bg-white text-[#14243A] max-w-lg w-full overflow-hidden shadow-2xl"
      >
        <div className="px-6 py-4 bg-[#123D78] text-white flex items-center justify-between">
          <h3 className="text-sm font-extrabold flex items-center gap-2">
            {mode === "create" ? (
              <PlusCircle className="w-4 h-4 text-[#93C5FD]" />
            ) : (
              <Save className="w-4 h-4 text-[#93C5FD]" />
            )}
            <span>
              {mode === "create"
                ? "Register Electrical Grid Asset"
                : `Edit Asset · ${initialAsset?.asset_id}`}
            </span>
          </h3>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close asset modal"
            className="p-1 rounded-lg hover:bg-white/15 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-6 space-y-3.5 text-xs max-h-[80vh] overflow-y-auto">
          {errorMsg && (
            <div
              role="alert"
              className="p-3 rounded-xl border border-[#FCA5A5] bg-[#FEE2E2] text-[#B91C1C] font-semibold flex items-start gap-2"
            >
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{errorMsg}</span>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                Asset ID Code *
              </label>
              <input
                type="text"
                required
                disabled={mode === "edit"}
                value={assetCode}
                onChange={(e) => setAssetCode(e.target.value)}
                placeholder="e.g. AST-TRF-003"
                aria-label="Asset ID Code"
                className="w-full px-3.5 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl disabled:opacity-60 focus:bg-white focus:outline-none focus:border-[#1769C2]"
              />
            </div>

            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                Substation *
              </label>
              <select
                value={substationId}
                onChange={(e) => setSubstationId(Number(e.target.value))}
                aria-label="Asset Substation"
                className="w-full px-3.5 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
              >
                {substations.length > 0 ? (
                  substations.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name} ({s.code})
                    </option>
                  ))
                ) : (
                  <>
                    <option value={1}>Cairo North Primary (SUB-CAI-01)</option>
                    <option value={2}>Alexandria West Terminal (SUB-ALX-02)</option>
                  </>
                )}
              </select>
            </div>
          </div>

          <div>
            <label className="font-bold text-[#14243A] block mb-1">
              Asset Name *
            </label>
            <input
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Distribution Transformer T3"
              aria-label="Asset Name"
              className="w-full px-3.5 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                Asset Type *
              </label>
              <select
                value={assetType}
                onChange={(e) => setAssetType(e.target.value as AssetType)}
                aria-label="Asset Type"
                className="w-full px-3.5 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
              >
                {ASSET_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                Manufacturer *
              </label>
              <input
                type="text"
                required
                value={manufacturer}
                onChange={(e) => setManufacturer(e.target.value)}
                placeholder="ABB / Siemens / Schneider"
                aria-label="Manufacturer"
                className="w-full px-3.5 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                Status
              </label>
              <select
                value={status}
                onChange={(e) => setStatus(e.target.value as AssetStatus)}
                aria-label="Asset Status"
                className="w-full px-3 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
              >
                {ASSET_STATUSES.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                Health Score (%)
              </label>
              <input
                type="number"
                min={0}
                max={100}
                step="0.5"
                value={healthScore}
                onChange={(e) => setHealthScore(e.target.value)}
                aria-label="Health Score"
                className="w-full px-3 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
              />
            </div>

            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                Capacity (kVA)
              </label>
              <input
                type="number"
                min={0}
                value={capacityKva}
                onChange={(e) => setCapacityKva(e.target.value)}
                placeholder="2500"
                aria-label="Capacity kVA"
                className="w-full px-3 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                Model Number
              </label>
              <input
                type="text"
                value={modelNumber}
                onChange={(e) => setModelNumber(e.target.value)}
                placeholder="e.g. 8DA10"
                aria-label="Model Number"
                className="w-full px-3.5 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
              />
            </div>
            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                Serial Number
              </label>
              <input
                type="text"
                value={serialNumber}
                onChange={(e) => setSerialNumber(e.target.value)}
                placeholder="e.g. SN-ABB-8899"
                aria-label="Serial Number"
                className="w-full px-3.5 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
              />
            </div>
            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                Voltage Rating (kV)
              </label>
              <input
                type="number"
                min={0}
                step="0.1"
                value={voltageKv}
                onChange={(e) => setVoltageKv(e.target.value)}
                placeholder="33"
                aria-label="Voltage Rating kV"
                className="w-full px-3.5 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                GPS Latitude
              </label>
              <input
                type="number"
                step="0.0001"
                value={latitude}
                onChange={(e) => setLatitude(e.target.value)}
                placeholder="30.0444"
                aria-label="GPS Latitude"
                className="w-full px-3.5 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
              />
            </div>
            <div>
              <label className="font-bold text-[#14243A] block mb-1">
                GPS Longitude
              </label>
              <input
                type="number"
                step="0.0001"
                value={longitude}
                onChange={(e) => setLongitude(e.target.value)}
                placeholder="31.2357"
                aria-label="GPS Longitude"
                className="w-full px-3.5 py-2.5 border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] rounded-xl focus:bg-white focus:outline-none focus:border-[#1769C2]"
              />
            </div>
          </div>

          <div className="flex justify-end gap-2.5 pt-3 border-t border-[#E5EBF3]">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2.5 border border-[#DCE3EC] text-[#526174] hover:bg-[#F3F6FA] rounded-xl font-bold cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              data-testid="submit-asset-btn"
              className="px-5 py-2.5 bg-[#1769C2] hover:bg-[#123D78] text-white rounded-xl font-bold shadow-sm cursor-pointer disabled:opacity-50"
            >
              {saving
                ? "Saving..."
                : mode === "create"
                  ? "Save Asset"
                  : "Update Asset"}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}
