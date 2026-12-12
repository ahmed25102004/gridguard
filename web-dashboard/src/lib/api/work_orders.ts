import { apiFetch } from "./client";

export type WorkOrderStatus =
  | "Pending"
  | "Assigned"
  | "In Progress"
  | "Completed"
  | "Verified";

export type WorkOrderPriority = "Low" | "Medium" | "High" | "Emergency";

export type OutageCause =
  | "Overload"
  | "Equipment Failure"
  | "Storm"
  | "Tree Contact"
  | "Maintenance";

export interface WorkOrder {
  id: number;
  title: string;
  description?: string | null;
  substation_id?: number | null;
  equipment_id?: string | null;
  status: WorkOrderStatus;
  priority: WorkOrderPriority;
  outage_cause?: OutageCause | null;
  affected_customers_count: number;
  assigned_to_id?: number | null;
  created_by_id: number;
  version_id: number;
  created_at: string;
  updated_at: string;
  scheduled_date?: string | null;
  completed_at?: string | null;
  verified_at?: string | null;
  resolution_notes?: string | null;
}

export interface WorkOrderCreatePayload {
  title: string;
  description?: string;
  substation_id?: number;
  equipment_id?: string;
  priority: WorkOrderPriority;
  outage_cause?: OutageCause;
  affected_customers_count?: number;
  scheduled_date?: string;
  assigned_to_id?: number;
}

export interface WorkOrderWithDispatchResponse {
  work_order: WorkOrder;
  dispatch_notification?: {
    work_order_id: number;
    technician_id: number;
    technician_email: string;
    title: string;
    priority: string;
    status: string;
    dispatched_at: string;
  } | null;
}

export async function fetchWorkOrders(filters?: {
  status?: string;
  priority?: string;
  substation_id?: number;
  equipment_id?: string;
}): Promise<WorkOrder[]> {
  const params = new URLSearchParams();
  if (filters?.status && filters.status !== "ALL") params.set("status", filters.status);
  if (filters?.priority && filters.priority !== "ALL") params.set("priority", filters.priority);
  if (filters?.substation_id) params.set("substation_id", String(filters.substation_id));
  if (filters?.equipment_id) params.set("equipment_id", filters.equipment_id);
  const qs = params.toString();
  return apiFetch<WorkOrder[]>(`/work-orders${qs ? `?${qs}` : ""}`);
}

export async function createWorkOrder(
  payload: WorkOrderCreatePayload
): Promise<WorkOrder> {
  return apiFetch<WorkOrder>("/work-orders", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function assignWorkOrderTechnician(
  workOrderId: number,
  technicianId: number
): Promise<WorkOrderWithDispatchResponse> {
  return apiFetch<WorkOrderWithDispatchResponse>(
    `/work-orders/${workOrderId}/assign`,
    {
      method: "POST",
      body: JSON.stringify({ technician_id: technicianId }),
    }
  );
}

export async function updateWorkOrderStatus(
  workOrderId: number,
  status: WorkOrderStatus,
  resolutionNotes?: string,
  restoreAssetActive?: boolean
): Promise<WorkOrder> {
  return apiFetch<WorkOrder>(`/work-orders/${workOrderId}/status`, {
    method: "PUT",
    body: JSON.stringify({
      status,
      ...(resolutionNotes ? { resolution_notes: resolutionNotes } : {}),
      ...(restoreAssetActive ? { restore_asset_active: true } : {}),
    }),
  });
}
