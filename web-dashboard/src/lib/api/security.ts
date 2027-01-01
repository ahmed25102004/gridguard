import { apiFetch } from "./client";

export type FindingSeverity = "Critical" | "High" | "Medium" | "Low" | "Info";
export type FindingStatus =
  | "Confirmed"
  | "Resolved"
  | "Unverified"
  | "False Positive";
export type RetestOutcome = "passed" | "failed" | "inconclusive";

export interface RetestHistoryEntry {
  retested_at: string;
  retested_by: string;
  outcome: RetestOutcome;
  previous_status: string;
  new_status: string;
  notes?: string | null;
}

export interface VulnerabilityFindingItem {
  finding_id: string;
  component: string;
  title: string;
  tool: string;
  category: string;
  severity: FindingSeverity;
  confidence_score: number;
  status: FindingStatus;
  classification: string;
  rule_id: string;
  scanner_rule_id?: string | null;
  explanation: string;
  owasp?: string | null;
  scenario?: string | null;
  evidence_sha256: string;
  retest_history: RetestHistoryEntry[];
  created_at?: string | null;
}

export interface VulnerabilityFindingsResponse {
  total: number;
  items: VulnerabilityFindingItem[];
  severity_counts: Record<string, number>;
  status_counts: Record<string, number>;
}

export interface AuditChainStatus {
  valid: boolean;
  checked_entries: number;
  first_broken_id?: number | null;
  reason?: string | null;
}

export interface SecurityPostureSummary {
  security_score: number;
  posture_grade: "A" | "B" | "C" | "D" | "F";
  total_findings: number;
  confirmed_findings: number;
  resolved_findings: number;
  unverified_findings: number;
  false_positive_findings: number;
  open_critical: number;
  open_high: number;
  open_medium: number;
  open_low: number;
  access_denied_24h: number;
  total_roles: number;
  scoped_users: number;
  active_iot_devices: number;
  revoked_iot_devices: number;
  audit_chain: AuditChainStatus;
  evaluated_at: string;
}

export interface RetestPayload {
  outcome: RetestOutcome;
  notes?: string;
  confidence_score?: number;
}

export interface SeedBaselineResult {
  seeded: number;
  total_findings: number;
  message: string;
}

export async function fetchSecurityPosture(): Promise<SecurityPostureSummary> {
  return apiFetch<SecurityPostureSummary>("/security/posture");
}

export async function fetchVulnerabilityFindings(params?: {
  severity?: string;
  status?: string;
  search?: string;
}): Promise<VulnerabilityFindingsResponse> {
  const query = new URLSearchParams();
  if (params?.severity && params.severity !== "All") {
    query.set("severity", params.severity);
  }
  if (params?.status && params.status !== "All") {
    query.set("status", params.status);
  }
  if (params?.search?.trim()) {
    query.set("search", params.search.trim());
  }
  const qs = query.toString();
  return apiFetch<VulnerabilityFindingsResponse>(
    `/security/findings${qs ? `?${qs}` : ""}`
  );
}

export async function submitFindingRetest(
  findingId: string,
  payload: RetestPayload
): Promise<VulnerabilityFindingItem> {
  return apiFetch<VulnerabilityFindingItem>(
    `/security/findings/${encodeURIComponent(findingId)}/retest`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function seedSecurityBaseline(): Promise<SeedBaselineResult> {
  return apiFetch<SeedBaselineResult>("/security/findings/seed-baseline", {
    method: "POST",
  });
}
