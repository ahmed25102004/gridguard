"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Eye,
  PlusCircle,
  RefreshCw,
  UserCheck,
  Wrench,
  X,
  MapPin,
  ExternalLink,
  Pause,
  Play,
  FileText,
  Sparkles,
} from "lucide-react";
import { Asset, fetchAssets } from "../../lib/api/assets";
import { fetchUsers, UserSummary } from "../../lib/api/auth";
import { ApiError } from "../../lib/api/client";
import { fetchSubstations, SubstationItem } from "../../lib/api/substations";
import {
  assignWorkOrderTechnician,
  createWorkOrder,
  fetchWorkOrders,
  OutageCause,
  updateWorkOrderStatus,
  WorkOrder,
  WorkOrderPriority,
  WorkOrderStatus,
} from "../../lib/api/work_orders";
import { useDashboard } from "../layout/DashboardContext";
import { WorkOrderAttachmentsSection } from "./WorkOrderAttachmentsSection";

interface WorkOrdersPanelProps {
  userRole?: string | null;
}

const STATUS_BADGE: Record<WorkOrderStatus, string> = {
  Pending: "bg-[#FEF3C7] text-[#B45309] border-[#FCD34D]",
  Assigned: "bg-[#E8F1FB] text-[#123D78] border-[#93C5FD]",
  "In Progress": "bg-[#DBEAFE] text-[#1769C2] border-[#60A5FA]",
  Completed: "bg-[#DCFCE7] text-[#15803D] border-[#86EFAC]",
  Verified: "bg-[#ECFDF5] text-[#065F46] border-[#6EE7B7]",
};

const PRIORITY_BADGE: Record<WorkOrderPriority, string> = {
  Low: "bg-[#F3F6FA] text-[#526174]",
  Medium: "bg-[#E8F1FB] text-[#123D78]",
  High: "bg-[#FEF3C7] text-[#B45309]",
  Emergency: "bg-[#FEE2E2] text-[#B91C1C]",
};

