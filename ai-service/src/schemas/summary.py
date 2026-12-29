"""
GridGuard AI - Automated Inspection Report Summarizer Schemas (Sprint 7, Student 4)

Pydantic v2 request/response contracts for `POST /agents/summarize-asset` supporting
30-day telemetry history, outage records, technician work logs, threshold breaches,
MTTR statistics, verbatim OEM manual citations, and on-demand Markdown/PDF export.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Literal, Optional
import uuid

from pydantic import BaseModel, Field


class TelemetryRecordInput(BaseModel):
    """Single historical telemetry observation within the asset inspection window."""

    timestamp: Optional[datetime] = None
    temperature_c: Optional[float] = None
    load_percent: Optional[float] = None
    sf6_pressure_bar: Optional[float] = None
    voltage_rms: Optional[float] = None
    current_a: Optional[float] = None
    frequency_hz: Optional[float] = None
    health_score: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    failure_probability: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    synthetic_fault: Optional[str] = Field(default=None, max_length=80)


class OutageRecordInput(BaseModel):
    """Historical outage event associated with the asset."""

    outage_id: Optional[str] = Field(default=None, max_length=64)
    started_at: Optional[datetime] = None
    restored_at: Optional[datetime] = None
    duration_minutes: Optional[float] = Field(default=None, ge=0.0)
    outage_cause: Optional[str] = Field(default=None, max_length=160)
    customers_affected: int = Field(default=0, ge=0)


class TechnicianWorkLogInput(BaseModel):
    """Maintenance work order or field technician repair log entry."""

    work_order_id: Optional[int] = None
    work_order_number: Optional[str] = Field(default=None, max_length=64)
    title: str = Field(default="Maintenance Work Order", max_length=200)
    status: str = Field(default="Completed", max_length=40)
    priority: str = Field(default="Medium", max_length=30)
    technician_name: Optional[str] = Field(default=None, max_length=120)
    outage_cause: Optional[str] = Field(default=None, max_length=160)
    resolution_notes: Optional[str] = None
    notes: Optional[str] = None
    created_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class ThresholdBreachInput(BaseModel):
    """SCADA threshold breach or fault alert triggered during the window."""

    rule_code: str = Field(..., max_length=80)
    severity: str = Field(default="WARNING", max_length=20)
    metric_name: Optional[str] = Field(default=None, max_length=64)
    metric_value: Optional[float] = None
    threshold: Optional[float] = None
    title: Optional[str] = Field(default=None, max_length=160)
    triggered_at: Optional[datetime] = None


class SummarizeAssetRequest(BaseModel):
    """Request payload for `POST /agents/summarize-asset`."""

    asset_id: str = Field(..., min_length=1, max_length=100)
    asset_pk: Optional[int] = Field(default=None, ge=1)
    asset_name: Optional[str] = Field(default=None, max_length=160)
    asset_type: Optional[str] = Field(default=None, max_length=64)
    manufacturer: Optional[str] = Field(default=None, max_length=100)
    model_number: Optional[str] = Field(default=None, max_length=100)
    substation_id: Optional[int] = Field(default=None, ge=1)
    substation_name: Optional[str] = Field(default=None, max_length=160)
    linked_manual_id: Optional[str] = Field(default=None, max_length=120)

    window_days: int = Field(default=30, ge=1, le=365)
    output_format: Literal["json", "markdown", "pdf"] = Field(default="json")
    language: Literal["en", "ar"] = Field(default="en")

    # Optional pre-fetched operational records; if omitted, the agent can fetch
    # them from BACKEND_API_URL when an auth_token is supplied.
    telemetry_history: Optional[List[TelemetryRecordInput]] = None
    outage_records: Optional[List[OutageRecordInput]] = None
    work_logs: Optional[List[TechnicianWorkLogInput]] = None
    threshold_breaches: Optional[List[ThresholdBreachInput]] = None

    # Strict token & latency guardrails (SLA: < 3.5 seconds)
    max_tokens: int = Field(default=500, ge=120, le=800)
    max_latency_seconds: float = Field(default=3.5, ge=0.5, le=10.0)
    use_llm: bool = Field(default=True)


class MetricSummary(BaseModel):
    reading_count: int = 0
    avg_temperature_c: Optional[float] = None
    min_temperature_c: Optional[float] = None
    max_temperature_c: Optional[float] = None
    p95_temperature_c: Optional[float] = None
    avg_load_percent: Optional[float] = None
    max_load_percent: Optional[float] = None
    min_sf6_pressure_bar: Optional[float] = None
    avg_sf6_pressure_bar: Optional[float] = None
    avg_health_score: Optional[float] = None
    min_health_score: Optional[float] = None
    max_failure_probability: Optional[float] = None


class AnomalySummary(BaseModel):
    evaluated_count: int = 0
    anomaly_count: int = 0
    anomaly_rate_percent: float = 0.0
    dominant_anomaly_types: Dict[str, int] = Field(default_factory=dict)
    highest_severity: str = "NONE"
    highlights: List[str] = Field(default_factory=list)


class RepeatedBreachSummary(BaseModel):
    rule_code: str
    count: int
    severity: str = "WARNING"
    metric_name: Optional[str] = None
    max_value: Optional[float] = None
    min_value: Optional[float] = None
    repeated: bool = False


class MTTRSummary(BaseModel):
    outage_count: int = 0
    total_customers_affected: int = 0
    asset_mttr_minutes: Optional[float] = None
    asset_median_mttr_minutes: Optional[float] = None
    dominant_outage_cause: Optional[str] = None
    benchmark_asset_type: Optional[str] = None
    benchmark_mttr_minutes: Optional[float] = None
    benchmark_p95_minutes: Optional[float] = None


class VerbatimManualReference(BaseModel):
    manual_id: str
    document_name: str
    manufacturer: str
    page_num: int
    printed_page: Optional[int] = None
    section_title: Optional[str] = None
    similarity_score: float = 0.0
    verbatim_excerpt: str


class ExecutiveSummaryParagraphs(BaseModel):
    """Strictly structured 3-paragraph executive substation asset health summary."""

    paragraph_1_operational_health: str
    paragraph_2_anomalies_and_breaches: str
    paragraph_3_oem_maintenance_actions: str

    def as_list(self) -> List[str]:
        return [
            self.paragraph_1_operational_health,
            self.paragraph_2_anomalies_and_breaches,
            self.paragraph_3_oem_maintenance_actions,
        ]


class AssetInspectionSummaryResponse(BaseModel):
    report_id: str = Field(default_factory=lambda: f"INSP-{uuid.uuid4().hex[:12].upper()}")
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    asset_id: str
    asset_name: str
    asset_type: str
    manufacturer: str
    model_number: Optional[str] = None
    substation_name: Optional[str] = None
    window_days: int = 30

    data_completeness: Literal["complete", "sparse", "empty"] = "complete"
    sparse_data_notice: Optional[str] = None

    executive_paragraphs: ExecutiveSummaryParagraphs
    key_metrics: MetricSummary
    anomalies: AnomalySummary
    repeated_breaches: List[RepeatedBreachSummary] = Field(default_factory=list)
    mttr_stats: MTTRSummary
    work_logs_analyzed: int = 0
    work_log_highlights: List[str] = Field(default_factory=list)
    recommended_actions: List[str] = Field(default_factory=list)
    verbatim_references: List[VerbatimManualReference] = Field(default_factory=list)

    markdown_report: str
    grounding_verified: bool = True
    synthesis_mode: Literal["llm_chain", "deterministic_grounded"] = "deterministic_grounded"
    provider_used: Optional[str] = None
    token_budget: int = 500
    prompt_tokens_estimate: int = 0
    completion_tokens_estimate: int = 0
    generation_ms: float = 0.0
    within_latency_sla: bool = True
