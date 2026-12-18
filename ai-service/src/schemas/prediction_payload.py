"""
GridGuard AI - Tabular ML Inference Payload Schemas (Pydantic v2)
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

Defines strict Pydantic v2 input/output contracts guaranteeing that incoming
grid asset feature vectors contain all 22 required dataset attributes while
allowing null/missing sensor readings to be safely imputed without 500 errors.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator


# Canonical 22 attributes from Smart_Grid_Asset_Management_50000.csv
REQUIRED_22_ATTRIBUTES: Tuple[str, ...] = (
    "Asset_ID",
    "Asset_Type",
    "Installation_Year",
    "Manufacturer",
    "Capacity_kVA",
    "Health_Score",
    "Failure_Risk",
    "Temperature",
    "Load_Percentage",
    "Weather_Condition",
    "Region",
    "City",
    "Maintenance_Cost",
    "Last_Maintenance",
    "Outage_ID",
    "Outage_Date",
    "Outage_Duration_Minutes",
    "Outage_Cause",
    "Customers_Affected",
    "Failure_Probability",
    "Maintenance_Required",
    "Predicted_Outage",
)

ModelChoice = Literal["lightgbm", "gradient_boosting", "ensemble"]
RiskLevel = Literal["Low", "Medium", "High", "Critical"]


class AssetFeaturePayload(BaseModel):
    """
    22-attribute grid asset feature vector schema.

    Every one of the 22 attributes is structurally required (omitting any key
    raises a 422 validation error), while sensor/telemetry values may be null
    (or NaN/Inf, normalized to None) so pre-compiled imputer defaults can
    safely handle sensor dropouts without raising 500 errors.

    Accepts both snake_case and CSV PascalCase field names.
    """

    model_config = ConfigDict(
        populate_by_name=True,
        extra="forbid",
    )

    asset_id: str = Field(
        ...,
        min_length=1,
        validation_alias=AliasChoices("asset_id", "Asset_ID"),
        description="Unique grid asset identifier (e.g. ASSET_00001)",
    )
    asset_type: Optional[str] = Field(
        ...,
        validation_alias=AliasChoices("asset_type", "Asset_Type"),
        description="Equipment category (Transformer, Circuit Breaker, Feeder, etc.)",
    )
    installation_year: Optional[int] = Field(
        ...,
        ge=1950,
        le=2100,
        validation_alias=AliasChoices("installation_year", "Installation_Year"),
        description="Commissioning year of the electrical asset",
    )
    manufacturer: Optional[str] = Field(
        ...,
        validation_alias=AliasChoices("manufacturer", "Manufacturer"),
        description="OEM manufacturer (ABB, Siemens, GE, Schneider Electric, etc.)",
    )
    capacity_kva: Optional[float] = Field(
        ...,
        validation_alias=AliasChoices("capacity_kva", "Capacity_kVA"),
        description="Rated apparent power capacity in kVA",
    )
    health_score: Optional[float] = Field(
        ...,
        validation_alias=AliasChoices("health_score", "Health_Score"),
        description="Composite asset health index (0-100)",
    )
    failure_risk: Optional[str] = Field(
        ...,
        validation_alias=AliasChoices("failure_risk", "Failure_Risk"),
        description="Categorical risk tier (Low, Medium, High, Critical)",
    )
    temperature: Optional[float] = Field(
        ...,
        validation_alias=AliasChoices("temperature", "Temperature"),
        description="Live oil/winding operating temperature in Celsius",
    )
    load_percentage: Optional[float] = Field(
        ...,
        validation_alias=AliasChoices("load_percentage", "Load_Percentage"),
        description="Current electrical load percentage (0-200%)",
    )
    weather_condition: Optional[str] = Field(
        ...,
        validation_alias=AliasChoices("weather_condition", "Weather_Condition"),
        description="Ambient weather regime (Sunny, Cloudy, Rainy, Heatwave, Storm)",
    )
    region: Optional[str] = Field(
        ...,
        validation_alias=AliasChoices("region", "Region"),
        description="Utility operating region",
    )
    city: Optional[str] = Field(
        ...,
        validation_alias=AliasChoices("city", "City"),
        description="Substation municipality / city",
    )
    maintenance_cost: Optional[float] = Field(
        ...,
        validation_alias=AliasChoices("maintenance_cost", "Maintenance_Cost"),
        description="Cumulative or latest maintenance expenditure (USD)",
    )
    last_maintenance: Optional[str] = Field(
        ...,
        validation_alias=AliasChoices("last_maintenance", "Last_Maintenance"),
        description="ISO date of last maintenance event",
    )
    outage_id: Optional[str] = Field(
        ...,
        validation_alias=AliasChoices("outage_id", "Outage_ID"),
        description="Historical outage record identifier (dropped pre-inference)",
    )
    outage_date: Optional[str] = Field(
        ...,
        validation_alias=AliasChoices("outage_date", "Outage_Date"),
        description="Historical outage timestamp (dropped pre-inference)",
    )
    outage_duration_minutes: Optional[float] = Field(
        ...,
        validation_alias=AliasChoices("outage_duration_minutes", "Outage_Duration_Minutes"),
        description="Historical outage duration in minutes (dropped pre-inference)",
    )
    outage_cause: Optional[str] = Field(
        ...,
        validation_alias=AliasChoices("outage_cause", "Outage_Cause"),
        description="Historical outage root cause (dropped pre-inference)",
    )
    customers_affected: Optional[int] = Field(
        ...,
        validation_alias=AliasChoices("customers_affected", "Customers_Affected"),
        description="Historical customers impacted (dropped pre-inference)",
    )
    failure_probability: Optional[float] = Field(
        ...,
        validation_alias=AliasChoices("failure_probability", "Failure_Probability"),
        description="Prior/reference failure probability slot (ignored by model to prevent leakage)",
    )
    maintenance_required: Optional[Union[bool, int, str]] = Field(
        ...,
        validation_alias=AliasChoices("maintenance_required", "Maintenance_Required"),
        description="Maintenance flag slot (dropped pre-inference)",
    )
    predicted_outage: Optional[Union[bool, int, str]] = Field(
        ...,
        validation_alias=AliasChoices("predicted_outage", "Predicted_Outage"),
        description="Prior outage prediction flag slot (dropped pre-inference)",
    )

    @field_validator(
        "capacity_kva",
        "health_score",
        "temperature",
        "load_percentage",
        "maintenance_cost",
        "outage_duration_minutes",
        "failure_probability",
        mode="after",
    )
    @classmethod
    def _sanitize_non_finite_floats(cls, value: Optional[float]) -> Optional[float]:
        """Convert NaN/Inf telemetry readings to None so pre-compiled imputers handle them safely."""
        if value is None:
            return None
        if math.isnan(value) or math.isinf(value):
            return None
        return float(value)

    @field_validator(
        "asset_type",
        "manufacturer",
        "failure_risk",
        "weather_condition",
        "region",
        "city",
        mode="after",
    )
    @classmethod
    def _normalize_blank_strings(cls, value: Optional[str]) -> Optional[str]:
        """Treat empty/whitespace-only categorical strings as missing for mode imputation."""
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None

    def to_feature_dict(self) -> Dict[str, Any]:
        """Return canonical PascalCase dictionary matching the training feature schema."""
        return {
            "Asset_ID": self.asset_id,
            "Asset_Type": self.asset_type,
            "Installation_Year": self.installation_year,
            "Manufacturer": self.manufacturer,
            "Capacity_kVA": self.capacity_kva,
            "Health_Score": self.health_score,
            "Failure_Risk": self.failure_risk,
            "Temperature": self.temperature,
            "Load_Percentage": self.load_percentage,
            "Weather_Condition": self.weather_condition,
            "Region": self.region,
            "City": self.city,
            "Maintenance_Cost": self.maintenance_cost,
            "Last_Maintenance": self.last_maintenance,
            "Outage_ID": self.outage_id,
            "Outage_Date": self.outage_date,
            "Outage_Duration_Minutes": self.outage_duration_minutes,
            "Outage_Cause": self.outage_cause,
            "Customers_Affected": self.customers_affected,
            "Failure_Probability": self.failure_probability,
            "Maintenance_Required": self.maintenance_required,
            "Predicted_Outage": self.predicted_outage,
        }


class SinglePredictionRequest(AssetFeaturePayload):
    """Single-asset failure-risk inference request containing all 22 required attributes."""

    model_name: ModelChoice = Field(
        default="lightgbm",
        description="ONNX model backend: 'lightgbm' (default), 'gradient_boosting', or 'ensemble'",
    )


class BatchPredictionRequest(BaseModel):
    """Batch failure-risk inference request for up to 5,000 grid assets."""

    model_config = ConfigDict(extra="forbid")

    assets: List[AssetFeaturePayload] = Field(
        ...,
        min_length=1,
        max_length=5000,
        description="List of 22-attribute grid asset feature vectors",
    )
    model_name: ModelChoice = Field(
        default="lightgbm",
        description="ONNX model backend to run across the batch",
    )


class AssetRiskPrediction(BaseModel):
    """Failure-risk prediction result for a single grid asset."""

    asset_id: str
    failure_probability: float = Field(..., ge=0.0, le=1.0)
    risk_level: RiskLevel
    model_used: str
    imputed_fields: List[str] = Field(default_factory=list)


class SinglePredictionResponse(AssetRiskPrediction):
    """Response for POST /predict/failure-risk."""

    inference_latency_ms: float = Field(..., ge=0.0)


class BatchPredictionResponse(BaseModel):
    """Response for POST /predict/batch-risk."""

    total_assets: int = Field(..., ge=1)
    model_used: str
    batch_latency_ms: float = Field(..., ge=0.0)
    per_asset_avg_ms: float = Field(..., ge=0.0)
    predictions: List[AssetRiskPrediction]


class InferenceStatusResponse(BaseModel):
    """Health, parity, and memory footprint telemetry for ONNX Runtime sessions."""

    status: str
    default_model: str
    loaded_models: List[str]
    num_features: int
    required_attribute_count: int
    intra_op_num_threads: int
    inter_op_num_threads: int
    session_memory_mb: float
    parity_verified: bool
    parity_metrics: Dict[str, float]
