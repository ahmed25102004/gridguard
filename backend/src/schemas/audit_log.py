from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict


class AuditLogResponse(BaseModel):
    """Serialized immutable audit record exposed to Admins."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: Optional[int] = None
    user_email: Optional[str] = None
    user_name: Optional[str] = None
    action_type: str
    asset_id: Optional[int] = None
    substation_id: Optional[int] = None
    work_order_id: Optional[int] = None
    ip_address: Optional[str] = None
    timestamp: datetime
    before_values: Optional[Dict[str, Any]] = None
    after_values: Optional[Dict[str, Any]] = None
    details: Optional[str] = None


class AuditLogListResponse(BaseModel):
    total: int
    items: List[AuditLogResponse]
