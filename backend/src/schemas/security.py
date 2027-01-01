from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


SeverityDisplay = Literal["Critical", "High", "Medium", "Low", "Info"]
FindingStatusDisplay = Literal["Confirmed", "Resolved", "Unverified", "False Positive"]


class RetestEntry(BaseModel):
    """Single historical verification/retest event on a vulnerability finding."""

    retested_at: str
    retested_by: str
    outcome: Literal["passed", "failed", "inconclusive"]
    previous_status: str
    new_status: str
    notes: Optional[str] = None


class VulnerabilityFindingOut(BaseModel):
    """Structured vulnerability finding rendered by the Cybersecurity Dashboard UI."""

    finding_id: str
    component: str
    title: str
    tool: str
    category: str
    severity: SeverityDisplay
    confidence_score: float = Field(..., ge=0.0, le=100.0)
    status: FindingStatusDisplay
    classification: str
    rule_id: str
    scanner_rule_id: Optional[str] = None
    explanation: str
    owasp: Optional[str] = None
    scenario: Optional[str] = None
    evidence_sha256: str
    retest_history: List[RetestEntry] = Field(default_factory=list)
    created_at: Optional[datetime] = None


class VulnerabilityFindingsListResponse(BaseModel):
    """Paginated/filtered list of vulnerability findings with aggregate counts."""

    total: int
    items: List[VulnerabilityFindingOut]
    severity_counts: Dict[str, int]
    status_counts: Dict[str, int]


class RetestFindingRequest(BaseModel):
    """Payload for POST /security/findings/{finding_id}/retest."""

    outcome: Literal["passed", "failed", "inconclusive"] = Field(
        ...,
        description="Retest verification outcome: 'passed' marks Resolved, 'failed' keeps Confirmed.",
    )
    notes: Optional[str] = Field(default=None, max_length=500)
    confidence_score: Optional[float] = Field(default=None, ge=0.0, le=100.0)


class FindingStatusUpdateRequest(BaseModel):
    """Payload for PATCH /security/findings/{finding_id}/status."""

    status: FindingStatusDisplay
    notes: Optional[str] = Field(default=None, max_length=500)


class AuditChainStatusOut(BaseModel):
    valid: bool
    checked_entries: int
    first_broken_id: Optional[int] = None
    reason: Optional[str] = None


class SecurityPostureResponse(BaseModel):
    """Real-time platform cybersecurity posture summary."""

    security_score: float = Field(..., ge=0.0, le=100.0)
    posture_grade: Literal["A", "B", "C", "D", "F"]
    total_findings: int
    confirmed_findings: int
    resolved_findings: int
    unverified_findings: int
    false_positive_findings: int
    open_critical: int
    open_high: int
    open_medium: int
    open_low: int
    access_denied_24h: int
    total_roles: int
    scoped_users: int
    active_iot_devices: int
    revoked_iot_devices: int
    audit_chain: AuditChainStatusOut
    evaluated_at: datetime


class SeedBaselineResponse(BaseModel):
    seeded: int
    total_findings: int
    message: str
