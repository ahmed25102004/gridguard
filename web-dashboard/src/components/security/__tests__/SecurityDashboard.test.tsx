import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SecurityDashboardPage from "../../../app/security/page";
import { VulnerabilityTable } from "../VulnerabilityTable";
import * as authApi from "../../../lib/api/auth";
import * as rolesApi from "../../../lib/api/roles";
import * as securityApi from "../../../lib/api/security";
import * as substationsApi from "../../../lib/api/substations";
import type {
  SecurityPostureSummary,
  VulnerabilityFindingItem,
} from "../../../lib/api/security";

const SAMPLE_FINDINGS: VulnerabilityFindingItem[] = [
  {
    finding_id: "GG-SEC-001",
    component: "backend/routes/assets.py (GET /assets/{id})",
    title: "Cross-Substation Asset IDOR Probe",
    tool: "owasp-zap",
    category: "access_control",
    severity: "Critical",
    confidence_score: 99.0,
    status: "Resolved",
    classification: "resolved",
    rule_id: "R-IDOR-01",
    explanation: "TenantScopingMiddleware blocks cross-substation probes.",
    owasp: "A01:2021 Broken Access Control",
    evidence_sha256: "abc123def456",
    retest_history: [
      {
        retested_at: "2027-01-01T10:00:00Z",
        retested_by: "appsec@gridguard.ai",
        outcome: "passed",
        previous_status: "Confirmed",
        new_status: "Resolved",
        notes: "Verified zero cross-tenant leakage in pytest.",
      },
    ],
  },
  {
    finding_id: "GG-SEC-002",
    component: "backend/helpers/auth.py (SECRET_KEY)",
    title: "Default JWT Secret Fallback Present",
    tool: "bandit",
    category: "cryptography",
    severity: "High",
    confidence_score: 94.5,
    status: "Confirmed",
    classification: "confirmed",
    rule_id: "R-SECRET-02",
    explanation: "Use 64-byte random secret in production environment.",
    owasp: "A02:2021 Cryptographic Failures",
    evidence_sha256: "789ghi012jkl",
    retest_history: [],
  },
  {
    finding_id: "GG-SEC-004",
    component: "backend/src/main.py (CORSMiddleware)",
    title: "Permissive Wildcard CORS Fallback",
    tool: "trivy",
    category: "misconfiguration",
    severity: "Medium",
    confidence_score: 89.0,
    status: "Confirmed",
    classification: "confirmed",
    rule_id: "R-CORS-04",
    explanation: "Set explicit CORS_ORIGINS in production.",
    owasp: "A05:2021 Security Misconfiguration",
    evidence_sha256: "mno345pqr678",
    retest_history: [],
  },
  {
    finding_id: "GG-SEC-005",
    component: "backend/middleware/security_headers.py",
    title: "CSP & HSTS Security Headers",
    tool: "owasp-zap",
    category: "security_headers",
    severity: "Low",
    confidence_score: 97.0,
    status: "Resolved",
    classification: "resolved",
    rule_id: "R-HEADERS-05",
    explanation: "Security headers validated.",
    owasp: "A05:2021 Security Misconfiguration",
    evidence_sha256: "stu901vwx234",
    retest_history: [],
  },
];

const SAMPLE_POSTURE: SecurityPostureSummary = {
  security_score: 83.0,
  posture_grade: "B",
  total_findings: 4,
  confirmed_findings: 2,
  resolved_findings: 2,
  unverified_findings: 0,
  false_positive_findings: 0,
  open_critical: 0,
  open_high: 1,
  open_medium: 1,
  open_low: 0,
  access_denied_24h: 5,
  total_roles: 3,
  scoped_users: 4,
  active_iot_devices: 2,
  revoked_iot_devices: 0,
  audit_chain: {
    valid: true,
    checked_entries: 42,
  },
  evaluated_at: "2027-01-01T12:00:00Z",
};

