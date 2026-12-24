import asyncio
from datetime import datetime, timezone
import hmac
import json
import os
from typing import Any, Dict, List, Optional, Tuple

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import decode_token, get_current_user
from ..models.device_credential import DeviceCredential
from ..models.telemetry import TelemetryAlert, TelemetryReading
from ..models.user import User
from .devices import hash_device_token
from ..schemas.telemetry import (
    TelemetryAlertAckRequest,
    TelemetryAlertResponse,
    TelemetryIngestResponse,
    TelemetryReadingIn,
    TelemetryReadingResponse,
    TelemetryStatusResponse,
)
from ..services.mqtt_ingest_worker import mqtt_worker
from ..services.telemetry_service import TelemetryService, broadcaster
from .assets import _get_technician_asset_scope, _get_user_substation_scope

router = APIRouter(
    prefix="/telemetry",
    tags=["SCADA Telemetry & Alerts"],
)


def _get_configured_device_key() -> str:
    return os.getenv("GRIDGUARD_DEVICE_KEY", "gridguard-esp32-dev-key-2026")


def _require_ingest_auth(
    authorization: Optional[str] = Header(default=None),
    x_device_key: Optional[str] = Header(default=None, alias="X-Device-Key"),
    db: Session = Depends(get_db),
) -> Tuple[Optional[User], Optional[DeviceCredential]]:
    """
    Allows hardware ingestion via:
      1) Authenticated operator JWT (`Authorization: Bearer <token>`), OR
      2) Active per-device revocable token (`X-Device-Key` matched via SHA-256), OR
      3) Legacy master device key (`GRIDGUARD_DEVICE_KEY`) unless disabled.
    Strictly rejects revoked or invalid keys with HTTP 401.
    """
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token:
            return get_current_user(token=token, db=db), None

    if x_device_key:
        raw_key = x_device_key.strip()
        # 1. Check per-device revocable credential table first
        key_hash = hash_device_token(raw_key)
        device = (
            db.query(DeviceCredential)
            .filter(DeviceCredential.key_hash == key_hash)
            .first()
        )
        if device is not None:
            if not device.is_active:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=f"Device credential '{device.device_id}' has been revoked.",
                )
            device.last_seen_at = datetime.now(timezone.utc)
            db.commit()
            return None, device

        # 2. Fallback to configured master device key if allowed
        allow_legacy = os.getenv("ALLOW_LEGACY_MASTER_DEVICE_KEY", "true").lower() in {
            "1",
            "true",
            "yes",
        }
        expected = _get_configured_device_key()
        if allow_legacy and expected and hmac.compare_digest(raw_key, expected):
            return None, None

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required: provide a Bearer JWT token or valid X-Device-Key.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _authenticate_sse_user(
    authorization: Optional[str],
    token_query: Optional[str],
    db: Session,
) -> User:
    raw_token: Optional[str] = None
    if authorization and authorization.lower().startswith("bearer "):
        raw_token = authorization[7:].strip()
    elif token_query:
        raw_token = token_query.strip()

    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token for telemetry stream.",
        )

    return get_current_user(token=raw_token, db=db)


def _parse_json_readings_payload(raw_data: Any) -> List[TelemetryReadingIn]:
    if isinstance(raw_data, dict):
        if "readings" in raw_data and isinstance(raw_data["readings"], list):
            items = raw_data["readings"]
        else:
            items = [raw_data]
    elif isinstance(raw_data, list):
        items = raw_data
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Telemetry JSON must be an object, a JSON array, or {\"readings\": [...]}.",
        )

    return [TelemetryReadingIn.model_validate(item) for item in items]


@router.post(
    "/ingest",
    response_model=TelemetryIngestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest ESP32 / JSON Telemetry Readings",
)
def ingest_telemetry_json(
    payload: Any = Body(...),
    db: Session = Depends(get_db),
    ingest_principal: Tuple[Optional[User], Optional[DeviceCredential]] = Depends(_require_ingest_auth),
) -> TelemetryIngestResponse:
    """
    Accepts a single JSON sensor reading, a JSON array of readings, or {"readings": [...]}.
    Compatible with ESP32 PZEM-004T/DS18B20 firmware and industrial Edge Gateway JSON formats.
    """
    current_user, device_cred = ingest_principal
    items = _parse_json_readings_payload(payload)
    if current_user is not None:
        scope = _get_user_substation_scope(current_user)
        default_source = "http_json"
    elif device_cred is not None:
        scope = device_cred.substation_id
        default_source = f"device:{device_cred.device_id}"[:40]
    else:
        scope = None
        default_source = "esp32_http"
    return TelemetryService.ingest_readings(
        db,
        items,
        default_source=default_source,
        scoped_substation_id=scope,
    )


@router.post(
    "/ingest/file",
    response_model=TelemetryIngestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and Ingest Hardware JSON / NDJSON Telemetry File",
)
async def ingest_telemetry_file(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TelemetryIngestResponse:
    """
    Accepts a .json or .ndjson file captured from ESP32 / serial monitor / bench test
    containing a single reading object, JSON array, {"readings": [...]}, or line-delimited JSON.
    """
    filename = (file.filename or "readings.json").lower()
    if not (filename.endswith(".json") or filename.endswith(".ndjson") or filename.endswith(".jsonl")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only .json, .ndjson, or .jsonl telemetry files are supported.",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded JSON file is empty.",
        )

    text = raw_bytes.decode("utf-8-sig").strip()
    try:
        parsed = json.loads(text)
        items = _parse_json_readings_payload(parsed)
    except json.JSONDecodeError:
        # Support newline-delimited JSON (NDJSON)
        items = []
        for line in text.splitlines():
            clean_line = line.strip()
            if not clean_line:
                continue
            try:
                obj = json.loads(clean_line)
            except json.JSONDecodeError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid JSON syntax in file: {exc}",
                ) from exc
            items.extend(_parse_json_readings_payload(obj))

    return TelemetryService.ingest_readings(
        db,
        items,
        default_source="json_file",
        scoped_substation_id=_get_user_substation_scope(current_user),
    )


