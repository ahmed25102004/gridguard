"""HMAC-SHA256 signatures for work order assignments (tamper-proof mobile sync).

What is signed: the assignment binding of a work order, meaning the fields that
decide who may act on it and where it lives:
    work_order_id, assigned_to_id, substation_id, asset_id
Status, notes and similar fields change legitimately while a technician is
offline, so they are not part of the signature.

The server gives the mobile app a signature with every work order it sends
(pull). The app echoes it back when it pushes a change, and the signature
validator middleware rejects a change whose signature is missing, invalid, or
does not match the assignment fields it carries. Nothing is stored: the
signature is recomputed, so verification needs no database access.

Signature format:  v1.<key_id>.<64 hex characters>

Keys come from the environment only. There is no default key, and when none is
configured signing and verification fail closed:
    ORDER_HMAC_KEYS="k2:<new secret>,k1:<old secret>"
The first key signs; every listed key verifies. To rotate: put the new key in
front, keep the old one until devices have synced, then remove the old one.
Each secret must be at least 32 characters.
"""
import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Tuple

ENV_NAME = "ORDER_HMAC_KEYS"
MIN_SECRET_LENGTH = 32
VERSION = "v1"
CONTEXT = "gridguard.work_order.assignment"
SIGNED_FIELDS = ("work_order_id", "assigned_to_id", "substation_id", "asset_id")
_KEY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


class SignatureConfigError(Exception):
    """Signing keys are missing or malformed."""


@dataclass(frozen=True)
class KeyRing:
    keys: Tuple[Tuple[str, bytes], ...] = ()

    @classmethod
    def from_pairs(cls, pairs) -> "KeyRing":
        seen = set()
        cleaned = []
        for key_id, secret in pairs:
            if not _KEY_ID_RE.match(key_id or ""):
                raise SignatureConfigError(
                    "key id must be 1-32 characters: letters, digits, _ or -"
                )
            if key_id in seen:
                raise SignatureConfigError("duplicate key id '%s'" % key_id)
            if len(secret or "") < MIN_SECRET_LENGTH:
                raise SignatureConfigError(
                    "secret of key '%s' must be at least %d characters"
                    % (key_id, MIN_SECRET_LENGTH)
                )
            seen.add(key_id)
            cleaned.append((key_id, secret.encode("utf-8")))
        return cls(tuple(cleaned))

    @classmethod
    def from_env(cls, environ: Optional[Mapping[str, str]] = None) -> "KeyRing":
        environ = os.environ if environ is None else environ
        raw = (environ.get(ENV_NAME) or "").strip()
        if not raw:
            return cls()
        pairs = []
        for item in raw.split(","):
            key_id, sep, secret = item.strip().partition(":")
            if not sep:
                raise SignatureConfigError("%s entries must look like id:secret" % ENV_NAME)
            pairs.append((key_id.strip(), secret.strip()))
        return cls.from_pairs(pairs)

    @property
    def active(self) -> Optional[Tuple[str, bytes]]:
        return self.keys[0] if self.keys else None

    def get(self, key_id: str) -> Optional[bytes]:
        for known_id, secret in self.keys:
            if known_id == key_id:
                return secret
        return None

    def __bool__(self) -> bool:
        return bool(self.keys)


def _positive_int(value: Any, name: str, required: bool) -> Optional[int]:
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("%s must be a positive integer" % name)
    return value


def _number(value: Optional[int]) -> str:
    return "null" if value is None else str(value)


def canonical_message(fields: Mapping[str, Any]) -> bytes:
    """Same bytes on the server and on the device for the same assignment.

    This is exactly json.dumps(..., sort_keys=True, separators=(",", ":")) of the
    keys ctx, ver, work_order_id, assigned_to_id, substation_id and asset_id.
    It is built by hand because that is several times faster.
    """
    work_order_id = _positive_int(fields.get("work_order_id"), "work_order_id", True)
    assigned_to_id = _positive_int(fields.get("assigned_to_id"), "assigned_to_id", False)
    substation_id = _positive_int(fields.get("substation_id"), "substation_id", False)
    asset_id = _positive_int(fields.get("asset_id"), "asset_id", False)
    return (
        '{"asset_id":%s,"assigned_to_id":%s,"ctx":"%s","substation_id":%s,"ver":1,"work_order_id":%d}'
        % (_number(asset_id), _number(assigned_to_id), CONTEXT, _number(substation_id), work_order_id)
    ).encode("ascii")


def sign_assignment(
    ring: KeyRing,
    *,
    work_order_id: int,
    assigned_to_id: Optional[int],
    substation_id: Optional[int],
    asset_id: Optional[int],
) -> str:
    if not ring:
        raise SignatureConfigError("no signing key configured (set %s)" % ENV_NAME)
    key_id, secret = ring.active
    message = canonical_message(
        {
            "work_order_id": work_order_id,
            "assigned_to_id": assigned_to_id,
            "substation_id": substation_id,
            "asset_id": asset_id,
        }
    )
    digest = hmac.digest(secret, message, "sha256").hex()
    return "%s.%s.%s" % (VERSION, key_id, digest)


def verify_assignment(ring: KeyRing, signature: Any, fields: Mapping[str, Any]) -> bool:
    """True only for a valid signature over exactly these fields. Never raises."""
    try:
        if not ring or not isinstance(signature, str) or len(signature) > 200:
            return False
        version, key_id, digest = signature.split(".")
        if version != VERSION or len(digest) != 64:
            return False
        secret = ring.get(key_id)
        if secret is None:
            return False
        expected = hmac.digest(secret, canonical_message(fields), "sha256").hex()
        return hmac.compare_digest(expected, digest)
    except (ValueError, TypeError):
        return False


def signed_fields_of(work_order: Any) -> Dict[str, Optional[int]]:
    """The signed fields of a WorkOrder row (or any object with the same attributes)."""
    return {
        "work_order_id": getattr(work_order, "id"),
        "assigned_to_id": getattr(work_order, "assigned_to_id", None),
        "substation_id": getattr(work_order, "substation_id", None),
        "asset_id": getattr(work_order, "asset_id", None),
    }


def assignment_block(ring: KeyRing, work_order: Any) -> Dict[str, Any]:
    """What the server sends with each work order and the app sends back on push."""
    fields = signed_fields_of(work_order)
    return {
        "assigned_to_id": fields["assigned_to_id"],
        "substation_id": fields["substation_id"],
        "asset_id": fields["asset_id"],
        "signature": sign_assignment(ring, **fields),
    }