describe("VulnerabilityTable Component Security & Instant Filtering", () => {
  it("renders Component, Severity Badge, Confidence Score, Status, and Retest History", () => {
    render(<VulnerabilityTable findings={SAMPLE_FINDINGS} canRetest={false} />);

    expect(screen.getByTestId("visible-findings-count")).toHaveTextContent("4");
    expect(screen.getByText("backend/routes/assets.py (GET /assets/{id})")).toBeInTheDocument();
    expect(screen.getByTestId("severity-badge-GG-SEC-001")).toHaveTextContent("Critical");
    expect(screen.getByTestId("confidence-score-GG-SEC-001")).toHaveTextContent("99.0%");
    expect(screen.getByTestId("status-badge-GG-SEC-001")).toHaveTextContent("Resolved");
    expect(screen.getByTestId("retest-history-toggle-GG-SEC-001")).toHaveTextContent("1 retest");

    // Expand retest history timeline
    fireEvent.click(screen.getByTestId("retest-history-toggle-GG-SEC-001"));
    expect(screen.getByTestId("retest-history-panel-GG-SEC-001")).toBeInTheDocument();
    expect(screen.getByText("Verified zero cross-tenant leakage in pytest.")).toBeInTheDocument();
  });

  it("supports instant filtering by Severity (Critical, High, Medium, Low) and Status (Confirmed, Resolved)", () => {
    render(<VulnerabilityTable findings={SAMPLE_FINDINGS} />);

    // Filter by Severity = Critical
    fireEvent.click(screen.getByTestId("severity-filter-critical"));
    expect(screen.getByTestId("visible-findings-count")).toHaveTextContent("1");
    expect(screen.getByTestId("finding-row-GG-SEC-001")).toBeInTheDocument();
    expect(screen.queryByTestId("finding-row-GG-SEC-002")).not.toBeInTheDocument();

    // Filter by Severity = High
    fireEvent.click(screen.getByTestId("severity-filter-high"));
    expect(screen.getByTestId("visible-findings-count")).toHaveTextContent("1");
    expect(screen.getByTestId("finding-row-GG-SEC-002")).toBeInTheDocument();

    // Reset to All Severity, then filter by Status = Confirmed
    fireEvent.click(screen.getByTestId("severity-filter-all"));
    fireEvent.click(screen.getByTestId("status-filter-confirmed"));
    expect(screen.getByTestId("visible-findings-count")).toHaveTextContent("2");
    expect(screen.getByTestId("finding-row-GG-SEC-002")).toBeInTheDocument();
    expect(screen.getByTestId("finding-row-GG-SEC-004")).toBeInTheDocument();
    expect(screen.queryByTestId("finding-row-GG-SEC-001")).not.toBeInTheDocument();

    // Filter by Status = Resolved
    fireEvent.click(screen.getByTestId("status-filter-resolved"));
    expect(screen.getByTestId("visible-findings-count")).toHaveTextContent("2");
    expect(screen.getByTestId("finding-row-GG-SEC-001")).toBeInTheDocument();
    expect(screen.getByTestId("finding-row-GG-SEC-005")).toBeInTheDocument();

    // Combine Severity = Low + Status = Resolved
    fireEvent.click(screen.getByTestId("severity-filter-low"));
    expect(screen.getByTestId("visible-findings-count")).toHaveTextContent("1");
    expect(screen.getByTestId("finding-row-GG-SEC-005")).toBeInTheDocument();
  });

  it("safely escapes XSS payloads in finding component and explanation fields", () => {
    const xssFinding: VulnerabilityFindingItem = {
      ...SAMPLE_FINDINGS[1],
      finding_id: "GG-SEC-XSS",
      component: "<script>window.__xss=1</script><img src=x onerror=alert(1)>",
      explanation: "<svg/onload=alert('xss')>",
    };
    const { container } = render(<VulnerabilityTable findings={[xssFinding]} />);

    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(
      screen.getByText("<script>window.__xss=1</script><img src=x onerror=alert(1)>")
    ).toBeInTheDocument();
  });

  it("hides Record Retest controls when canRetest is false and submits retest when Admin confirms", async () => {
    const onRetest = vi.fn().mockResolvedValue(undefined);
    const { rerender } = render(
      <VulnerabilityTable findings={[SAMPLE_FINDINGS[1]]} canRetest={false} />
    );
    expect(screen.queryByTestId("retest-action-GG-SEC-002")).not.toBeInTheDocument();

    rerender(
      <VulnerabilityTable
        findings={[SAMPLE_FINDINGS[1]]}
        canRetest={true}
        onRetest={onRetest}
      />
    );
    fireEvent.click(screen.getByTestId("retest-action-GG-SEC-002"));
    fireEvent.change(screen.getByLabelText(/Verification Notes/i), {
      target: { value: "Rotated JWT_SECRET_KEY in production" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Retest Result/i }));

    await waitFor(() => {
      expect(onRetest).toHaveBeenCalledWith("GG-SEC-002", {
        outcome: "passed",
        notes: "Rotated JWT_SECRET_KEY in production",
      });
    });
  });
});

