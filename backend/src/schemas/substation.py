from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict


class FeederSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: str
    voltage_level_kv: float
    nominal_capacity_mva: Optional[float] = None
    status: str


class SubstationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: str
    location: str
    voltage_level_kv: float
    status: str
    created_by_id: Optional[int] = None
    asset_count: int = 0
    feeder_count: int = 0
    created_at: datetime
    updated_at: datetime


class SubstationDetailResponse(SubstationResponse):
    feeders: List[FeederSummary] = []
