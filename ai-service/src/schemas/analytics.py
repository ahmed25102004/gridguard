"""
GridGuard AI - Analytics & Descriptive Statistics Pydantic v2 Schemas
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

================================================================================
ENGINEERING SPECIFICATION:
Conforms to IEEE Std 1366 and IEEE Std 493 reliability calculation guidelines.
All statistical output schemas mandate:
1. Sample Count (N)
2. Mean
3. Standard Deviation (Std)
4. Median (P50)
5. Percentile distributions (P25, P75, P95)
6. Explicit data cleanliness and exposure validation metrics.
================================================================================
"""

from typing import Dict, List, Optional, Any
from pydantic import BaseModel, ConfigDict, Field


class DescriptiveStatsSchema(BaseModel):
    """
    Comprehensive descriptive statistical distribution metrics for outage duration (MTTR).
    All outputs strictly mandate sample count (N), mean, std, median, and percentiles.
    """
    model_config = ConfigDict(from_attributes=True)

    n: int = Field(..., ge=0, description="Total sample count (N)")
    mean: float = Field(..., description="Mean outage duration in minutes")
    std: float = Field(..., ge=0, description="Sample standard deviation in minutes (ddof=1)")
    median: float = Field(..., description="Median (P50) outage duration in minutes")
    min: float = Field(..., description="Minimum recorded outage duration in minutes")
    max: float = Field(..., description="Maximum recorded outage duration in minutes")
    p25: float = Field(..., description="25th percentile outage duration in minutes")
    p50: float = Field(..., description="50th percentile (median) outage duration in minutes")
    p75: float = Field(..., description="75th percentile outage duration in minutes")
    p95: float = Field(..., description="95th percentile outage duration in minutes")
    excluded_invalid_count: int = Field(
        default=0,
        ge=0,
        description="Number of invalid, null, or negative records safely excluded",
    )


class DistributionItemSchema(BaseModel):
    """
    Category incident count and percentage distribution metric.
    """
    model_config = ConfigDict(from_attributes=True)

    category: str = Field(..., description="Category label name")
    count: int = Field(..., ge=0, description="Number of recorded failure incidents")
    percentage: float = Field(..., ge=0.0, le=100.0, description="Percentage of total dataset incidents (%)")


class WeatherConditionStatsSchema(BaseModel):
    """
    Outage duration metrics and incident frequency under a specific atmospheric weather condition.
    """
    model_config = ConfigDict(from_attributes=True)

    weather_condition: str = Field(..., description="Weather condition label (e.g., Sunny, Storm, Rainy)")
    count: int = Field(..., ge=0, description="Number of recorded outages under this weather regime")
    percentage: float = Field(..., ge=0.0, le=100.0, description="Percentage of total outages (%)")
    mean_duration: float = Field(..., description="Mean outage duration in minutes")
    median_duration: float = Field(..., description="Median outage duration in minutes")
    std_duration: float = Field(..., description="Standard deviation in minutes")
    p95_duration: float = Field(..., description="95th percentile outage duration in minutes")
    is_baseline: bool = Field(default=False, description="Whether this condition serves as comparative baseline (Sunny)")


class AnovaResultSchema(BaseModel):
    """
    Results of One-way ANOVA evaluating outage duration differences across weather groups.
    """
    model_config = ConfigDict(from_attributes=True)

    f_statistic: float = Field(..., description="F-distribution test statistic")
    p_value: float = Field(..., ge=0.0, le=1.0, description="Statistical p-value")
    is_significant: bool = Field(..., description="True if p-value < alpha (default 0.05)")
    alpha: float = Field(default=0.05, description="Significance threshold alpha")
    groups_evaluated: List[str] = Field(..., description="Weather condition groups evaluated in test")
    degrees_of_freedom_between: int = Field(..., ge=0, description="Degrees of freedom between groups (k - 1)")
    degrees_of_freedom_within: int = Field(..., ge=0, description="Degrees of freedom within groups (N - k)")
    interpretation: str = Field(..., description="Human-readable statistical interpretation")
    assumption_notes: str = Field(..., description="Levene test and variance homogeneity assumption verification")


class MannWhitneyResultSchema(BaseModel):
    """
    Results of non-parametric Mann-Whitney U test between condition and baseline.
    """
    model_config = ConfigDict(from_attributes=True)

    condition: str = Field(..., description="Target weather condition evaluated")
    baseline_condition: str = Field(..., description="Comparative baseline condition (Sunny)")
    u_statistic: float = Field(..., description="Mann-Whitney U test statistic")
    p_value: float = Field(..., ge=0.0, le=1.0, description="Raw unadjusted p-value")
    p_value_adjusted: float = Field(..., ge=0.0, le=1.0, description="Adjusted p-value after Bonferroni correction")
    is_significant: bool = Field(..., description="True if adjusted p-value < alpha")
    alpha: float = Field(default=0.05, description="Significance threshold alpha")
    correction_method: str = Field(..., description="Multiple comparison correction method applied (e.g. Bonferroni)")
    condition_n: int = Field(..., ge=0, description="Sample size of evaluated condition")
    baseline_n: int = Field(..., ge=0, description="Sample size of baseline condition")
    interpretation: str = Field(..., description="Scientific interpretation of the test result")


class RelativeRiskRequest(BaseModel):
    """
    Request payload to compute equipment relative failure risk given known operational exposure.
    """
    condition_exposure: float = Field(..., gt=0, description="Total operating exposure hours during evaluated condition")
    baseline_exposure: float = Field(..., gt=0, description="Total operating exposure hours during baseline condition")
    exposure_unit: str = Field(default="operating_hours", description="Descriptive exposure unit (e.g. operating_hours)")


