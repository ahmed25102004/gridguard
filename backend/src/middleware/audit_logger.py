"""Audit middleware: records every state-changing API call (POST/PUT/PATCH/DELETE).

For each request it stores who (user id/email from the JWT), where from (IP),
when, what (method, path, status) and a before/after diff of the database rows
that changed.

How the diff is captured: a SQLAlchemy "after_flush" listener appends the
changed columns (old and new values) to a list that belongs to the current
request. No extra database query is made.

Writes are asynchronous: the middleware only puts a small dict on a queue
(microseconds). One background thread writes the entries, one at a time, which
also keeps the hash chain in order.
"""
from __future__ import annotations

import atexit
import logging
import os
import queue
import threading
import time
from contextvars import ContextVar
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, Callable, Optional

from jose import JWTError, jwt
from sqlalchemy import event
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from ..helpers.auth import ALGORITHM, SECRET_KEY
from ..services.audit_service import append_entry

logger = logging.getLogger("gridguard.audit")

AUDITED_METHODS = {"POST": "CREATE", "PUT": "UPDATE", "PATCH": "UPDATE", "DELETE": "DELETE"}
SKIP_TABLES = frozenset({"audit_logs", "token_blacklist"})
IGNORED_COLUMNS = frozenset({"updated_at"})
SENSITIVE_PARTS = ("password", "secret", "token", "hash")
MAX_VALUE_LEN = 500

# Only enable when the app really sits behind a trusted reverse proxy:
# X-Forwarded-For can be forged by clients that reach the app directly.
TRUST_PROXY_HEADERS = os.getenv("AUDIT_TRUST_PROXY_HEADERS", "false").lower() == "true"

# List of captured row changes for the request being handled (None outside requests).
_changes_var: ContextVar[Optional[list]] = ContextVar("audit_changes", default=None)


# ---------------------------------------------------------------------------
# Capturing row changes (SQLAlchemy events)
# ---------------------------------------------------------------------------
def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, Enum):
        return _json_safe(value.value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (bytes, bytearray)):
        return "[binary]"
    text = str(value)
    return text if len(text) <= MAX_VALUE_LEN else text[:MAX_VALUE_LEN] + "..."


def _clean(key: str, value: Any) -> Any:
    """Never write credentials or tokens into the audit log."""
    if any(part in key.lower() for part in SENSITIVE_PARTS):
        return "[REDACTED]"
    return _json_safe(value)


def _snapshot(insp) -> dict:
    """All loaded column values of a row (no lazy loading)."""
    return {
        attr.key: _clean(attr.key, insp.dict[attr.key])
        for attr in insp.mapper.column_attrs
        if attr.key in insp.dict and attr.key not in IGNORED_COLUMNS
    }


def _diff(insp) -> tuple[dict, dict]:
    """Only the columns that changed: old values and new values."""
    before: dict = {}
    after: dict = {}
    for attr in insp.mapper.column_attrs:
        if attr.key in IGNORED_COLUMNS:
            continue
        history = insp.attrs[attr.key].history
        if not history.has_changes():
            continue
        old = history.deleted[0] if history.deleted else None
        new = history.added[0] if history.added else None
        before[attr.key] = _clean(attr.key, old)
        after[attr.key] = _clean(attr.key, new)
    return before, after


def _primary_key(obj: Any, insp) -> Any:
    try:
        values = insp.mapper.primary_key_from_instance(obj)
    except Exception:
        return None
    return values[0] if len(values) == 1 else list(values)


def _capture(changes: list, op: str, obj: Any) -> None:
    insp = sa_inspect(obj)
    table = insp.mapper.local_table.name
    if table in SKIP_TABLES:
        return
    if op == "INSERT":
        before, after = None, _snapshot(insp)
    elif op == "DELETE":
        before, after = _snapshot(insp), None
    else:
        before, after = _diff(insp)
        if not after:
            return
    changes.append(
        {"op": op, "table": table, "pk": _primary_key(obj, insp),
         "before": before, "after": after}
    )


def _record_flush(session: Session, flush_context) -> None:
    changes = _changes_var.get()
    if changes is None:  # not inside an audited request
        return
    try:
        for obj in list(session.new):
            _capture(changes, "INSERT", obj)
        for obj in list(session.dirty):
            if session.is_modified(obj, include_collections=False):
                _capture(changes, "UPDATE", obj)
        for obj in list(session.deleted):
            _capture(changes, "DELETE", obj)
    except Exception:
        logger.exception("audit: could not capture row changes")


def install_orm_listener() -> None:
    if not event.contains(Session, "after_flush", _record_flush):
        event.listen(Session, "after_flush", _record_flush)


install_orm_listener()


# ---------------------------------------------------------------------------
# Asynchronous writer (single background thread)
# ---------------------------------------------------------------------------
_STOP = object()


