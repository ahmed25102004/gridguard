from __future__ import annotations

import asyncio
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import os
import threading
from typing import Any, Deque, Dict, List, Optional, Tuple
import uuid

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    WebSocketException,
    status,
)
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import _ensure_not_blacklisted, decode_token, get_current_user
from ..models.alert import Alert, AlertPayload, AlertStatus
from ..models.user import User
from ..services.alert_engine import ALERT_PUBSUB_CHANNEL, REDIS_URL, default_alert_engine
from .assets import _get_user_substation_scope

logger = logging.getLogger("gridguard.websockets")

router = APIRouter(tags=["Real-Time Alert WebSockets"])

GLOBAL_ALERT_ROLES = frozenset({"Admin", "SuperAdmin"})


@dataclass
class AlertWebSocketClient:
    websocket: WebSocket
    user_id: int
    user_email: str
    role_name: str
    substation_id: Optional[int]
    loop: asyncio.AbstractEventLoop


class AlertConnectionManager:
    """
    Thread-safe WebSocket notification manager delivering real-time critical
    AlertPayload broadcasts with strict JWT handshake verification and
    substation-level tenant isolation.
    """

    def __init__(self, pubsub_channel: str = ALERT_PUBSUB_CHANNEL) -> None:
        self.pubsub_channel = pubsub_channel
        self._lock = threading.Lock()
        self._clients: Dict[int, AlertWebSocketClient] = {}
        self._seen_event_ids: Deque[str] = deque(maxlen=4096)
        self._pubsub_stop: Optional[asyncio.Event] = None
        self._pubsub_task: Optional[asyncio.Task[Any]] = None

    def active_count(self) -> int:
        with self._lock:
            return len(self._clients)

    async def connect(
        self,
        websocket: WebSocket,
        *,
        user: User,
        subprotocol: Optional[str] = None,
    ) -> AlertWebSocketClient:
        await websocket.accept(subprotocol=subprotocol)
        role_name = getattr(getattr(user, "role", None), "name", None) or "Operator"
        client = AlertWebSocketClient(
            websocket=websocket,
            user_id=user.id,
            user_email=user.email,
            role_name=role_name,
            substation_id=None if role_name in GLOBAL_ALERT_ROLES else user.substation_id,
            loop=asyncio.get_running_loop(),
        )
        with self._lock:
            self._clients[id(websocket)] = client
        return client

    def disconnect(self, websocket: WebSocket) -> None:
        with self._lock:
            self._clients.pop(id(websocket), None)

    @staticmethod
    def _client_can_receive(client: AlertWebSocketClient, payload: AlertPayload) -> bool:
        if client.role_name in GLOBAL_ALERT_ROLES or client.substation_id is None:
            return True
        if payload.substation_id is None:
            return True
        return client.substation_id == payload.substation_id

    def _mark_event_seen(self, event_id: str) -> bool:
        """Return True if this event_id has not been dispatched locally yet."""
        with self._lock:
            if event_id in self._seen_event_ids:
                return False
            self._seen_event_ids.append(event_id)
            return True

    async def _send_to_clients(
        self, targets: List[AlertWebSocketClient], message_text: str
    ) -> int:
        if not targets:
            return 0

        async def _deliver(c: AlertWebSocketClient) -> bool:
            try:
                await c.websocket.send_text(message_text)
                return True
            except Exception:
                self.disconnect(c.websocket)
                return False

        results = await asyncio.gather(*(_deliver(c) for c in targets), return_exceptions=True)
        return sum(1 for r in results if r is True)

    async def broadcast_alert(
        self, payload: AlertPayload, *, mark_seen: bool = True
    ) -> int:
        """Broadcast an AlertPayload concurrently to all authorized WebSocket clients."""
        if mark_seen:
            self._mark_event_seen(payload.event_id)

        with self._lock:
            candidates = [
                c for c in self._clients.values() if self._client_can_receive(c, payload)
            ]

        if not candidates:
            return 0

        message_text = payload.to_ws_json()
        current_loop = asyncio.get_running_loop()

        same_loop: List[AlertWebSocketClient] = []
        other_loops: Dict[asyncio.AbstractEventLoop, List[AlertWebSocketClient]] = defaultdict(list)
        for client in candidates:
            if client.loop is current_loop:
                same_loop.append(client)
            else:
                other_loops[client.loop].append(client)

        sent = await self._send_to_clients(same_loop, message_text)
        for loop, group in other_loops.items():
            try:
                fut = asyncio.run_coroutine_threadsafe(
                    self._send_to_clients(group, message_text), loop
                )
                sent += fut.result(timeout=0.05)
            except Exception:
                for c in group:
                    self.disconnect(c.websocket)
        return sent

    def dispatch_alert_sync(self, payload: AlertPayload) -> None:
        """
        Thread-safe non-blocking WebSocket dispatch invoked synchronously by
        ThresholdAlertEngine / TelemetryIngestionWorker for < 100ms delivery.
        """
        self._mark_event_seen(payload.event_id)

        with self._lock:
            candidates = [
                c for c in self._clients.values() if self._client_can_receive(c, payload)
            ]

        if not candidates:
            return

        message_text = payload.to_ws_json()
        by_loop: Dict[asyncio.AbstractEventLoop, List[AlertWebSocketClient]] = defaultdict(list)
        for client in candidates:
            by_loop[client.loop].append(client)

        for loop, group in by_loop.items():
            try:
                if loop.is_closed():
                    for c in group:
                        self.disconnect(c.websocket)
                    continue
                asyncio.run_coroutine_threadsafe(
                    self._send_to_clients(group, message_text),
                    loop,
                )
            except Exception:
                for c in group:
                    self.disconnect(c.websocket)

    async def _redis_pubsub_loop(self, stop_event: asyncio.Event) -> None:
        """Optional background Redis Pub/Sub bridge for multi-process alert fan-out."""
        try:
            import redis.asyncio as aioredis
        except Exception:
            return

        while not stop_event.is_set():
            client = None
            pubsub = None
            try:
                client = aioredis.from_url(
                    REDIS_URL,
                    decode_responses=True,
                    socket_connect_timeout=0.5,
                    socket_timeout=1.0,
                )
                pubsub = client.pubsub()
                await pubsub.subscribe(self.pubsub_channel)

                while not stop_event.is_set():
                    msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
                    if msg and msg.get("type") == "message" and msg.get("data"):
                        try:
                            payload = AlertPayload.model_validate_json(msg["data"])
                            if self._mark_event_seen(payload.event_id):
                                await self.broadcast_alert(payload, mark_seen=False)
                        except Exception as exc:
                            logger.warning("Invalid Pub/Sub AlertPayload dropped: %s", exc)
            except asyncio.CancelledError:
                break
            except Exception:
                # Quietly back off if Redis is offline locally
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    pass
            finally:
                if pubsub is not None:
                    try:
                        await pubsub.aclose()
                    except Exception:
                        pass
                if client is not None:
                    try:
                        await client.aclose()
                    except Exception:
                        pass

    def start_redis_listener(self) -> None:
        if os.getenv("DISABLE_WS_REDIS_PUBSUB", "false").lower() in {"1", "true", "yes"}:
            return
        if self._pubsub_task is not None and not self._pubsub_task.done():
            return
        self._pubsub_stop = asyncio.Event()
        self._pubsub_task = asyncio.create_task(self._redis_pubsub_loop(self._pubsub_stop))

    async def stop_redis_listener(self) -> None:
        if self._pubsub_stop is not None:
            self._pubsub_stop.set()
        if self._pubsub_task is not None:
            self._pubsub_task.cancel()
            try:
                await self._pubsub_task
            except (asyncio.CancelledError, Exception):
                pass
            self._pubsub_task = None


