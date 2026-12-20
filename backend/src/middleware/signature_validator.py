"""Signature validator: rejects modified work orders on the mobile sync push.

The mobile app pushes offline changes to POST /sync/push (also under /api/v1).
For every mutation that changes an EXISTING work order (entity_type "work_order",
operation "update" or "status_transition") the app must send back the signed
assignment it received on pull:

    {"entity_type": "work_order", "operation": "status_transition",
     "entity_id": "42",
     "payload": {"status": "In Progress",
                 "assignment": {"assigned_to_id": 7, "substation_id": 1,
                                "asset_id": 9, "signature": "v1.k1.<hex>"}}}

A mutation is refused when the assignment block or the signature is missing,
when the signature does not match work_order_id + the block, or when the payload
repeats assigned_to_id / substation_id / asset_id with a different value. One
bad mutation refuses the whole batch with 403 (503 if no key is configured), and
the refusal is written to the audit trail. "create" mutations have no earlier
signature and are not covered.

Verification is CPU only: no database access, no network.

The body is read here before the route sees it. When the request is gzip
compressed it is decompressed with the same 10 MB limit as routes/sync.py, and
the ORIGINAL bytes are handed on, so the route behaves exactly as before.

ORDER_SIGNATURE_MODE: "enforce" (default) refuses, "report" only records what
would be refused (use it while mobile clients are being updated), "off" disables.
"""
import json
import logging
import os
import zlib
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from ..helpers.order_signature import KeyRing, SignatureConfigError, verify_assignment

logger = logging.getLogger("gridguard.signature")

PROTECTED_SUFFIXES = ("/sync/push",)
GUARDED_OPERATIONS = frozenset({"update", "status_transition"})
ASSIGNMENT_KEYS = ("assigned_to_id", "substation_id", "asset_id")
MODES = ("enforce", "report", "off")
MAX_BODY_BYTES = 10 * 1024 * 1024  # same limit as routes/sync.py
MAX_REPORTED = 20


class BodyTooLarge(Exception):
    pass


def decode_body(raw: bytes, content_encoding: str) -> bytes:
    """Same gzip handling and size limit as GzipDecompressingRoute in routes/sync.py."""
    if "gzip" not in (content_encoding or "").lower():
        return raw
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = decompressor.decompress(raw, MAX_BODY_BYTES + 1)
    if decompressor.unconsumed_tail or len(out) > MAX_BODY_BYTES:
        raise BodyTooLarge()
    out += decompressor.flush()
    if len(out) > MAX_BODY_BYTES:
        raise BodyTooLarge()
    return out


def _check_mutation(ring: KeyRing, mut: Dict[str, Any]) -> Optional[str]:
    entity_id = mut.get("entity_id")
    if not (
        isinstance(entity_id, str)
        and entity_id.isascii()
        and entity_id.isdigit()
        and len(entity_id) <= 18
    ):
        return "entity_id is not a work order id"
    payload = mut.get("payload")
    if not isinstance(payload, dict):
        return "payload is missing"
    block = payload.get("assignment")
    if not isinstance(block, dict):
        return "signed assignment block is missing"
    signature = block.get("signature")
    if not isinstance(signature, str):
        return "signature is missing"
    fields: Dict[str, Any] = {"work_order_id": int(entity_id)}
    for key in ASSIGNMENT_KEYS:
        fields[key] = block.get(key)
        if key in payload and payload[key] != block.get(key):
            return "'%s' in the payload differs from the signed assignment" % key
    if not verify_assignment(ring, signature, fields):
        return "signature is invalid"
    return None


def find_violations(ring: KeyRing, body: bytes) -> List[Dict[str, str]]:
    """One entry per guarded mutation that has no valid signature."""
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return []  # not JSON: the route rejects it by itself
    if not isinstance(data, dict):
        return []
    mutations = data.get("mutations")
    if not isinstance(mutations, list):
        return []
    found: List[Dict[str, str]] = []
    for index, mut in enumerate(mutations):
        if not isinstance(mut, dict):
            continue
        if mut.get("entity_type") != "work_order":
            continue
        if mut.get("operation") not in GUARDED_OPERATIONS:
            continue
        reason = _check_mutation(ring, mut)
        if reason:
            found.append(
                {
                    "index": index,
                    "idempotency_key": str(mut.get("idempotency_key"))[:128],
                    "entity_id": str(mut.get("entity_id"))[:64],
                    "reason": reason,
                }
            )
    return found