class RelativeRiskResponse(BaseModel):
    """
    Relative risk computation output adhering to IEEE Std 493 reliability methodologies.
    """
    model_config = ConfigDict(from_attributes=True)

    condition: str = Field(..., description="Evaluated weather condition")
    baseline_condition: str = Field(..., description="Baseline condition")
    condition_failures: int = Field(..., ge=0, description="Recorded failures under condition")
    condition_exposure: float = Field(..., gt=0, description="Exposure units under condition")
    baseline_failures: int = Field(..., ge=0, description="Recorded failures under baseline")
    baseline_exposure: float = Field(..., gt=0, description="Exposure units under baseline")
    exposure_unit: str = Field(..., description="Exposure unit")
    condition_failure_rate: float = Field(..., description="Failures per exposure unit under condition")
    baseline_failure_rate: float = Field(..., description="Failures per exposure unit under baseline")
    relative_risk: float = Field(..., description="Relative Risk multiplier: Rate_condition / Rate_baseline")
    interpretation: str = Field(..., description="Operational interpretation of relative risk")


class FailureRateRequest(BaseModel):
    """
    Request payload for computing equipment failure rate (lambda) given external population.
    """
    denominator: float = Field(..., gt=0, description="Total installed equipment count or operating exposure")
    denominator_unit: str = Field(default="installed_assets", description="Descriptive unit for denominator")


class FailureRateResponse(BaseModel):
    """
    Computed failure rate adhering to IEEE Std 493.
    """
    model_config = ConfigDict(from_attributes=True)

    group: str = Field(..., description="Evaluated asset category or group")
    failure_count: int = Field(..., ge=0, description="Failure record count")
    denominator: float = Field(..., gt=0, description="Provided exposure or population denominator")
    denominator_unit: str = Field(..., description="Denominator unit")
    failure_rate: float = Field(..., description="Failure rate (lambda)")
    rate_description: str = Field(..., description="Descriptive rate summary string")


class OutageStatisticsResponse(BaseModel):
    """
    Primary API Response Schema for GET /analytics/outage-statistics.
    Aggregates MTTR, 95th percentile outage duration, grouped distributions,
    and weather impact analysis in a unified response under 50ms latency.
    """
    model_config = ConfigDict(from_attributes=True)

    service: str = Field(default="GridGuard Tabular ML Analytics Service")
    total_records: int = Field(..., ge=0, description="Total number of historical outage records analyzed")
    
    # 1. Overall MTTR & P95 (Required by Sprint 3 brief)
    mttr_minutes: float = Field(..., description="Overall Mean Time to Repair (MTTR) in minutes")
    p95_outage_duration_minutes: float = Field(..., description="95th percentile outage duration in minutes")
    overall_mttr: DescriptiveStatsSchema = Field(..., description="Complete global parametric & non-parametric metrics")

    # 2. Grouped MTTR Distributions
    mttr_by_asset_type: Dict[str, DescriptiveStatsSchema] = Field(
        ..., description="MTTR descriptive statistics grouped by Asset Type (Transformers, Switches, Cables, etc.)"
    )
    mttr_by_manufacturer: Dict[str, DescriptiveStatsSchema] = Field(
        ..., description="MTTR descriptive statistics grouped by OEM Manufacturer (ABB, Siemens, Schneider, etc.)"
    )
    mttr_by_age_category: Dict[str, DescriptiveStatsSchema] = Field(
        ..., description="MTTR descriptive statistics grouped by Asset Age (<5 yrs, 5-15 yrs, >15 yrs)"
    )
    mttr_by_outage_cause: Dict[str, DescriptiveStatsSchema] = Field(
        ..., description="MTTR descriptive statistics grouped by Outage Cause (Equipment Failure, Storm, etc.)"
    )

    # 3. Equipment Failure Distributions
    failure_distribution_by_asset_type: Dict[str, DistributionItemSchema] = Field(
        ..., description="Failure incident counts and percentage by Asset Type"
    )
    failure_distribution_by_manufacturer: Dict[str, DistributionItemSchema] = Field(
        ..., description="Failure incident counts and percentage by OEM Manufacturer"
    )
    failure_distribution_by_severity: Dict[str, DistributionItemSchema] = Field(
        ..., description="Failure incident counts and percentage by Failure Risk Severity (High, Medium, Low)"
    )
    failure_distribution_by_cause: Dict[str, DistributionItemSchema] = Field(
        ..., description="Failure incident counts and percentage by Outage Cause"
    )

    # 4. Weather Impact & Hypothesis Testing
    weather_condition_metrics: Dict[str, WeatherConditionStatsSchema] = Field(
        ..., description="Outage duration descriptive metrics across atmospheric weather regimes"
    )
    weather_anova: AnovaResultSchema = Field(
        ..., description="One-way ANOVA test evaluating duration differences across weather conditions"
    )
    weather_pairwise_mann_whitney: Dict[str, MannWhitneyResultSchema] = Field(
        ..., description="Pairwise non-parametric Mann-Whitney U tests against Sunny baseline (Bonferroni adjusted)"
    )

    # 5. Methodological & Scientific Attribution
    has_valid_exposure_denominator: bool = Field(
        default=False,
        description="Whether dataset contains operational exposure denominators (False for incident-only data)",
    )
    methodological_note: str = Field(
        ..., description="Scientific note explaining that Outage Duration is an operational KPI (IEEE Std 493)"
    )
    query_latency_ms: float = Field(
        ..., description="In-memory query retrieval latency in milliseconds (< 50ms SLA)"
    )