ws_alert_manager = AlertConnectionManager()
default_alert_engine.register_ws_publisher(ws_alert_manager.dispatch_alert_sync)


def _extract_ws_token(websocket: WebSocket, query_token: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """
    Extract bearer JWT during WebSocket handshake from query param,
    Authorization header, or Sec-WebSocket-Protocol header.
    """
    if query_token and query_token.strip():
        return query_token.strip(), None

    auth_header = websocket.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        tok = auth_header[7:].strip()
        if tok:
            return tok, None

    proto_header = websocket.headers.get("sec-websocket-protocol", "")
    if proto_header:
        parts = [p.strip() for p in proto_header.split(",") if p.strip()]
        if len(parts) >= 2 and parts[0].lower() == "bearer":
            return parts[1], parts[0]
        if len(parts) == 1 and "." in parts[0]:
            return parts[0], None

    return None, None


def _authenticate_ws_handshake(
    websocket: WebSocket,
    query_token: Optional[str],
    db: Session,
) -> Tuple[User, Optional[str]]:
    """
    Strictly validate JWT credentials BEFORE accepting the WebSocket upgrade.
    Raises WebSocketException(WS_1008_POLICY_VIOLATION) on any failure.
    """
    raw_token, subprotocol = _extract_ws_token(websocket, query_token)
    if not raw_token:
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Authentication required during WebSocket handshake.",
        )

    try:
        payload = decode_token(raw_token)
    except HTTPException:
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Invalid or expired JWT token.",
        )

    email = payload.get("sub")
    token_type = payload.get("type")
    if not email or token_type != "access":
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Invalid access token claims.",
        )

    try:
        _ensure_not_blacklisted(raw_token)
    except HTTPException:
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="Token revoked or authentication service unavailable.",
        )

    user = db.query(User).filter(User.email == email).first()
    if user is None or not user.is_active:
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="User account not found or deactivated.",
        )

    return user, subprotocol


