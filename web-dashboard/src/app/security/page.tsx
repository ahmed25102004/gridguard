"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertOctagon,
  CheckCircle2,
  Database,
  KeyRound,
  Lock,
  Plus,
  RefreshCw,
  Shield,
  ShieldAlert,
  ShieldCheck,
  Users,
} from "lucide-react";
import { AuthUser, getCurrentUser } from "../../lib/api/auth";
import {
  createRole,
  fetchPermissionsCatalog,
  fetchPlatformUsers,
  fetchRoles,
  PermissionItem,
  PlatformUserSummary,
  RoleItem,
  updateUserRole,
} from "../../lib/api/roles";
import {
  fetchSecurityPosture,
  fetchVulnerabilityFindings,
  RetestPayload,
  SecurityPostureSummary,
  seedSecurityBaseline,
  submitFindingRetest,
  VulnerabilityFindingItem,
} from "../../lib/api/security";
import { fetchSubstations, SubstationItem } from "../../lib/api/substations";
import { VulnerabilityTable } from "../../components/security/VulnerabilityTable";

type SecurityTab = "posture" | "rbac";

function gradeAccent(grade?: string): string {
  switch (grade) {
    case "A":
      return "bg-[#DCFCE7] text-[#166534] border-[#86EFAC]";
    case "B":
      return "bg-[#E0F2FE] text-[#075985] border-[#7DD3FC]";
    case "C":
      return "bg-[#FEF3C7] text-[#92400E] border-[#FCD34D]";
    default:
      return "bg-[#FEE2E2] text-[#991B1B] border-[#FCA5A5]";
  }
}

