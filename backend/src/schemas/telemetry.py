from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


def _first_present(raw: Dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in raw and raw[key] is not None and raw[key] != "":
            return raw[key]
    return None


class TelemetryReadingIn(BaseModel):
    """Normalized incoming sensor packet from ESP32 hardware, JSON export, or MQTT."""

    asset_id: str = Field(
        default="AST-ESP32-001",
        min_length=2,
        max_length=100,
        description="Equipment tag such as AST-TRF-001 or ast-trf-001",
    )
    substation_id: Optional[int] = Field(default=None, ge=1)
    asset_type: Optional[str] = Field(default=None, max_length=50)
    region: Optional[str] = Field(default=None, max_length=100)
    city: Optional[str] = Field(default=None, max_length=100)
    weather_condition: Optional[str] = Field(default=None, max_length=30)

    voltage_rms: Optional[float] = Field(default=None, ge=0.0, le=1000000.0)
    current_a: Optional[float] = Field(default=None, ge=0.0, le=100000.0)
    power_w: Optional[float] = Field(default=None, ge=0.0, le=100000000.0)
    temperature_c: Optional[float] = Field(default=None, ge=-60.0, le=300.0)
    load_percent: Optional[float] = Field(default=None, ge=0.0, le=500.0)
    frequency_hz: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    power_factor: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    sf6_pressure_bar: Optional[float] = Field(default=None, ge=0.0, le=20.0)
    health_score: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    failure_probability: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    synthetic_fault: Optional[str] = Field(default=None, max_length=80)
    source: Optional[str] = Field(default=None, max_length=40)
    topic: Optional[str] = Field(default=None, max_length=255)
    timestamp: Optional[datetime] = Field(default=None)

    @model_validator(mode="before")
    @classmethod
    def normalize_hardware_aliases(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)

        alias_map: dict[str, tuple[str, ...]] = {
            "asset_id": ("asset_id", "equipment_id", "device_id", "Asset_ID", "assetId"),
            "asset_type": ("asset_type", "Asset_Type", "type"),
            "region": ("region", "Region"),
            "city": ("city", "City"),
            "weather_condition": ("weather_condition", "Weather_Condition", "weather"),
            "voltage_rms": ("voltage_rms", "voltage", "voltage_v", "Voltage", "voltageRms"),
            "current_a": ("current_a", "current", "current_rms", "Current"),
            "power_w": ("power_w", "power", "active_power_w", "Power"),
            "temperature_c": (
                "temperature_c",
                "temperature",
                "oil_temp_c",
                "oil_temp",
                "temp_c",
                "Temperature",
            ),
            "load_percent": ("load_percent", "load", "load_percentage", "Load_Percentage"),
            "frequency_hz": ("frequency_hz", "frequency", "freq_hz", "freq", "Frequency"),
            "power_factor": ("power_factor", "pf", "cos_phi", "Power_Factor"),
            "sf6_pressure_bar": (
                "sf6_pressure_bar",
                "sf6_pressure",
                "gas_pressure_bar",
                "sf6_bar",
                "sf6_gas_pressure",
            ),
            "health_score": ("health_score", "Health_Score"),
            "failure_probability": ("failure_probability", "Failure_Probability"),
            "timestamp": ("timestamp", "recorded_at", "ts"),
        }
        for canonical, candidates in alias_map.items():
            if out.get(canonical) is None:
                found = _first_present(out, candidates)
                if found is not None:
                    out[canonical] = found

        if isinstance(out.get("asset_id"), str):
            out["asset_id"] = out["asset_id"].strip()

        if out.get("timestamp") is None:
            out["timestamp"] = datetime.now(timezone.utc)
        return out


class TelemetryReadingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    asset_code: str
    asset_pk: Optional[int] = None
    substation_id: Optional[int] = None
    asset_type: Optional[str] = None
    region: Optional[str] = None
    city: Optional[str] = None
    weather_condition: Optional[str] = None
    voltage_rms: Optional[float] = None
    current_a: Optional[float] = None
    power_w: Optional[float] = None
    temperature_c: Optional[float] = None
    load_percent: Optional[float] = None
    frequency_hz: Optional[float] = None
    power_factor: Optional[float] = None
    sf6_pressure_bar: Optional[float] = None
    health_score: Optional[float] = None
    failure_probability: Optional[float] = None
    synthetic_fault: Optional[str] = None
    source: str
    topic: Optional[str] = None
    recorded_at: datetime
    created_at: datetime


class TelemetryAlertResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    asset_code: str
    asset_pk: Optional[int] = None
    substation_id: Optional[int] = None
    reading_id: Optional[int] = None
    rule_code: str
    severity: str
    title: str
    message: str
    metric_name: Optional[str] = None
    metric_value: Optional[float] = None
    acknowledged: bool
    acknowledged_by_id: Optional[int] = None
    acknowledged_at: Optional[datetime] = None
    work_order_id: Optional[int] = None
    triggered_at: datetime
    updated_at: datetime


class TelemetryIngestResponse(BaseModel):
    ingested_count: int
    alerts_triggered: int
    readings: List[TelemetryReadingResponse]
    alerts: List[TelemetryAlertResponse]


class TelemetryAlertAckRequest(BaseModel):
    work_order_id: Optional[int] = Field(default=None, ge=1)


class TelemetryStatusResponse(BaseModel):
    mqtt_enabled: bool
    mqtt_connected: bool
    mqtt_broker: str
    mqtt_topic: str
    total_readings: int
    active_alerts: int
    critical_alerts: int
    last_reading_at: Optional[datetime] = None