@router.websocket("/ws/alerts")
@router.websocket("/api/v1/ws/alerts")
async def alert_websocket_endpoint(
    websocket: WebSocket,
    token: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
) -> None:
    """
    Authenticated WebSocket stream broadcasting real-time critical AlertPayload
    events whenever incoming SCADA/MQTT telemetry breaches configured limits.
    """
    user, subprotocol = _authenticate_ws_handshake(websocket, token, db)
    client = await ws_alert_manager.connect(websocket, user=user, subprotocol=subprotocol)
    try:
        await websocket.send_json(
            {
                "type": "connection_ack",
                "user_email": client.user_email,
                "role": client.role_name,
                "substation_id": client.substation_id,
                "connected_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        while True:
            # Keep handshake alive; respond to client pings cleanly
            text_msg = await websocket.receive_text()
            if text_msg.strip().lower() == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        ws_alert_manager.disconnect(websocket)


@router.get("/ws/alerts/stats", summary="Real-Time Alert WebSocket Diagnostics")
def get_alert_ws_stats(
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    return {
        "active_connections": ws_alert_manager.active_count(),
        "pubsub_channel": ws_alert_manager.pubsub_channel,
        "rules_loaded": len(default_alert_engine.rules),
    }


@router.get(
    "/alerts/live",
    response_model=List[AlertPayload],
    summary="List Persisted Real-Time Threshold Alerts",
)
def list_live_alerts(
    substation_id: Optional[int] = Query(default=None, ge=1),
    severity: Optional[str] = Query(default=None, max_length=20),
    include_acknowledged: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[AlertPayload]:
    scoped_sub = _get_user_substation_scope(current_user)
    effective_sub = scoped_sub if scoped_sub is not None else substation_id

    query = db.query(Alert)
    if effective_sub is not None:
        query = query.filter(Alert.substation_id == effective_sub)
    if not include_acknowledged:
        query = query.filter(Alert.acknowledged.is_(False))
    if severity:
        query = query.filter(Alert.severity == severity.strip().upper())

    rows = query.order_by(Alert.triggered_at.desc(), Alert.id.desc()).limit(limit).all()
    return [row.to_payload() for row in rows]


@router.post(
    "/alerts/live/{alert_ref}/acknowledge",
    response_model=AlertPayload,
    summary="Acknowledge Real-Time Threshold Alert",
)
def acknowledge_live_alert(
    alert_ref: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AlertPayload:
    role_name = getattr(getattr(current_user, "role", None), "name", None)
    if role_name not in {"Admin", "SuperAdmin", "Engineer"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Engineers or Administrators may acknowledge real-time alerts.",
        )

    query = db.query(Alert)
    clean_ref = alert_ref.strip()
    if clean_ref.isdigit():
        row = query.filter(Alert.id == int(clean_ref)).first()
    else:
        row = query.filter(Alert.alert_uid == clean_ref).first()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Real-time alert not found.",
        )

    scoped_sub = _get_user_substation_scope(current_user)
    if scoped_sub is not None and row.substation_id is not None and row.substation_id != scoped_sub:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: Alert belongs to another substation.",
        )

    if not row.acknowledged:
        row.acknowledged = True
        row.status = AlertStatus.ACKNOWLEDGED.value
        row.acknowledged_by_id = current_user.id
        row.acknowledged_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(row)

    payload = row.to_payload()
    payload.event_type = "ALERT_ACKNOWLEDGED"
    payload.event_id = str(uuid.uuid4())
    ws_alert_manager.dispatch_alert_sync(payload)
    return payload
