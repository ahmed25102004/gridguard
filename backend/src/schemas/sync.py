from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from ..models.sync_log import ConflictStrategy

SyncEntityType = Literal["work_order", "work_log", "asset", "alert"]
SyncOperationType = Literal["create", "update", "status_transition", "acknowledge"]


class SyncPullRequest(BaseModel):
    """Delta pull request sent by offline-first mobile clients."""

    device_id: str = Field(..., min_length=2, max_length=128)
    last_sync_timestamp: Optional[datetime] = Field(
        default=None,
        description="UTC watermark of last completed pull; omit for initial full bootstrap.",
    )
    substation_id: Optional[int] = None
    entity_types: List[SyncEntityType] = Field(
        default_factory=lambda: ["work_order", "asset", "alert", "work_log"]
    )
    limit: int = Field(default=200, ge=1, le=1000)
    cursor: int = Field(default=0, ge=0)


class SyncWorkOrderItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    work_order_number: Optional[str] = None
    title: str
    description: Optional[str] = None
    resolution_notes: Optional[str] = None
    substation_id: Optional[int] = None
    equipment_id: Optional[str] = None
    asset_id: Optional[int] = None
    status: str
    priority: str
    outage_cause: Optional[str] = None
    affected_customers_count: int = 0
    assigned_to_id: Optional[int] = None
    created_by_id: int
    version_id: int
    scheduled_date: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    updated_at: datetime


class SyncAssetItem(BaseModel):
    id: int
    asset_id: str
    name: str
    asset_type: str
    manufacturer: str
    model_number: Optional[str] = None
    serial_number: Optional[str] = None
    capacity_kva: Optional[float] = None
    voltage_rating_kv: Optional[float] = None
    status: str
    health_score: float
    substation_id: int
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    last_inspection_date: Optional[datetime] = None
    updated_at: datetime


class SyncAlertItem(BaseModel):
    alert_uid: str
    alert_id: int
    asset_id: str
    substation_id: Optional[int] = None
    rule_code: str
    severity: str
    status: str
    acknowledged: bool
    metric_name: str
    metric_value: float
    threshold: float
    unit: str = ""
    title: str
    message: str
    triggered_at: datetime
    updated_at: datetime


class SyncWorkLogItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    client_log_id: str
    work_order_id: int
    technician_id: int
    labor_hours: float
    repair_actions: str
    replaced_components: Optional[str] = None
    client_created_at: datetime
    updated_at: datetime


class SyncPullResponse(BaseModel):
    """Delta pull response returning changed server records since last_sync_timestamp."""

    sync_log_id: int
    device_id: str
    server_timestamp: datetime
    records_pulled: int
    has_more: bool = False
    next_cursor: Optional[int] = None
    work_orders: List[SyncWorkOrderItem] = Field(default_factory=list)
    assets: List[SyncAssetItem] = Field(default_factory=list)
    alerts: List[SyncAlertItem] = Field(default_factory=list)
    work_logs: List[SyncWorkLogItem] = Field(default_factory=list)


class SyncMutationItem(BaseModel):
    """Single queued offline mutation carrying an explicit UUID idempotency_key."""

    idempotency_key: str = Field(..., min_length=4, max_length=128)
    entity_type: SyncEntityType
    operation: SyncOperationType
    entity_id: Optional[str] = Field(
        default=None,
        description="Target entity ID / code (e.g. work order id, asset_id, alert_uid).",
    )
    base_updated_at: Optional[datetime] = Field(
        default=None,
        description="Server timestamp known by the client when editing offline.",
    )
    client_timestamp: datetime = Field(
        ...,
        description="UTC timestamp when the technician recorded the offline change.",
    )
    payload: Dict[str, Any] = Field(default_factory=dict)


class SyncPushRequest(BaseModel):
    """Batch offline push request committing mobile mutations with conflict resolution."""

    device_id: str = Field(..., min_length=2, max_length=128)
    last_sync_timestamp: Optional[datetime] = None
    conflict_strategy: ConflictStrategy = Field(default=ConflictStrategy.HYBRID)
    mutations: List[SyncMutationItem] = Field(..., max_length=500)


class ConflictRecord(BaseModel):
    """Detailed audit entry for a detected concurrent modification conflict."""

    idempotency_key: str
    entity_type: SyncEntityType
    entity_id: str
    strategy_applied: str
    winner: Literal["CLIENT", "SERVER"]
    reason: str
    client_timestamp: datetime
    server_timestamp: datetime
    conflicting_fields: List[str] = Field(default_factory=list)
    server_state: Dict[str, Any] = Field(default_factory=dict)


class MutationResultItem(BaseModel):
    idempotency_key: str
    entity_type: SyncEntityType
    operation: SyncOperationType
    entity_id: str
    status: Literal[
        "APPLIED",
        "DUPLICATE_IGNORED",
        "CONFLICT_CLIENT_WON",
        "CONFLICT_SERVER_WON",
        "REJECTED",
    ]
    duplicate: bool = False
    conflict: Optional[ConflictRecord] = None
    record: Optional[Dict[str, Any]] = None
    message: Optional[str] = None


class SyncPushResponse(BaseModel):
    sync_log_id: int
    device_id: str
    server_timestamp: datetime
    strategy_used: ConflictStrategy
    records_pushed: int
    duplicates_ignored: int
    conflicts: int
    conflict_records: List[ConflictRecord] = Field(default_factory=list)
    results: List[MutationResultItem] = Field(default_factory=list)


class SyncLogEntryResponse(BaseModel):
    id: int
    device_id: str
    user_id: int
    direction: str
    sync_timestamp: datetime
    records_pulled: int
    records_pushed: int
    conflicts: int
    conflict_details: List[Dict[str, Any]] = Field(default_factory=list)
    strategy_used: str
    payload_compressed: bool
    duration_ms: float