describe("SecurityDashboardPage RBAC & Role Management Security", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("blocks Technician with HTTP 403 Access Denied view without calling security APIs", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue({
      id: 4,
      email: "tech@gridguard.ai",
      full_name: "Field Tech",
      is_active: true,
      role: "Technician",
      substation_id: 1,
      permissions: ["substations:read", "assets:read", "work_orders:execute"],
    });
    const postureSpy = vi.spyOn(securityApi, "fetchSecurityPosture");
    const rolesSpy = vi.spyOn(rolesApi, "fetchRoles");

    render(<SecurityDashboardPage />);

    await waitFor(() => {
      expect(screen.getByTestId("security-access-denied")).toBeInTheDocument();
    });
    expect(postureSpy).not.toHaveBeenCalled();
    expect(rolesSpy).not.toHaveBeenCalled();
  });

  it("grants Engineer read-only security posture access without Retest or Role Management controls", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue({
      id: 2,
      email: "eng@gridguard.ai",
      full_name: "Grid Engineer",
      is_active: true,
      role: "Engineer",
      substation_id: 1,
      permissions: ["security:read", "assets:write", "work_orders:write"],
    });
    vi.spyOn(securityApi, "fetchSecurityPosture").mockResolvedValue(SAMPLE_POSTURE);
    vi.spyOn(securityApi, "fetchVulnerabilityFindings").mockResolvedValue({
      total: SAMPLE_FINDINGS.length,
      items: SAMPLE_FINDINGS,
      severity_counts: { Critical: 1, High: 1, Medium: 1, Low: 1 },
      status_counts: { Confirmed: 2, Resolved: 2 },
    });
    const rolesSpy = vi.spyOn(rolesApi, "fetchRoles");

    render(<SecurityDashboardPage />);

    await waitFor(() => {
      expect(screen.getByTestId("posture-score-value")).toHaveTextContent("83.0%");
    });
    expect(screen.getByTestId("audit-chain-status")).toHaveTextContent("SHA-256 Verified");
    expect(screen.queryByTestId("seed-baseline-btn")).not.toBeInTheDocument();
    expect(screen.queryByTestId("tab-rbac-management")).not.toBeInTheDocument();
    expect(screen.queryByTestId("retest-action-GG-SEC-002")).not.toBeInTheDocument();
    expect(rolesSpy).not.toHaveBeenCalled();
  });

  it("grants Admin full Security Posture, Retest, and Roles & Tenant Management tabs", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue({
      id: 1,
      email: "appsec@gridguard.ai",
      full_name: "AppSec Admin",
      is_active: true,
      role: "Admin",
      substation_id: null,
      permissions: ["security:read", "security:write", "roles:manage", "users:manage"],
    });
    vi.spyOn(securityApi, "fetchSecurityPosture").mockResolvedValue(SAMPLE_POSTURE);
    vi.spyOn(securityApi, "fetchVulnerabilityFindings").mockResolvedValue({
      total: SAMPLE_FINDINGS.length,
      items: SAMPLE_FINDINGS,
      severity_counts: { Critical: 1, High: 1, Medium: 1, Low: 1 },
      status_counts: { Confirmed: 2, Resolved: 2 },
    });
    vi.spyOn(rolesApi, "fetchRoles").mockResolvedValue([
      {
        id: 1,
        name: "Admin",
        description: "Full admin",
        permissions: ["roles:manage", "users:manage", "security:write"],
        user_count: 1,
        is_system_role: true,
      },
      {
        id: 2,
        name: "Engineer",
        description: "Grid engineer",
        permissions: ["assets:write", "work_orders:write"],
        user_count: 2,
        is_system_role: true,
      },
    ]);
    vi.spyOn(rolesApi, "fetchPermissionsCatalog").mockResolvedValue([
      { id: 1, name: "assets:read", description: "Read assets" },
      { id: 2, name: "security:read", description: "Read security posture" },
    ]);
    vi.spyOn(rolesApi, "fetchPlatformUsers").mockResolvedValue([
      {
        id: 2,
        email: "eng@gridguard.ai",
        full_name: "Grid Engineer",
        role: "Engineer",
        substation_id: 1,
        is_active: true,
      },
    ]);
    vi.spyOn(substationsApi, "fetchSubstations").mockResolvedValue([
      {
        id: 1,
        name: "Cairo North Primary",
        code: "SUB-CAI-01",
        location: "30.04, 31.23",
        voltage_level_kv: 220,
        status: "OPERATIONAL",
        asset_count: 8,
        feeder_count: 2,
        created_at: "2026-12-01T10:00:00Z",
        updated_at: "2026-12-01T10:00:00Z",
      },
    ]);

    render(<SecurityDashboardPage />);

    await waitFor(() => {
      expect(screen.getByTestId("seed-baseline-btn")).toBeInTheDocument();
      expect(screen.getByTestId("tab-rbac-management")).toBeInTheDocument();
    });

    // Switch to Roles & Tenant Access tab
    fireEvent.click(screen.getByTestId("tab-rbac-management"));
    expect(screen.getByText("Active RBAC Roles & Permission Matrix")).toBeInTheDocument();
    expect(screen.getByText("Operator Role & Substation Tenant Assignments")).toBeInTheDocument();
  });
});