class AuditWriter:
    """Queue plus one worker thread. submit() never blocks the request."""

    def __init__(self, session_factory: Callable[[], Session], maxsize: int = 10_000):
        self._factory = session_factory
        self._queue: queue.Queue = queue.Queue(maxsize=maxsize)
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.dropped = 0
        self.failed = 0

    def _ensure_started(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="audit-writer", daemon=True
                )
                self._thread.start()

    def submit(self, entry: dict) -> None:
        self._ensure_started()
        try:
            self._queue.put_nowait(entry)
        except queue.Full:
            self.dropped += 1
            logger.critical("audit: queue full, entry dropped (total %d)", self.dropped)

    def _run(self) -> None:
        _changes_var.set(None)  # the writer must never audit itself
        while True:
            entry = self._queue.get()
            try:
                if entry is _STOP:
                    return
                with self._factory() as db:
                    append_entry(db, **entry)
            except Exception:
                self.failed += 1
                logger.exception("audit: could not write entry")
            finally:
                self._queue.task_done()

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until everything queued so far has been written."""
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.01)
        return self._queue.unfinished_tasks == 0

    def stop(self, timeout: float = 5.0) -> None:
        self.flush(timeout)
        if self._thread is not None and self._thread.is_alive():
            self._queue.put(_STOP)
            self._thread.join(timeout)


_default_writer: Optional[AuditWriter] = None
_default_lock = threading.Lock()


def get_default_writer() -> AuditWriter:
    global _default_writer
    with _default_lock:
        if _default_writer is None:
            from ..database import SessionLocal

            _default_writer = AuditWriter(SessionLocal)
            atexit.register(_default_writer.flush)
        return _default_writer


# ---------------------------------------------------------------------------
# Request helpers
# ---------------------------------------------------------------------------
def _identify(headers) -> tuple[Optional[int], Optional[str]]:
    """User id and email from the JWT. Signature is checked, expiry is not:
    an expired but genuine token still tells us who tried the action."""
    auth = ""
    for name, value in headers:
        if name == b"authorization":
            auth = value.decode("latin-1")
            break
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None, None
    try:
        claims = jwt.decode(
            token.strip(), SECRET_KEY, algorithms=[ALGORITHM],
            options={"verify_exp": False},
        )
    except JWTError:
        return None, None
    user_id = claims.get("user_id")
    return (user_id if isinstance(user_id, int) else None), claims.get("sub")


def _client_ip(scope) -> str:
    if TRUST_PROXY_HEADERS:
        for name, value in scope.get("headers", []):
            if name == b"x-forwarded-for":
                parts = [p.strip() for p in value.decode("latin-1").split(",") if p.strip()]
                if parts:
                    return parts[-1][:45]  # the entry added by our own proxy
    client = scope.get("client")
    return (client[0] if client else "unknown")[:45]


def _resource_from_path(path: str) -> tuple[Optional[str], Optional[str]]:
    parts = [p for p in path.split("/") if p]
    resource_type = parts[0] if parts else None
    resource_id = parts[1] if len(parts) > 1 and parts[1].isdigit() else None
    return resource_type, resource_id


def _merge(changes: list) -> tuple[dict, dict]:
    before: dict = {}
    after: dict = {}
    for change in changes:
        key = "%s#%s" % (change["table"], change["pk"])
        if change["before"]:
            target = before.setdefault(key, {})
            for field, value in change["before"].items():
                target.setdefault(field, value)  # keep the earliest old value
        if change["after"]:
            after.setdefault(key, {}).update(change["after"])  # keep the latest
    return before, after


# ---------------------------------------------------------------------------
# The middleware (pure ASGI)
# ---------------------------------------------------------------------------
class AuditMiddleware:
    def __init__(self, app, sink: Optional[Callable[[dict], None]] = None) -> None:
        self.app = app
        self._sink = sink  # tests pass their own; default is the background writer

    async def __call__(self, scope, receive, send):
        action = (
            AUDITED_METHODS.get(scope.get("method", ""))
            if scope["type"] == "http"
            else None
        )
        if action is None:
            await self.app(scope, receive, send)
            return

        changes: list = []
        token = _changes_var.set(changes)
        status_code = 500  # if the app crashes before answering

        async def send_wrapper(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            _changes_var.reset(token)
            self._emit(scope, action, status_code, changes)

    def _emit(self, scope, action: str, status_code: int, changes: list) -> None:
        try:
            user_id, user_email = _identify(scope.get("headers", []))
            before, after = _merge(changes)
            if changes:
                resource_type = changes[0]["table"]
                pk = changes[0]["pk"]
                resource_id = None if pk is None else str(pk)
            else:
                resource_type, resource_id = _resource_from_path(scope["path"])
            entry = {
                "created_at": datetime.now(timezone.utc),
                "user_id": user_id,
                "user_email": user_email,
                "ip_address": _client_ip(scope),
                "method": scope["method"],
                "path": scope["path"][:500],
                "action_type": action,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "status_code": status_code,
                "before_data": before or None,
                "after_data": after or None,
            }
            sink = self._sink or get_default_writer().submit
            sink(entry)
        except Exception:
            # Auditing must never break the request itself.
            logger.exception("audit: could not record request")