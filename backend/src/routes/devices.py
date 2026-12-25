from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..models.device_credential import DeviceCredential
from ..models.user import User
from ..services.audit_service import extract_client_ip, record_audit_event
from .assets import _get_user_substation_scope
from .work_orders import require_roles

router = APIRouter(
    prefix="/api/v1/devices",
    tags=["Hardware & Edge Device Credentials"],
)


def hash_device_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


def generate_device_token() -> tuple[str, str, str]:
    raw = f"gg_dev_{secrets.token_urlsafe(32)}"
    return raw, raw[:14], hash_device_token(raw)


class DeviceCreateRequest(BaseModel):
    device_id: str = Field(..., min_length=3, max_length=80, pattern=r"^[A-Za-z0-9_\-\.]+$")
    name: str = Field(..., min_length=2, max_length=120)
    device_type: str = Field(default="esp32", pattern=r"^(esp32|edge_gateway|modbus_gw|opcua_gw)$")
    substation_id: Optional[int] = Field(default=None, ge=1)
    asset_code: Optional[str] = Field(default=None, max_length=100)


class DeviceCredentialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    name: str
    device_type: str
    substation_id: Optional[int] = None
    asset_code: Optional[str] = None
    key_prefix: str
    is_active: bool
    last_seen_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    created_at: datetime


class DeviceProvisionResponse(DeviceCredentialOut):
    api_key: str = Field(
        ...,
        description="Raw per-device X-Device-Key secret. Shown ONCE on creation/rotation; store securely on device.",
    )


@router.post(
    "",
    response_model=DeviceProvisionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register Hardware Device & Issue Revocable Per-Device API Key",
)
def provision_device(
    payload: DeviceCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["Admin", "Engineer"])),
):
    scoped_sub = _get_user_substation_scope(current_user)
    sub_id = payload.substation_id
    if scoped_sub is not None:
        if sub_id is not None and sub_id != scoped_sub:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot provision a device outside your assigned substation.",
            )
        sub_id = scoped_sub

    existing = (
        db.query(DeviceCredential)
        .filter(DeviceCredential.device_id == payload.device_id)
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Device '{payload.device_id}' is already registered.",
        )

    raw_key, prefix, key_hash = generate_device_token()
    device = DeviceCredential(
        device_id=payload.device_id,
        name=payload.name,
        device_type=payload.device_type,
        substation_id=sub_id,
        asset_code=payload.asset_code,
        key_prefix=prefix,
        key_hash=key_hash,
        is_active=True,
        created_by_id=current_user.id,
    )
    db.add(device)
    db.commit()
    db.refresh(device)

    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="DEVICE_KEY_CREATE",
        substation_id=sub_id,
        ip_address=extract_client_ip(request),
        after_values={"device_id": device.device_id, "device_type": device.device_type, "key_prefix": prefix},
        details=f"Provisioned hardware device '{device.device_id}' ({device.device_type})",
    )

    return DeviceProvisionResponse(
        **DeviceCredentialOut.model_validate(device).model_dump(),
        api_key=raw_key,
    )


@router.get(
    "",
    response_model=List[DeviceCredentialOut],
    summary="List Registered Hardware & Edge Gateway Devices",
)
def list_devices(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["Admin", "Engineer"])),
):
    q = db.query(DeviceCredential)
    scoped_sub = _get_user_substation_scope(current_user)
    if scoped_sub is not None:
        q = q.filter(DeviceCredential.substation_id == scoped_sub)
    return q.order_by(DeviceCredential.created_at.desc()).all()


@router.post(
    "/{device_id}/revoke",
    response_model=DeviceCredentialOut,
    summary="Immediately Revoke a Device API Key",
)
def revoke_device(
    device_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["Admin", "Engineer"])),
):
    device = db.query(DeviceCredential).filter(DeviceCredential.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Device '{device_id}' not found.")
    scoped_sub = _get_user_substation_scope(current_user)
    if scoped_sub is not None and device.substation_id != scoped_sub:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device belongs to another substation.")

    device.is_active = False
    device.revoked_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(device)

    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="DEVICE_KEY_REVOKE",
        substation_id=device.substation_id,
        ip_address=extract_client_ip(request),
        after_values={"device_id": device.device_id, "is_active": False},
        details=f"Revoked API key for hardware device '{device.device_id}'",
    )
    return device


@router.post(
    "/{device_id}/rotate",
    response_model=DeviceProvisionResponse,
    summary="Rotate Device API Key & Invalidate Previous Secret",
)
def rotate_device_key(
    device_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["Admin", "Engineer"])),
):
    device = db.query(DeviceCredential).filter(DeviceCredential.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Device '{device_id}' not found.")
    scoped_sub = _get_user_substation_scope(current_user)
    if scoped_sub is not None and device.substation_id != scoped_sub:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device belongs to another substation.")

    raw_key, prefix, key_hash = generate_device_token()
    device.key_prefix = prefix
    device.key_hash = key_hash
    device.is_active = True
    device.revoked_at = None
    db.commit()
    db.refresh(device)

    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="DEVICE_KEY_ROTATE",
        substation_id=device.substation_id,
        ip_address=extract_client_ip(request),
        after_values={"device_id": device.device_id, "key_prefix": prefix},
        details=f"Rotated API key for hardware device '{device.device_id}'",
    )
    return DeviceProvisionResponse(
        **DeviceCredentialOut.model_validate(device).model_dump(),
        api_key=raw_key,
    )