export function WorkOrdersPanel({ userRole }: WorkOrdersPanelProps) {
  const {
    selectedSubstationId,
    workOrderCreateNonce,
    workOrderPreselectEquipmentId,
    clearWorkOrderRequest,
    openAssistantWithContext,
    setActiveWorkOrderTitle,
    workOrderNoteDraft,
  } = useDashboard();
  const [workOrders, setWorkOrders] = useState<WorkOrder[]>([]);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [users, setUsers] = useState<UserSummary[]>([]);
  const [substations, setSubstations] = useState<SubstationItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [statusFilter, setStatusFilter] = useState("ALL");
  const [priorityFilter, setPriorityFilter] = useState("ALL");
  const [assetFilter, setAssetFilter] = useState("ALL");
  const [searchTerm, setSearchTerm] = useState("");

  // Create Modal
  const [createOpen, setCreateOpen] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [newEquipmentId, setNewEquipmentId] = useState("");
  const [newSubstationId, setNewSubstationId] = useState<number>(
    selectedSubstationId ?? 1
  );
  const [newPriority, setNewPriority] = useState<WorkOrderPriority>("High");
  const [newCause, setNewCause] = useState<OutageCause>("Maintenance");
  const [newDueDate, setNewDueDate] = useState("");
  const [initialAssigneeId, setInitialAssigneeId] = useState<string>("");
  const [creating, setCreating] = useState(false);

  // Detail & Action Modal
  const [selectedWO, setSelectedWO] = useState<WorkOrder | null>(null);
  const [assignUserId, setAssignUserId] = useState<string>("");
  const [executionNotes, setExecutionNotes] = useState("");
  const [notesError, setNotesError] = useState<string | null>(null);
  const [confirmCompleteOpen, setConfirmCompleteOpen] = useState(false);
  const [restoreAssetOnVerify, setRestoreAssetOnVerify] = useState(true);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionMessage, setActionMessage] = useState<string | null>(null);

  const isTechnician = userRole === "Technician";
  const canCreateOrAssign =
    userRole === "Admin" || userRole === "SuperAdmin" || userRole === "Engineer";
  const canVerify = canCreateOrAssign;

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [woRes, assetsRes, subsRes] = await Promise.all([
        fetchWorkOrders({
          status: statusFilter,
          priority: priorityFilter,
          substation_id: selectedSubstationId,
        }),
        fetchAssets({ page: 1, limit: 200, substation_id: selectedSubstationId }),
        fetchSubstations(),
      ]);
      setWorkOrders(woRes);
      setAssets(assetsRes.items);
      setSubstations(subsRes);

      if (canCreateOrAssign) {
        try {
          const ops = await fetchUsers();
          setUsers(ops);
        } catch {
          setUsers([]);
        }
      }
    } catch (err: unknown) {
      setError(
        err instanceof ApiError
          ? err.detail
          : err instanceof Error
            ? err.message
            : "Failed to load work orders."
      );
    } finally {
      setLoading(false);
    }
  }, [statusFilter, priorityFilter, selectedSubstationId, canCreateOrAssign]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  useEffect(() => {
    if (workOrderCreateNonce > 0 && canCreateOrAssign) {
      if (workOrderPreselectEquipmentId) {
        setNewEquipmentId(workOrderPreselectEquipmentId);
        const matched = assets.find(
          (a) => a.asset_id === workOrderPreselectEquipmentId
        );
        if (matched) setNewSubstationId(matched.substation_id);
      } else {
        setNewSubstationId(selectedSubstationId ?? substations[0]?.id ?? 1);
      }
      setCreateOpen(true);
      clearWorkOrderRequest();
    }
  }, [
    workOrderCreateNonce,
    workOrderPreselectEquipmentId,
    canCreateOrAssign,
    assets,
    substations,
    selectedSubstationId,
    clearWorkOrderRequest,
  ]);

  useEffect(() => {
    setActiveWorkOrderTitle(
      selectedWO ? `#${selectedWO.id} ${selectedWO.title}` : null
    );
    return () => setActiveWorkOrderTitle(null);
  }, [selectedWO, setActiveWorkOrderTitle]);

  useEffect(() => {
    if (!workOrderNoteDraft?.text) return;
    setExecutionNotes((prev) =>
      prev.trim()
        ? `${prev.trim()}\n${workOrderNoteDraft.text}`
        : workOrderNoteDraft.text
    );
    if (notesError) setNotesError(null);
  }, [workOrderNoteDraft, notesError]);

  const userLookup = useMemo(() => {
    const map = new Map<number, UserSummary>();
    users.forEach((u) => map.set(u.id, u));
    return map;
  }, [users]);

  const filteredOrders = useMemo(() => {
    const q = searchTerm.trim().toLowerCase();
    return workOrders.filter((wo) => {
      if (assetFilter !== "ALL" && wo.equipment_id !== assetFilter) {
        return false;
      }
      if (!q) return true;
      return (
        wo.title.toLowerCase().includes(q) ||
        (wo.equipment_id ?? "").toLowerCase().includes(q) ||
        String(wo.id) === q
      );
    });
  }, [workOrders, searchTerm, assetFilter]);

  const assignableOperators = useMemo(
    () =>
      users.filter(
        (u) =>
          u.is_active &&
          ["Technician", "Engineer"].includes(u.role ?? "")
      ),
    [users]
  );

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (newTitle.trim().length < 3) {
      setError("Work order title must be at least 3 characters.");
      return;
    }
    setCreating(true);
    setError(null);
    try {
      const created = await createWorkOrder({
        title: newTitle.trim(),
        description: newDesc.trim() || undefined,
        equipment_id: newEquipmentId || undefined,
        substation_id: newSubstationId || undefined,
        priority: newPriority,
        outage_cause: newCause,
        scheduled_date: newDueDate
          ? new Date(`${newDueDate}T17:00:00Z`).toISOString()
          : undefined,
        assigned_to_id: initialAssigneeId ? Number(initialAssigneeId) : undefined,
      });

      setCreateOpen(false);
      setNewTitle("");
      setNewDesc("");
      setNewEquipmentId("");
      setNewDueDate("");
      setInitialAssigneeId("");
      await loadData();
      setSelectedWO(created);
    } catch (err: unknown) {
      setError(
        err instanceof ApiError ? err.detail : "Failed to create work order."
      );
    } finally {
      setCreating(false);
    }
  };

  const handleAssign = async () => {
    if (!selectedWO || !assignUserId) return;
    setActionBusy(true);
    setError(null);
    setActionMessage(null);
    try {
      const res = await assignWorkOrderTechnician(
        selectedWO.id,
        Number(assignUserId)
      );
      setSelectedWO(res.work_order);
      setActionMessage(
        `Assigned to ${res.dispatch_notification?.technician_email ?? `User #${assignUserId}`}.`
      );
      await loadData();
    } catch (err: unknown) {
      setError(
        err instanceof ApiError ? err.detail : "Failed to assign technician."
      );
    } finally {
      setActionBusy(false);
    }
  };

  const handleTransition = async (targetStatus: WorkOrderStatus) => {
    if (!selectedWO) return;
    const trimmedNotes = executionNotes.trim();
    if (trimmedNotes.length > 0 && trimmedNotes.length < 3) {
      setNotesError("Execution notes must be at least 3 characters.");
      return;
    }
    if (
      targetStatus === "Completed" &&
      !trimmedNotes &&
      !selectedWO.resolution_notes
    ) {
      setNotesError(
        "Please enter maintenance & inspection notes before marking completed."
      );
      return;
    }
    setNotesError(null);
    setActionBusy(true);
    setError(null);
    setActionMessage(null);
    try {
      const updated =
        targetStatus === "Verified"
          ? await updateWorkOrderStatus(
              selectedWO.id,
              targetStatus,
              trimmedNotes || undefined,
              restoreAssetOnVerify
            )
          : await updateWorkOrderStatus(
              selectedWO.id,
              targetStatus,
              trimmedNotes || undefined
            );
      setSelectedWO(updated);
      setExecutionNotes("");
      setConfirmCompleteOpen(false);
      setActionMessage(`Work order transitioned to '${updated.status}'.`);
      await loadData();
    } catch (err: unknown) {
      setError(
        err instanceof ApiError ? err.detail : "Invalid status transition."
      );
    } finally {
      setActionBusy(false);
    }
  };

  const selectedAssetSpec = useMemo(() => {
    if (!selectedWO?.equipment_id) return null;
    return assets.find((a) => a.asset_id === selectedWO.equipment_id) ?? null;
  }, [selectedWO, assets]);

  const selectedSubstationObj = useMemo(() => {
    const subId =
      selectedAssetSpec?.substation_id ?? selectedWO?.substation_id;
    if (!subId) return null;
    return substations.find((s) => s.id === subId) ?? null;
  }, [selectedAssetSpec, selectedWO, substations]);

  return (
    <div className="space-y-5" data-testid="work-orders-panel">
      {/* Header & Create CTA */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-lg font-extrabold text-[#14243A]">
            {isTechnician ? "My Work Orders" : "Maintenance Work Orders"}
          </h3>
          <p className="text-xs text-[#526174]">
            {isTechnician
              ? "Assigned field maintenance tasks, asset details, and execution logs."
              : "Enforced workflow: Pending → Assigned → In Progress → Completed → Verified"}
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={() => void loadData()}
            disabled={loading}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#14243A] cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            <span>Refresh</span>
          </button>

          {canCreateOrAssign && (
            <button
              type="button"
              data-testid="open-create-wo-btn"
              onClick={() => {
                setNewSubstationId(selectedSubstationId ?? substations[0]?.id ?? 1);
                setCreateOpen(true);
              }}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white text-xs font-bold shadow-sm cursor-pointer"
            >
              <PlusCircle className="w-4 h-4" />
              <span>Create Work Order</span>
            </button>
          )}
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="p-3.5 rounded-2xl border border-[#FCA5A5] bg-[#FEE2E2] text-[#B91C1C] text-xs font-semibold flex items-center gap-2"
        >
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Filter Bar */}
      <div className="p-4 rounded-2xl border border-[#DCE3EC] bg-white shadow-sm flex flex-wrap items-center gap-3 text-xs">
        <input
          type="text"
          value={searchTerm}
          onChange={(e) => setSearchTerm(e.target.value)}
          placeholder="Filter by WO ID, title, or Asset ID..."
          className="flex-1 min-w-[200px] px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] text-[#14243A] focus:bg-white focus:outline-none focus:border-[#1769C2]"
        />

        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          aria-label="Filter work orders by status"
          className="px-3 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] font-bold text-[#14243A]"
        >
          <option value="ALL">All Statuses</option>
          <option value="Pending">Pending</option>
          <option value="Assigned">Assigned</option>
          <option value="In Progress">In Progress</option>
          <option value="Completed">Completed</option>
          <option value="Verified">Verified</option>
        </select>

        <select
          value={priorityFilter}
          onChange={(e) => setPriorityFilter(e.target.value)}
          aria-label="Filter work orders by priority"
          className="px-3 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] font-bold text-[#14243A]"
        >
          <option value="ALL">All Priorities</option>
          <option value="Low">Low</option>
          <option value="Medium">Medium</option>
          <option value="High">High</option>
          <option value="Emergency">Emergency</option>
        </select>

        <select
          value={assetFilter}
          onChange={(e) => setAssetFilter(e.target.value)}
          aria-label="Filter work orders by asset"
          className="px-3 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] font-bold text-[#14243A] max-w-[200px]"
        >
          <option value="ALL">All Assets</option>
          {assets.map((a) => (
            <option key={a.id} value={a.asset_id}>
              {a.asset_id} — {a.name}
            </option>
          ))}
        </select>
      </div>

      {/* Work Orders Table */}
      <div className="rounded-2xl border border-[#DCE3EC] bg-white shadow-sm overflow-hidden">
        {loading && workOrders.length === 0 ? (
          <div className="p-12 text-center text-xs text-[#526174]">
            Loading work orders...
          </div>
        ) : filteredOrders.length === 0 ? (
          <div className="p-12 text-center text-xs text-[#526174]">
            No work orders found matching current filters.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="bg-[#F8FAFC] border-b border-[#DCE3EC] text-[#526174] text-[11px] uppercase tracking-wider">
                  <th className="py-3.5 px-4">WO #</th>
                  <th className="py-3.5 px-4">Title &amp; Asset</th>
                  <th className="py-3.5 px-4">Priority</th>
                  <th className="py-3.5 px-4">Status</th>
                  <th className="py-3.5 px-4">Assignee</th>
                  <th className="py-3.5 px-4">Created</th>
                  <th className="py-3.5 px-4 text-right">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E5EBF3]">
                {filteredOrders.map((wo) => {
                  const assignee = wo.assigned_to_id
                    ? userLookup.get(wo.assigned_to_id)
                    : undefined;
                  return (
                    <tr
                      key={wo.id}
                      onClick={() => {
                        setSelectedWO(wo);
                        setAssignUserId(
                          wo.assigned_to_id ? String(wo.assigned_to_id) : ""
                        );
                        setExecutionNotes("");
                        setNotesError(null);
                        setConfirmCompleteOpen(false);
                        setActionMessage(null);
                      }}
                      className="hover:bg-[#F3F6FA] transition cursor-pointer"
                    >
                      <td className="py-3.5 px-4 font-mono font-bold text-[#123D78]">
                        #{wo.id}
                      </td>
                      <td className="py-3.5 px-4 max-w-[260px]">
                        <div className="font-bold text-[#14243A] truncate">
                          {wo.title}
                        </div>
                        <div className="text-[11px] text-[#526174] font-mono">
                          {wo.equipment_id || "General Substation Task"}
                        </div>
                      </td>
                      <td className="py-3.5 px-4">
                        <span
                          className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold ${
                            PRIORITY_BADGE[wo.priority] ?? "bg-[#F3F6FA]"
                          }`}
                        >
                          {wo.priority}
                        </span>
                      </td>
                      <td className="py-3.5 px-4">
                        <span
                          className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold border ${
                            STATUS_BADGE[wo.status] ?? "bg-[#F3F6FA]"
                          }`}
                        >
                          {wo.status}
                        </span>
                      </td>
                      <td className="py-3.5 px-4 text-[#14243A]">
                        {assignee
                          ? assignee.full_name || assignee.email
                          : wo.assigned_to_id
                            ? `User #${wo.assigned_to_id}`
                            : "Unassigned"}
                      </td>
                      <td className="py-3.5 px-4 text-[11px] font-mono text-[#526174]">
                        <div>{new Date(wo.created_at).toLocaleDateString()}</div>
                        {wo.scheduled_date && (
                          <div className="text-[10px] font-bold text-[#123D78]">
                            Due: {new Date(wo.scheduled_date).toLocaleDateString()}
                          </div>
                        )}
                      </td>
                      <td className="py-3.5 px-4 text-right">
                        <button
                          type="button"
                          className="p-1.5 rounded-lg text-[#1769C2] hover:bg-[#E8F1FB] cursor-pointer"
                          aria-label={`Inspect work order ${wo.id}`}
                        >
                          <Eye className="w-4 h-4" />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Create Work Order Modal */}
      {createOpen && (
        <div
          onClick={() => setCreateOpen(false)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#14243A]/50 backdrop-blur-sm p-4"
        >
          <form
            onSubmit={handleCreate}
            onClick={(e) => e.stopPropagation()}
            data-testid="create-wo-modal"
            className="w-full max-w-lg rounded-3xl border border-[#DCE3EC] bg-white text-[#14243A] shadow-2xl overflow-hidden"
          >
            <div className="px-6 py-4 bg-[#123D78] text-white flex items-center justify-between">
              <h4 className="text-sm font-extrabold flex items-center gap-2">
                <Wrench className="w-4 h-4 text-[#93C5FD]" />
                <span>Create Maintenance Work Order</span>
              </h4>
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                className="p-1 rounded-lg hover:bg-white/15 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 space-y-3.5 text-xs">
              <div>
                <label className="font-bold text-[#14243A] block mb-1">
                  Title *
                </label>
                <input
                  type="text"
                  required
                  minLength={3}
                  value={newTitle}
                  onChange={(e) => setNewTitle(e.target.value)}
                  placeholder="e.g. Inspect SF6 gas pressure alarm on Feeder 2"
                  aria-label="Work Order Title"
                  className="w-full px-3.5 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] focus:bg-white focus:outline-none focus:border-[#1769C2]"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="font-bold text-[#14243A] block mb-1">
                    Affected Asset
                  </label>
                  <select
                    value={newEquipmentId}
                    onChange={(e) => {
                      const code = e.target.value;
                      setNewEquipmentId(code);
                      const matched = assets.find((a) => a.asset_id === code);
                      if (matched) setNewSubstationId(matched.substation_id);
                    }}
                    aria-label="Affected Asset"
                    className="w-full px-3 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]"
                  >
                    <option value="">General Substation Task</option>
                    {assets.map((a) => (
                      <option key={a.id} value={a.asset_id}>
                        {a.asset_id} — {a.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="font-bold text-[#14243A] block mb-1">
                    Substation
                  </label>
                  <select
                    value={newSubstationId}
                    onChange={(e) => setNewSubstationId(Number(e.target.value))}
                    aria-label="Work Order Substation"
                    className="w-full px-3 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]"
                  >
                    {substations.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="font-bold text-[#14243A] block mb-1">
                    Priority
                  </label>
                  <select
                    value={newPriority}
                    onChange={(e) =>
                      setNewPriority(e.target.value as WorkOrderPriority)
                    }
                    aria-label="Work Order Priority"
                    className="w-full px-3 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]"
                  >
                    <option value="Low">Low</option>
                    <option value="Medium">Medium</option>
                    <option value="High">High</option>
                    <option value="Emergency">Emergency</option>
                  </select>
                </div>

                <div>
                  <label className="font-bold text-[#14243A] block mb-1">
                    Cause
                  </label>
                  <select
                    value={newCause}
                    onChange={(e) => setNewCause(e.target.value as OutageCause)}
                    className="w-full px-3 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]"
                  >
                    <option value="Maintenance">Maintenance</option>
                    <option value="Equipment Failure">Equipment Failure</option>
                    <option value="Overload">Overload</option>
                    <option value="Storm">Storm</option>
                    <option value="Tree Contact">Tree Contact</option>
                  </select>
                </div>

                <div>
                  <label className="font-bold text-[#14243A] block mb-1">
                    Assign To (Optional)
                  </label>
                  <select
                    value={initialAssigneeId}
                    onChange={(e) => setInitialAssigneeId(e.target.value)}
                    aria-label="Assign Technician"
                    className="w-full px-3 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]"
                  >
                    <option value="">Leave Pending</option>
                    {assignableOperators.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.full_name || u.email} ({u.role})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="sm:col-span-3">
                  <label className="font-bold text-[#14243A] block mb-1">
                    Due Date (Optional)
                  </label>
                  <input
                    type="date"
                    value={newDueDate}
                    onChange={(e) => setNewDueDate(e.target.value)}
                    aria-label="Work Order Due Date"
                    className="w-full px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC]"
                  />
                </div>
              </div>

              <div>
                <label className="font-bold text-[#14243A] block mb-1">
                  Fault / Maintenance Description
                </label>
                <textarea
                  rows={3}
                  value={newDesc}
                  onChange={(e) => setNewDesc(e.target.value)}
                  placeholder="Describe observed issue, inspection instructions, or safety notes..."
                  className="w-full px-3.5 py-2.5 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] focus:bg-white focus:outline-none focus:border-[#1769C2]"
                />
              </div>

              <div className="flex justify-end gap-2 pt-2 border-t border-[#E5EBF3]">
                <button
                  type="button"
                  onClick={() => setCreateOpen(false)}
                  className="px-4 py-2 rounded-xl border border-[#DCE3EC] font-bold text-[#526174] cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creating}
                  data-testid="submit-wo-btn"
                  className="px-5 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white font-bold cursor-pointer disabled:opacity-50"
                >
                  {creating ? "Creating..." : "Create Work Order"}
                </button>
              </div>
            </div>
          </form>
        </div>
      )}

      {/* Work Order Detail & State Machine Actions Modal */}
      {selectedWO && (
        <div
          onClick={() => setSelectedWO(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#14243A]/50 backdrop-blur-sm p-4"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            data-testid="wo-detail-modal"
            className="w-full max-w-xl rounded-3xl border border-[#DCE3EC] bg-white text-[#14243A] shadow-2xl overflow-hidden"
          >
            <div className="px-6 py-4 bg-[#123D78] text-white flex items-center justify-between">
              <div>
                <span className="text-[11px] font-mono text-[#93C5FD]">
                  Work Order #{selectedWO.id} · v{selectedWO.version_id}
                </span>
                <h4 className="text-sm font-extrabold">{selectedWO.title}</h4>
              </div>
              <button
                type="button"
                onClick={() => setSelectedWO(null)}
                className="p-1 rounded-lg hover:bg-white/15 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-6 space-y-4 text-xs">
              {actionMessage && (
                <div className="p-3 rounded-xl border border-[#86EFAC] bg-[#DCFCE7] text-[#15803D] font-bold flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4 shrink-0" />
                  <span>{actionMessage}</span>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`px-3 py-1 rounded-full font-bold border ${
                    STATUS_BADGE[selectedWO.status]
                  }`}
                >
                  Status: {selectedWO.status}
                </span>
                <span
                  className={`px-3 py-1 rounded-full font-bold ${
                    PRIORITY_BADGE[selectedWO.priority]
                  }`}
                >
                  Priority: {selectedWO.priority}
                </span>
                {selectedWO.equipment_id && (
                  <span className="px-3 py-1 rounded-full bg-[#F3F6FA] font-mono font-bold text-[#14243A]">
                    Asset: {selectedWO.equipment_id}
                  </span>
                )}
              </div>

              <div className="p-3.5 rounded-xl bg-[#F8FAFC] border border-[#DCE3EC] space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-[#526174]">
                    Problem Description &amp; Maintenance Instructions
                  </span>
                  <button
                    type="button"
                    data-testid="wo-ask-ai-btn"
                    onClick={() => {
                      const querySeed = [
                        selectedAssetSpec?.manufacturer,
                        selectedAssetSpec?.asset_type,
                        selectedWO.outage_cause,
                        selectedWO.description || selectedWO.title,
                      ]
                        .filter(Boolean)
                        .join(" ");
                      openAssistantWithContext({
                        assetId: selectedAssetSpec?.id,
                        label: `WO #${selectedWO.id} · ${
                          selectedWO.equipment_id || selectedWO.title
                        }`,
                        contextQuery: querySeed,
                        autoAskQuery: querySeed,
                      });
                    }}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#123D78] hover:bg-[#1769C2] text-white text-[11px] font-bold transition cursor-pointer shrink-0"
                  >
                    <Sparkles className="w-3 h-3 text-[#93C5FD]" />
                    <span>Consult AI Assistant</span>
                  </button>
                </div>
                <p className="text-[#14243A] leading-relaxed">
                  {selectedWO.description || "No fault description provided."}
                </p>
              </div>

              {/* Affected Asset Technical Specifications & Location Map Link */}
              {(selectedAssetSpec || selectedSubstationObj) && (
                <div className="p-3.5 rounded-xl bg-[#F8FAFC] border border-[#DCE3EC] space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-[#123D78]">
                      Affected Asset &amp; Location Details
                    </span>
                    {selectedAssetSpec?.location && (
                      <a
                        href={`https://www.openstreetmap.org/?mlat=${selectedAssetSpec.location.latitude}&mlon=${selectedAssetSpec.location.longitude}#map=17/${selectedAssetSpec.location.latitude}/${selectedAssetSpec.location.longitude}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-[11px] font-bold text-[#1769C2] hover:underline"
                      >
                        <MapPin className="w-3 h-3" />
                        <span>Open Location Map</span>
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    )}
                  </div>
                  <div className="grid grid-cols-2 gap-2 text-[11px]">
                    {selectedAssetSpec && (
                      <>
                        <div>
                          <span className="text-[#526174]">Equipment: </span>
                          <strong className="text-[#14243A]">
                            {selectedAssetSpec.name} ({selectedAssetSpec.asset_type})
                          </strong>
                        </div>
                        <div>
                          <span className="text-[#526174]">OEM / Model: </span>
                          <strong className="text-[#14243A]">
                            {selectedAssetSpec.manufacturer}
                            {selectedAssetSpec.model_number
                              ? ` · ${selectedAssetSpec.model_number}`
                              : ""}
                          </strong>
                        </div>
                        <div>
                          <span className="text-[#526174]">Ratings: </span>
                          <strong className="font-mono text-[#14243A]">
                            {selectedAssetSpec.voltage_rating_kv
                              ? `${selectedAssetSpec.voltage_rating_kv} kV`
                              : "—"}
                            {selectedAssetSpec.capacity_kva
                              ? ` / ${selectedAssetSpec.capacity_kva} kVA`
                              : ""}
                          </strong>
                        </div>
                      </>
                    )}
                    <div>
                      <span className="text-[#526174]">Substation: </span>
                      <strong className="text-[#14243A]">
                        {selectedSubstationObj
                          ? `${selectedSubstationObj.name} (${selectedSubstationObj.location})`
                          : selectedWO.substation_id
                            ? `Substation #${selectedWO.substation_id}`
                            : "—"}
                      </strong>
                    </div>
                  </div>
                </div>
              )}

              {/* Saved Work Execution Log */}
              {selectedWO.resolution_notes && (
                <div className="p-3.5 rounded-xl bg-[#ECFDF5]/60 border border-[#A7F3D0] space-y-1">
                  <span className="font-bold text-[#065F46] flex items-center gap-1.5">
                    <FileText className="w-3.5 h-3.5" />
                    <span>Recorded Work Execution Log</span>
                  </span>
                  <p className="text-[#14243A] whitespace-pre-wrap leading-relaxed font-mono text-[11px]">
                    {selectedWO.resolution_notes}
                  </p>
                </div>
              )}

              <div className="grid grid-cols-2 gap-3 text-[11px]">
                <div className="p-3 rounded-xl bg-[#F3F6FA]">
                  <span className="text-[#526174] block">Created At</span>
                  <span className="font-mono font-bold text-[#14243A]">
                    {new Date(selectedWO.created_at).toLocaleString()}
                  </span>
                </div>
                <div className="p-3 rounded-xl bg-[#F3F6FA]">
                  <span className="text-[#526174] block">Assignee</span>
                  <span className="font-bold text-[#14243A]">
                    {selectedWO.assigned_to_id
                      ? userLookup.get(selectedWO.assigned_to_id)?.full_name ||
                        userLookup.get(selectedWO.assigned_to_id)?.email ||
                        `User #${selectedWO.assigned_to_id}`
                      : "Unassigned"}
                  </span>
                </div>
                <div className="p-3 rounded-xl bg-[#F3F6FA]">
                  <span className="text-[#526174] block">Due Date &amp; Cause</span>
                  <span className="font-mono font-bold text-[#14243A]">
                    {selectedWO.scheduled_date
                      ? new Date(selectedWO.scheduled_date).toLocaleDateString()
                      : "Unscheduled"}
                    {selectedWO.outage_cause ? ` · ${selectedWO.outage_cause}` : ""}
                  </span>
                </div>
                {selectedWO.completed_at && (
                  <div className="p-3 rounded-xl bg-[#DCFCE7]/50">
                    <span className="text-[#526174] block">Completed At</span>
                    <span className="font-mono font-bold text-[#15803D]">
                      {new Date(selectedWO.completed_at).toLocaleString()}
                    </span>
                  </div>
                )}
                {selectedWO.verified_at && (
                  <div className="p-3 rounded-xl bg-[#ECFDF5]">
                    <span className="text-[#526174] block">Verified At</span>
                    <span className="font-mono font-bold text-[#065F46]">
                      {new Date(selectedWO.verified_at).toLocaleString()}
                    </span>
                  </div>
                )}
              </div>

              {/* Technician Assignment Control (only allowed when not Completed/Verified) */}
              {canCreateOrAssign &&
                selectedWO.status !== "Completed" &&
                selectedWO.status !== "Verified" && (
                  <div className="p-4 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] space-y-2">
                    <label className="font-bold text-[#14243A] flex items-center gap-1.5">
                      <UserCheck className="w-3.5 h-3.5 text-[#1769C2]" />
                      <span>Assign / Reassign Operator</span>
                    </label>
                    <div className="flex gap-2">
                      <select
                        value={assignUserId}
                        onChange={(e) => setAssignUserId(e.target.value)}
                        aria-label="Select technician for assignment"
                        className="flex-1 px-3 py-2 rounded-xl border border-[#DCE3EC] bg-white"
                      >
                        <option value="">Select technician or engineer...</option>
                        {assignableOperators.map((u) => (
                          <option key={u.id} value={u.id}>
                            {u.full_name || u.email} ({u.role})
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        disabled={!assignUserId || actionBusy}
                        onClick={() => void handleAssign()}
                        className="px-4 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white font-bold cursor-pointer disabled:opacity-50"
                      >
                        Assign
                      </button>
                    </div>
                  </div>
                )}

              {/* Work Execution Notes Form (Technician / Active Operators) */}
              {(selectedWO.status === "Assigned" ||
                selectedWO.status === "In Progress") && (
                <div className="p-4 rounded-xl border border-[#DCE3EC] bg-[#F8FAFC] space-y-2">
                  <label
                    htmlFor="wo-execution-notes"
                    className="font-bold text-[#14243A] flex items-center gap-1.5"
                  >
                    <FileText className="w-3.5 h-3.5 text-[#1769C2]" />
                    <span>Work Execution &amp; Inspection Notes</span>
                  </label>
                  <textarea
                    id="wo-execution-notes"
                    rows={2}
                    value={executionNotes}
                    onChange={(e) => {
                      setExecutionNotes(e.target.value);
                      if (notesError) setNotesError(null);
                    }}
                    placeholder="Record measurements, SF6/BDV checks, replaced components, or pause reason..."
                    className="w-full px-3 py-2 rounded-xl border border-[#DCE3EC] bg-white text-[#14243A] focus:outline-none focus:border-[#1769C2]"
                  />
                  {notesError && (
                    <p role="alert" className="text-[11px] font-bold text-[#B91C1C]">
                      {notesError}
                    </p>
                  )}
                </div>
              )}

              {/* MinIO Pre-signed Inspection Photos & PDF Reports */}
              <WorkOrderAttachmentsSection workOrderId={selectedWO.id} />

              {/* Completion Confirmation Banner */}
              {confirmCompleteOpen && selectedWO.status === "In Progress" && (
                <div className="p-3.5 rounded-xl border border-[#86EFAC] bg-[#DCFCE7] flex flex-wrap items-center justify-between gap-2">
                  <span className="font-bold text-[#15803D]">
                    Confirm marking Work Order #{selectedWO.id} as Completed?
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() => void handleTransition("Completed")}
                      data-testid="confirm-complete-wo-btn"
                      className="px-3.5 py-1.5 rounded-lg bg-[#15803D] hover:bg-[#166534] text-white font-bold cursor-pointer disabled:opacity-50"
                    >
                      {actionBusy ? "Submitting..." : "Confirm Completed"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmCompleteOpen(false)}
                      className="px-3 py-1.5 rounded-lg border border-[#86EFAC] bg-white text-[#14243A] font-bold cursor-pointer"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}

              {/* Strictly Validated State Machine Actions */}
              <div className="pt-2 border-t border-[#E5EBF3] flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  {selectedWO.status === "Assigned" && (
                    <>
                      <button
                        type="button"
                        disabled={actionBusy}
                        onClick={() => void handleTransition("In Progress")}
                        className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#1769C2] hover:bg-[#123D78] text-white font-bold cursor-pointer disabled:opacity-50"
                      >
                        <Play className="w-3.5 h-3.5" />
                        <span>Start Task</span>
                      </button>
                      {canCreateOrAssign && (
                        <button
                          type="button"
                          disabled={actionBusy}
                          onClick={() => void handleTransition("Pending")}
                          className="px-3.5 py-2 rounded-xl border border-[#DCE3EC] text-[#526174] hover:bg-[#F3F6FA] font-bold cursor-pointer disabled:opacity-50"
                        >
                          Return to Pending
                        </button>
                      )}
                    </>
                  )}

                  {selectedWO.status === "In Progress" && (
                    <>
                      <button
                        type="button"
                        disabled={actionBusy}
                        onClick={() => void handleTransition("Assigned")}
                        className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-[#FCD34D] bg-[#FEF3C7] hover:bg-[#FDE68A] text-[#B45309] font-bold cursor-pointer disabled:opacity-50"
                      >
                        <Pause className="w-3.5 h-3.5" />
                        <span>Pause</span>
                      </button>
                      <button
                        type="button"
                        disabled={actionBusy}
                        onClick={() => {
                          const trimmed = executionNotes.trim();
                          if (trimmed.length > 0 && trimmed.length < 3) {
                            setNotesError("Execution notes must be at least 3 characters.");
                            return;
                          }
                          if (!trimmed && !selectedWO.resolution_notes) {
                            setNotesError(
                              "Please enter maintenance & inspection notes before marking completed."
                            );
                            return;
                          }
                          setNotesError(null);
                          setConfirmCompleteOpen(true);
                        }}
                        className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#15803D] hover:bg-[#166534] text-white font-bold cursor-pointer disabled:opacity-50"
                      >
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        <span>Mark Completed</span>
                      </button>
                    </>
                  )}

                  {selectedWO.status === "Completed" && canVerify && (
                    <div className="flex flex-wrap items-center gap-3">
                      {selectedAssetSpec && selectedAssetSpec.status !== "Active" && (
                        <label className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-[#14243A] cursor-pointer">
                          <input
                            type="checkbox"
                            checked={restoreAssetOnVerify}
                            onChange={(e) => setRestoreAssetOnVerify(e.target.checked)}
                            className="accent-[#065F46]"
                          />
                          <span>Restore {selectedAssetSpec.asset_id} to Active</span>
                        </label>
                      )}
                      <button
                        type="button"
                        disabled={actionBusy}
                        onClick={() => void handleTransition("Verified")}
                        className="px-4 py-2 rounded-xl bg-[#065F46] hover:bg-[#064E3B] text-white font-bold cursor-pointer disabled:opacity-50"
                      >
                        Verify &amp; Close
                      </button>
                    </div>
                  )}

                  {selectedWO.status === "Verified" && (
                    <span className="inline-flex items-center gap-1.5 text-[#065F46] font-bold">
                      <Clock className="w-3.5 h-3.5" />
                      Terminal State: Verified &amp; Closed
                    </span>
                  )}
                </div>

                <button
                  type="button"
                  onClick={() => setSelectedWO(null)}
                  className="px-4 py-2 rounded-xl border border-[#DCE3EC] text-[#526174] font-bold cursor-pointer"
                >
                  Close
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