def _identify_user(headers) -> Tuple[Optional[int], Optional[str]]:
    try:
        from .audit_logger import _identify  # same JWT reading as the audit middleware

        return _identify(headers)
    except Exception:
        return None, None


def _default_sink(entry: dict) -> None:
    from .audit_logger import get_default_writer

    get_default_writer().submit(entry)


class SignatureValidatorMiddleware:
    def __init__(
        self,
        app,
        keyring: Optional[KeyRing] = None,
        mode: Optional[str] = None,
        protected_suffixes: Iterable[str] = PROTECTED_SUFFIXES,
        on_event: Optional[Callable[[dict], None]] = None,
    ) -> None:
        self.app = app
        self._keyring = keyring
        self._mode = (mode or os.getenv("ORDER_SIGNATURE_MODE", "enforce")).strip().lower()
        if self._mode not in MODES:
            raise ValueError("ORDER_SIGNATURE_MODE must be one of %s" % (MODES,))
        self._suffixes = tuple(protected_suffixes)
        self._on_event = on_event

    def _ring(self) -> KeyRing:
        if self._keyring is None:
            try:
                self._keyring = KeyRing.from_env()
            except SignatureConfigError:
                logger.exception("signature: ORDER_HMAC_KEYS is malformed")
                self._keyring = KeyRing()
        return self._keyring

    def _is_protected(self, scope) -> bool:
        return (
            scope["type"] == "http"
            and scope.get("method") == "POST"
            and scope.get("path", "").rstrip("/").endswith(self._suffixes)
        )

    async def __call__(self, scope, receive, send):
        if self._mode == "off" or not self._is_protected(scope):
            await self.app(scope, receive, send)
            return

        chunks: List[bytes] = []
        total = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return  # client disconnected
            chunk = message.get("body", b"")
            total += len(chunk)
            if total > MAX_BODY_BYTES:
                await self._respond(send, 413, "Sync payload is too large.", [])
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        raw = b"".join(chunks)

        encoding = ""
        for name, value in scope.get("headers", []):
            if name == b"content-encoding":
                encoding = value.decode("latin-1")
                break
        try:
            body = decode_body(raw, encoding)
        except BodyTooLarge:
            await self._respond(send, 413, "Decompressed sync payload is too large.", [])
            return
        except (zlib.error, EOFError):
            body = b""  # malformed gzip: the route answers 400

        ring = self._ring()
        violations = find_violations(ring, body) if body else []
        if violations:
            enforcing = self._mode == "enforce"
            status = (503 if not ring else 403) if enforcing else 200
            self._emit(scope, enforcing, status, violations)
            if enforcing:
                if not ring:
                    detail = "Work order signature keys are not configured."
                else:
                    detail = "Work order signature missing or invalid."
                await self._respond(send, status, detail, violations)
                return

        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": raw, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    async def _respond(self, send, status: int, detail: str, violations: list) -> None:
        body = json.dumps({"detail": detail, "rejected": violations[:MAX_REPORTED]}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    def _emit(self, scope, enforcing: bool, status: int, violations: list) -> None:
        try:
            user_id, user_email = _identify_user(scope.get("headers", []))
            client = scope.get("client")
            entry = {
                "created_at": datetime.now(timezone.utc),
                "user_id": user_id,
                "user_email": user_email,
                "ip_address": (client[0] if client else "unknown")[:45],
                "method": "POST",
                "path": scope.get("path", "")[:500],
                "action_type": "SIGNATURE_REJECTED" if enforcing else "SIGNATURE_REPORT",
                "resource_type": "work_orders",
                "resource_id": violations[0]["entity_id"],
                "status_code": status,
                "before_data": None,
                "after_data": {"violations": violations[:MAX_REPORTED]},
                "details": "%d work order mutation(s) without a valid signature"
                % len(violations),
            }
            (self._on_event or _default_sink)(entry)
        except Exception:
            logger.exception("signature: could not record the event")  # never break the request