@router.get(
    "/status",
    response_model=TelemetryStatusResponse,
    summary="Get Live Telemetry & Broker Ingestion Status",
)
def get_telemetry_status(
    substation_id: Optional[int] = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TelemetryStatusResponse:
    scope = _get_user_substation_scope(current_user)
    effective_sub = scope if scope is not None else substation_id

    r_q = db.query(func.count(TelemetryReading.id))
    a_q = db.query(func.count(TelemetryAlert.id)).filter(
        TelemetryAlert.acknowledged.is_(False)
    )
    c_q = db.query(func.count(TelemetryAlert.id)).filter(
        TelemetryAlert.acknowledged.is_(False),
        TelemetryAlert.severity == "CRITICAL",
    )
    last_q = db.query(func.max(TelemetryReading.recorded_at))

    if effective_sub is not None:
        r_q = r_q.filter(TelemetryReading.substation_id == effective_sub)
        a_q = a_q.filter(TelemetryAlert.substation_id == effective_sub)
        c_q = c_q.filter(TelemetryAlert.substation_id == effective_sub)
        last_q = last_q.filter(TelemetryReading.substation_id == effective_sub)

    return TelemetryStatusResponse(
        mqtt_enabled=mqtt_worker.enabled,
        mqtt_connected=mqtt_worker.connected,
        mqtt_broker=f"{mqtt_worker.host}:{mqtt_worker.port}",
        mqtt_topic=mqtt_worker.topic,
        total_readings=int(r_q.scalar() or 0),
        active_alerts=int(a_q.scalar() or 0),
        critical_alerts=int(c_q.scalar() or 0),
        last_reading_at=last_q.scalar(),
    )


@router.get(
    "/latest",
    response_model=List[TelemetryReadingResponse],
    summary="Get Latest Telemetry Reading Per Asset",
)
def get_latest_telemetry(
    substation_id: Optional[int] = Query(default=None, ge=1),
    asset_code: Optional[str] = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[TelemetryReadingResponse]:
    return TelemetryService.get_latest_per_asset(
        db,
        substation_id=substation_id,
        asset_code=asset_code,
        limit=limit,
        scoped_substation_id=_get_user_substation_scope(current_user),
        technician_user_id=_get_technician_asset_scope(current_user),
    )


@router.get(
    "/history",
    response_model=List[TelemetryReadingResponse],
    summary="Get Telemetry History Stream",
)
def get_telemetry_history(
    asset_code: Optional[str] = Query(default=None, max_length=100),
    substation_id: Optional[int] = Query(default=None, ge=1),
    limit: int = Query(default=60, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[TelemetryReadingResponse]:
    return TelemetryService.get_history(
        db,
        asset_code=asset_code,
        substation_id=substation_id,
        limit=limit,
        scoped_substation_id=_get_user_substation_scope(current_user),
        technician_user_id=_get_technician_asset_scope(current_user),
    )


@router.get(
    "/alerts",
    response_model=List[TelemetryAlertResponse],
    summary="List Active Telemetry Alerts",
)
def list_telemetry_alerts(
    substation_id: Optional[int] = Query(default=None, ge=1),
    severity: Optional[str] = Query(default=None, max_length=20),
    include_acknowledged: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[TelemetryAlertResponse]:
    return TelemetryService.list_alerts(
        db,
        substation_id=substation_id,
        severity=severity,
        include_acknowledged=include_acknowledged,
        limit=limit,
        scoped_substation_id=_get_user_substation_scope(current_user),
        technician_user_id=_get_technician_asset_scope(current_user),
    )


@router.post(
    "/alerts/{alert_id}/acknowledge",
    response_model=TelemetryAlertResponse,
    summary="Acknowledge Telemetry Alert",
)
def acknowledge_telemetry_alert(
    alert_id: int,
    payload: Optional[TelemetryAlertAckRequest] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TelemetryAlertResponse:
    role_name = getattr(current_user.role, "name", None)
    if role_name not in {"Admin", "SuperAdmin", "Engineer"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: Acknowledging SCADA alerts requires Engineer or Admin privileges.",
        )
    return TelemetryService.acknowledge_alert(
        db,
        alert_id=alert_id,
        user_id=current_user.id,
        work_order_id=payload.work_order_id if payload else None,
        scoped_substation_id=_get_user_substation_scope(current_user),
    )


@router.get(
    "/stream",
    summary="Real-Time SSE Telemetry Stream",
)
async def stream_telemetry(
    request: Request,
    token: Optional[str] = Query(default=None),
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    current_user = _authenticate_sse_user(authorization, token, db)
    scope = _get_user_substation_scope(current_user)
    queue, loop = broadcaster.subscribe(scope)

    async def event_generator():
        try:
            yield f"data: {json.dumps({'type': 'connected'})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
        finally:
            broadcaster.unsubscribe(queue, scope, loop)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