export default function SecurityDashboardPage() {
  const [currentUser, setCurrentUser] = useState<AuthUser | null>(null);
  const [authLoading, setAuthLoading] = useState(true);

  const [activeTab, setActiveTab] = useState<SecurityTab>("posture");
  const [posture, setPosture] = useState<SecurityPostureSummary | null>(null);
  const [findings, setFindings] = useState<VulnerabilityFindingItem[]>([]);
  const [loadingData, setLoadingData] = useState(false);
  const [seeding, setSeeding] = useState(false);
  const [banner, setBanner] = useState<{
    kind: "success" | "error";
    text: string;
  } | null>(null);

  // Admin RBAC Management state
  const [roles, setRoles] = useState<RoleItem[]>([]);
  const [permissionsCatalog, setPermissionsCatalog] = useState<PermissionItem[]>([]);
  const [users, setUsers] = useState<PlatformUserSummary[]>([]);
  const [substations, setSubstations] = useState<SubstationItem[]>([]);

  // Create Role form
  const [newRoleName, setNewRoleName] = useState("");
  const [newRoleDesc, setNewRoleDesc] = useState("");
  const [selectedPerms, setSelectedPerms] = useState<string[]>([
    "substations:read",
    "assets:read",
    "alerts:view",
  ]);
  const [creatingRole, setCreatingRole] = useState(false);

  // Inline User Role assignment drafts
  const [userDrafts, setUserDrafts] = useState<
    Record<number, { role_name: string; substation_id: string }>
  >({});
  const [savingUserId, setSavingUserId] = useState<number | null>(null);

  const roleName = currentUser?.role ?? "";
  const isAdmin = roleName === "Admin" || roleName === "SuperAdmin";
  const hasSecurityRead =
    isAdmin ||
    roleName === "Engineer" ||
    Boolean(currentUser?.permissions?.includes("security:read"));
  const canWriteSecurity =
    isAdmin || Boolean(currentUser?.permissions?.includes("security:write"));
  const canManageRoles =
    isAdmin ||
    Boolean(currentUser?.permissions?.includes("roles:manage")) ||
    Boolean(currentUser?.permissions?.includes("users:manage"));

  const loadSecurityData = useCallback(async () => {
    setLoadingData(true);
    try {
      const [postureRes, findingsRes] = await Promise.all([
        fetchSecurityPosture(),
        fetchVulnerabilityFindings(),
      ]);
      setPosture(postureRes);
      setFindings(findingsRes.items);
    } catch (err) {
      setBanner({
        kind: "error",
        text:
          err instanceof Error
            ? err.message
            : "Failed to fetch live cybersecurity posture.",
      });
    } finally {
      setLoadingData(false);
    }
  }, []);

  const loadRbacData = useCallback(async () => {
    try {
      const [rolesRes, permsRes, usersRes, subsRes] = await Promise.all([
        fetchRoles(),
        fetchPermissionsCatalog(),
        fetchPlatformUsers(),
        fetchSubstations(),
      ]);
      setRoles(rolesRes);
      setPermissionsCatalog(permsRes);
      setUsers(usersRes);
      setSubstations(subsRes);
      const drafts: Record<number, { role_name: string; substation_id: string }> = {};
      for (const u of usersRes) {
        drafts[u.id] = {
          role_name: u.role || "Technician",
          substation_id: u.substation_id != null ? String(u.substation_id) : "",
        };
      }
      setUserDrafts(drafts);
    } catch (err) {
      setBanner({
        kind: "error",
        text:
          err instanceof Error
            ? err.message
            : "Failed to load RBAC roles and user directory.",
      });
    }
  }, []);

  useEffect(() => {
    let active = true;
    getCurrentUser()
      .then((user) => {
        if (!active) return;
        setCurrentUser(user);
        setAuthLoading(false);
      })
      .catch(() => {
        if (!active) return;
        setCurrentUser(null);
        setAuthLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (authLoading || !currentUser || !hasSecurityRead) return;
    void loadSecurityData();
    if (canManageRoles) {
      void loadRbacData();
    }
  }, [authLoading, currentUser, hasSecurityRead, canManageRoles, loadSecurityData, loadRbacData]);

  const handleSeedBaseline = async () => {
    setSeeding(true);
    setBanner(null);
    try {
      const res = await seedSecurityBaseline();
      setBanner({ kind: "success", text: res.message });
      await loadSecurityData();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed to seed baseline findings.",
      });
    } finally {
      setSeeding(false);
    }
  };

  const handleRetest = async (findingId: string, payload: RetestPayload) => {
    await submitFindingRetest(findingId, payload);
    setBanner({
      kind: "success",
      text: `Verification retest recorded for ${findingId}.`,
    });
    await loadSecurityData();
  };

  const togglePermSelection = (permName: string) => {
    setSelectedPerms((prev) =>
      prev.includes(permName)
        ? prev.filter((p) => p !== permName)
        : [...prev, permName]
    );
  };

  const handleCreateRole = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newRoleName.trim()) return;
    setCreatingRole(true);
    setBanner(null);
    try {
      const created = await createRole({
        name: newRoleName.trim(),
        description: newRoleDesc.trim() || undefined,
        permissions: selectedPerms,
      });
      setNewRoleName("");
      setNewRoleDesc("");
      setBanner({
        kind: "success",
        text: `Role "${created.name}" created with ${created.permissions.length} permission(s).`,
      });
      await Promise.all([loadRbacData(), loadSecurityData()]);
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed to create role.",
      });
    } finally {
      setCreatingRole(false);
    }
  };

  const handleUpdateUserRole = async (userId: number) => {
    const draft = userDrafts[userId];
    if (!draft) return;
    setSavingUserId(userId);
    setBanner(null);
    try {
      const parsedSub = draft.substation_id ? Number(draft.substation_id) : null;
      const updated = await updateUserRole(userId, {
        role_name: draft.role_name,
        substation_id: parsedSub,
        update_substation: true,
      });
      setBanner({
        kind: "success",
        text: `Updated ${updated.email} → ${updated.role} (${
          updated.substation_id ? `Substation #${updated.substation_id}` : "Global Scope"
        }).`,
      });
      await Promise.all([loadRbacData(), loadSecurityData()]);
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Failed to update user role.",
      });
    } finally {
      setSavingUserId(null);
    }
  };

  if (authLoading) {
    return (
      <div className="p-8 text-center text-xs font-semibold text-[#526174]">
        Verifying security clearance...
      </div>
    );
  }

  // Strict RBAC Access Denied Screen for Technician / unauthorized roles
  if (!hasSecurityRead) {
    return (
      <main
        data-testid="security-access-denied"
        className="max-w-2xl mx-auto my-12 p-8 rounded-3xl border border-[#FECACA] bg-white shadow-sm text-center space-y-4"
      >
        <div className="w-14 h-14 rounded-2xl bg-[#FEE2E2] text-[#B91C1C] mx-auto flex items-center justify-center">
          <Lock className="w-7 h-7" aria-hidden="true" />
        </div>
        <div className="space-y-1.5">
          <span className="inline-block px-3 py-1 rounded-full bg-[#FEF2F2] text-[#B91C1C] text-[11px] font-extrabold font-mono">
            HTTP 403 · ACCESS DENIED
          </span>
          <h1 className="text-xl font-extrabold text-[#14243A]">
            Centralized Security Center Restricted
          </h1>
          <p className="text-xs text-[#526174] max-w-md mx-auto leading-relaxed">
            Your current role (<strong>{roleName || "Unknown"}</strong>) does not hold the{" "}
            <code className="font-mono bg-[#F1F5F9] px-1.5 py-0.5 rounded">security:read</code>{" "}
            permission required to inspect platform vulnerability findings or RBAC policies.
          </p>
        </div>
      </main>
    );
  }

  return (
    <main className="p-5 lg:p-8 max-w-[1440px] mx-auto space-y-6">
      {/* Page Hero Header */}
      <header className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[#E8F1FB] text-[#123D78] text-[11px] font-extrabold">
              <Shield className="w-3.5 h-3.5" aria-hidden="true" />
              CENTRALIZED SECURITY CENTER
            </span>
            {!canWriteSecurity && (
              <span className="px-2.5 py-1 rounded-full bg-[#FEF3C7] text-[#92400E] text-[10px] font-extrabold">
                Read-Only Posture Access
              </span>
            )}
          </div>
          <h1 className="text-2xl font-extrabold tracking-tight text-[#14243A]">
            Cybersecurity Posture &amp; Tenant Access Control
          </h1>
          <p className="text-xs text-[#526174]">
            Real-time vulnerability findings, retest verification history, audit hash-chain
            integrity, and substation multi-tenancy RBAC governance.
          </p>
        </div>

        <div className="flex items-center gap-2.5 flex-wrap">
          <button
            type="button"
            onClick={() => {
              void loadSecurityData();
              if (canManageRoles) void loadRbacData();
            }}
            className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border border-[#DCE3EC] bg-white hover:border-[#1769C2] text-xs font-bold text-[#14243A] shadow-sm transition cursor-pointer"
          >
            <RefreshCw
              className={`w-3.5 h-3.5 ${loadingData ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
            Refresh Posture
          </button>

          {canWriteSecurity && (
            <button
              type="button"
              disabled={seeding}
              onClick={handleSeedBaseline}
              data-testid="seed-baseline-btn"
              className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-[#123D78] hover:bg-[#1769C2] text-white text-xs font-bold shadow-sm transition disabled:opacity-60 cursor-pointer"
            >
              <Database className="w-3.5 h-3.5" aria-hidden="true" />
              {seeding ? "Seeding..." : "Sync Baseline Findings"}
            </button>
          )}
        </div>
      </header>

      {/* Notification Banner */}
      {banner && (
        <div
          role="status"
          className={`p-3.5 rounded-2xl border text-xs font-semibold flex items-center justify-between gap-3 ${
            banner.kind === "success"
              ? "bg-[#DCFCE7] border-[#86EFAC] text-[#166534]"
              : "bg-[#FEF2F2] border-[#FECACA] text-[#B91C1C]"
          }`}
        >
          <span>{banner.text}</span>
          <button
            type="button"
            onClick={() => setBanner(null)}
            className="text-[11px] font-bold underline cursor-pointer"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Real-Time Security Posture KPI Cards */}
      <section
        aria-label="Platform security posture summary"
        className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4"
      >
        {/* 1. Security Score */}
        <div className="p-5 rounded-3xl border border-[#DCE3EC] bg-white shadow-sm space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[#526174]">
              Security Posture Score
            </span>
            <span
              data-testid="posture-grade-badge"
              className={`px-2.5 py-0.5 rounded-full border text-xs font-extrabold ${gradeAccent(
                posture?.posture_grade
              )}`}
            >
              Grade {posture?.posture_grade ?? "—"}
            </span>
          </div>
          <p
            data-testid="posture-score-value"
            className="text-3xl font-extrabold text-[#14243A] font-mono"
          >
            {posture ? `${posture.security_score.toFixed(1)}%` : "—"}
          </p>
          <p className="text-[11px] text-[#526174]">
            {posture
              ? `${posture.resolved_findings} resolved · ${posture.confirmed_findings} confirmed`
              : "Evaluating live findings..."}
          </p>
        </div>

        {/* 2. Open Critical & High */}
        <div className="p-5 rounded-3xl border border-[#DCE3EC] bg-white shadow-sm space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[#526174]">
              Open Critical / High
            </span>
            <AlertOctagon className="w-4 h-4 text-[#DC2626]" aria-hidden="true" />
          </div>
          <p className="text-3xl font-extrabold text-[#14243A] font-mono">
            {posture ? posture.open_critical + posture.open_high : "—"}
          </p>
          <p className="text-[11px] text-[#526174]">
            {posture
              ? `${posture.open_critical} Critical · ${posture.open_high} High · ${posture.open_medium} Medium`
              : "—"}
          </p>
        </div>

        {/* 3. Blocked Access Attempts (24h) */}
        <div className="p-5 rounded-3xl border border-[#DCE3EC] bg-white shadow-sm space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[#526174]">
              RBAC / Tenant Denials (24h)
            </span>
            <ShieldAlert className="w-4 h-4 text-[#D97706]" aria-hidden="true" />
          </div>
          <p className="text-3xl font-extrabold text-[#14243A] font-mono">
            {posture ? posture.access_denied_24h : "—"}
          </p>
          <p className="text-[11px] text-[#526174]">
            {posture
              ? `${posture.scoped_users} tenant-scoped operators · ${posture.total_roles} roles`
              : "—"}
          </p>
        </div>

        {/* 4. Audit Hash-Chain Integrity */}
        <div className="p-5 rounded-3xl border border-[#DCE3EC] bg-white shadow-sm space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-[#526174]">
              Audit Chain Integrity
            </span>
            {posture?.audit_chain.valid !== false ? (
              <ShieldCheck className="w-4 h-4 text-[#15803D]" aria-hidden="true" />
            ) : (
              <ShieldAlert className="w-4 h-4 text-[#DC2626]" aria-hidden="true" />
            )}
          </div>
          <p
            data-testid="audit-chain-status"
            className={`text-xl font-extrabold ${
              posture?.audit_chain.valid === false
                ? "text-[#B91C1C]"
                : "text-[#166534]"
            }`}
          >
            {posture
              ? posture.audit_chain.valid
                ? "SHA-256 Verified"
                : "Tamper Detected"
              : "—"}
          </p>
          <p className="text-[11px] text-[#526174]">
            {posture
              ? `${posture.audit_chain.checked_entries} immutable log entries · ${posture.active_iot_devices} active IoT keys`
              : "Verifying cryptographic chain..."}
          </p>
        </div>
      </section>

      {/* Accessible Tablist (Tab 1: Vulnerabilities & Posture, Tab 2: Admin Roles & Tenant Access) */}
      <div className="border-b border-[#DCE3EC]">
        <div
          role="tablist"
          aria-label="Cybersecurity dashboard sections"
          className="flex items-center gap-2 overflow-x-auto"
        >
          <button
            type="button"
            role="tab"
            id="tab-posture"
            aria-selected={activeTab === "posture"}
            onClick={() => setActiveTab("posture")}
            className={`relative px-4 py-3 text-xs font-extrabold inline-flex items-center gap-2 whitespace-nowrap cursor-pointer border-b-2 transition ${
              activeTab === "posture"
                ? "border-[#123D78] text-[#123D78]"
                : "border-transparent text-[#526174] hover:text-[#14243A]"
            }`}
          >
            <ShieldCheck className="w-4 h-4" aria-hidden="true" />
            Vulnerability Findings ({findings.length})
          </button>

          {canManageRoles && (
            <button
              type="button"
              role="tab"
              id="tab-rbac"
              data-testid="tab-rbac-management"
              aria-selected={activeTab === "rbac"}
              onClick={() => setActiveTab("rbac")}
              className={`relative px-4 py-3 text-xs font-extrabold inline-flex items-center gap-2 whitespace-nowrap cursor-pointer border-b-2 transition ${
                activeTab === "rbac"
                  ? "border-[#123D78] text-[#123D78]"
                  : "border-transparent text-[#526174] hover:text-[#14243A]"
              }`}
            >
              <KeyRound className="w-4 h-4" aria-hidden="true" />
              Roles &amp; Tenant Access ({roles.length})
            </button>
          )}
        </div>
      </div>

      {/* Tab Panel 1: Vulnerability Findings Table */}
      <div
        role="tabpanel"
        aria-labelledby="tab-posture"
        hidden={activeTab !== "posture"}
      >
        <VulnerabilityTable
          findings={findings}
          loading={loadingData}
          canRetest={canWriteSecurity}
          onRetest={handleRetest}
        />
      </div>

      {/* Tab Panel 2: Admin Role & Tenant Access Management */}
      {canManageRoles && (
        <div
          role="tabpanel"
          aria-labelledby="tab-rbac"
          hidden={activeTab !== "rbac"}
          className="space-y-6"
        >
          <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
            {/* Existing Roles Matrix */}
            <section className="xl:col-span-2 rounded-3xl border border-[#DCE3EC] bg-white p-5 shadow-sm space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-base font-extrabold text-[#14243A]">
                    Active RBAC Roles &amp; Permission Matrix
                  </h2>
                  <p className="text-xs text-[#526174]">
                    Live permissions enforced in TenantScopingMiddleware prior to route execution.
                  </p>
                </div>
                <span className="text-xs font-mono font-bold text-[#123D78] bg-[#E8F1FB] px-3 py-1 rounded-full">
                  {roles.length} Roles
                </span>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {roles.map((role) => (
                  <div
                    key={role.id}
                    className="p-4 rounded-2xl border border-[#DCE3EC] bg-[#F8FAFC] space-y-2.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <h3 className="text-sm font-extrabold text-[#14243A]">
                          {role.name}
                        </h3>
                        <p className="text-[11px] text-[#526174]">
                          {role.description || "Custom RBAC role"}
                        </p>
                      </div>
                      <span className="px-2.5 py-1 rounded-full bg-white border border-[#DCE3EC] text-[10px] font-bold text-[#14243A] shrink-0">
                        {role.user_count} user{role.user_count === 1 ? "" : "s"}
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {role.permissions.length === 0 ? (
                        <span className="text-[11px] italic text-[#64748B]">
                          No permissions assigned
                        </span>
                      ) : (
                        role.permissions.map((perm) => (
                          <span
                            key={`${role.id}-${perm}`}
                            className="px-2 py-0.5 rounded-md bg-[#E8F1FB] text-[#123D78] font-mono text-[10px] font-bold"
                          >
                            {perm}
                          </span>
                        ))
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </section>

            {/* Create New Custom Role Form */}
            <section className="rounded-3xl border border-[#DCE3EC] bg-white p-5 shadow-sm space-y-4">
              <div>
                <h2 className="text-base font-extrabold text-[#14243A]">
                  Create Custom Role
                </h2>
                <p className="text-xs text-[#526174]">
                  POST /roles — validated against the canonical permission catalog.
                </p>
              </div>

              <form onSubmit={handleCreateRole} className="space-y-3.5 text-xs">
                <div className="space-y-1">
                  <label htmlFor="new-role-name" className="block font-bold text-[#14243A]">
                    Role Name
                  </label>
                  <input
                    id="new-role-name"
                    type="text"
                    required
                    minLength={2}
                    maxLength={50}
                    value={newRoleName}
                    onChange={(e) => setNewRoleName(e.target.value)}
                    placeholder="e.g. SecurityAuditor"
                    className="w-full px-3 py-2 rounded-xl border border-[#DCE3EC] bg-white text-[#14243A] focus:outline-none focus:ring-2 focus:ring-[#1769C2]"
                  />
                </div>

                <div className="space-y-1">
                  <label htmlFor="new-role-desc" className="block font-bold text-[#14243A]">
                    Description
                  </label>
                  <input
                    id="new-role-desc"
                    type="text"
                    maxLength={255}
                    value={newRoleDesc}
                    onChange={(e) => setNewRoleDesc(e.target.value)}
                    placeholder="Read-only compliance & audit reviewer"
                    className="w-full px-3 py-2 rounded-xl border border-[#DCE3EC] bg-white text-[#14243A] focus:outline-none focus:ring-2 focus:ring-[#1769C2]"
                  />
                </div>

                <fieldset className="space-y-1.5">
                  <legend className="font-bold text-[#14243A]">
                    Assigned Permissions ({selectedPerms.length})
                  </legend>
                  <div className="max-h-52 overflow-y-auto p-2.5 rounded-2xl border border-[#DCE3EC] bg-[#F8FAFC] space-y-1.5">
                    {permissionsCatalog.map((perm) => (
                      <label
                        key={perm.name}
                        className="flex items-start gap-2 p-1.5 rounded-xl hover:bg-white cursor-pointer"
                      >
                        <input
                          type="checkbox"
                          checked={selectedPerms.includes(perm.name)}
                          onChange={() => togglePermSelection(perm.name)}
                          className="mt-0.5 accent-[#123D78]"
                        />
                        <span className="leading-tight">
                          <span className="font-mono font-bold text-[#14243A] block">
                            {perm.name}
                          </span>
                          {perm.description && (
                            <span className="text-[10px] text-[#526174]">
                              {perm.description}
                            </span>
                          )}
                        </span>
                      </label>
                    ))}
                  </div>
                </fieldset>

                <button
                  type="submit"
                  disabled={creatingRole}
                  className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-[#123D78] hover:bg-[#1769C2] text-white font-bold shadow-sm disabled:opacity-60 transition cursor-pointer"
                >
                  <Plus className="w-4 h-4" aria-hidden="true" />
                  {creatingRole ? "Creating Role..." : "Create Role"}
                </button>
              </form>
            </section>
          </div>

          {/* User Role & Substation Tenant Assignment Table */}
          <section className="rounded-3xl border border-[#DCE3EC] bg-white shadow-sm overflow-hidden">
            <div className="p-5 border-b border-[#E5EBF3] bg-[#F8FAFC] flex items-center justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <Users className="w-5 h-5 text-[#123D78]" aria-hidden="true" />
                <div>
                  <h2 className="text-base font-extrabold text-[#14243A]">
                    Operator Role &amp; Substation Tenant Assignments
                  </h2>
                  <p className="text-xs text-[#526174]">
                    PUT /users/{"{id}"}/role — changes take effect immediately in middleware with last-Admin protection.
                  </p>
                </div>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead className="bg-[#F1F5F9] text-[11px] uppercase tracking-wider text-[#475569]">
                  <tr>
                    <th scope="col" className="py-3 px-5 font-bold">
                      Operator
                    </th>
                    <th scope="col" className="py-3 px-4 font-bold">
                      Assigned Role
                    </th>
                    <th scope="col" className="py-3 px-4 font-bold">
                      Substation Tenant Scope
                    </th>
                    <th scope="col" className="py-3 px-5 font-bold text-right">
                      Apply
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#E5EBF3]">
                  {users.map((u) => {
                    const draft = userDrafts[u.id] || {
                      role_name: u.role || "Technician",
                      substation_id: u.substation_id != null ? String(u.substation_id) : "",
                    };
                    return (
                      <tr key={u.id} className="hover:bg-[#F8FAFC]">
                        <td className="py-3.5 px-5">
                          <p className="font-bold text-[#14243A]">
                            {u.full_name || u.email}
                          </p>
                          <p className="text-[11px] font-mono text-[#526174]">
                            {u.email} {!u.is_active && "· (Deactivated)"}
                          </p>
                        </td>
                        <td className="py-3.5 px-4">
                          <select
                            aria-label={`Role for ${u.email}`}
                            value={draft.role_name}
                            onChange={(e) =>
                              setUserDrafts((prev) => ({
                                ...prev,
                                [u.id]: { ...draft, role_name: e.target.value },
                              }))
                            }
                            className="px-3 py-1.5 rounded-xl border border-[#DCE3EC] bg-white font-semibold text-[#14243A]"
                          >
                            {roles.map((r) => (
                              <option key={r.id} value={r.name}>
                                {r.name}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td className="py-3.5 px-4">
                          <select
                            aria-label={`Substation scope for ${u.email}`}
                            value={draft.substation_id}
                            onChange={(e) =>
                              setUserDrafts((prev) => ({
                                ...prev,
                                [u.id]: { ...draft, substation_id: e.target.value },
                              }))
                            }
                            className="px-3 py-1.5 rounded-xl border border-[#DCE3EC] bg-white font-semibold text-[#14243A]"
                          >
                            <option value="">Global (Unscoped / Admin)</option>
                            {substations.map((s) => (
                              <option key={s.id} value={String(s.id)}>
                                #{s.id} · {s.name} ({s.code})
                              </option>
                            ))}
                          </select>
                        </td>
                        <td className="py-3.5 px-5 text-right">
                          <button
                            type="button"
                            disabled={savingUserId === u.id}
                            onClick={() => void handleUpdateUserRole(u.id)}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#123D78] hover:bg-[#1769C2] text-white font-bold disabled:opacity-60 transition cursor-pointer"
                          >
                            <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                            {savingUserId === u.id ? "Saving..." : "Update"}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </main>
  );
}
