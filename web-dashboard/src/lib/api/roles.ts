import { apiFetch } from "./client";

export interface PermissionItem {
  id: number | null;
  name: string;
  description?: string | null;
}

export interface RoleItem {
  id: number;
  name: string;
  description?: string | null;
  permissions: string[];
  user_count: number;
  is_system_role: boolean;
  created_at?: string | null;
}

export interface CreateRolePayload {
  name: string;
  description?: string;
  permissions: string[];
}

export interface UpdateUserRolePayload {
  role_id?: number;
  role_name?: string;
  substation_id?: number | null;
  update_substation?: boolean;
}

export interface UserRoleAssignmentResult {
  id: number;
  email: string;
  full_name?: string | null;
  is_active: boolean;
  role_id: number;
  role: string;
  substation_id?: number | null;
  permissions: string[];
}

export interface PlatformUserSummary {
  id: number;
  email: string;
  full_name?: string | null;
  role?: string | null;
  substation_id?: number | null;
  is_active: boolean;
}

export async function fetchRoles(): Promise<RoleItem[]> {
  return apiFetch<RoleItem[]>("/roles");
}

export async function fetchPermissionsCatalog(): Promise<PermissionItem[]> {
  return apiFetch<PermissionItem[]>("/roles/permissions");
}

export async function createRole(payload: CreateRolePayload): Promise<RoleItem> {
  return apiFetch<RoleItem>("/roles", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateUserRole(
  userId: number,
  payload: UpdateUserRolePayload
): Promise<UserRoleAssignmentResult> {
  return apiFetch<UserRoleAssignmentResult>(`/users/${userId}/role`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export async function fetchPlatformUsers(): Promise<PlatformUserSummary[]> {
  return apiFetch<PlatformUserSummary[]>("/auth/users?active_only=false");
}
