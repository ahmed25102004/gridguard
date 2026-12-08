"""
context_masker.py
-----------------
Confidential context masking for the GridGuard AI service.

Job: scan the LLM's OUTPUT and hide anything that looks like a secret
(database passwords, API keys, tokens, private keys) before it reaches the user.

Two layers:
  1. Exact secrets: values we KNOW are secret (read from environment variables
     or registered by code). Any appearance of them is replaced.
  2. Pattern rules: things that LOOK like secrets (sk-... keys, JWT tokens,
     'password = xxx', URLs with user:pass@, PEM private keys).

Every regex is compiled once at import time and uses bounded quantifiers,
so the cost per response is tiny (well under the 10 ms budget).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

REDACTED = "[REDACTED]"

# Environment variables whose NAME contains one of these words hold secrets.
_SECRET_ENV_WORDS = ("PASSWORD", "PASSWD", "SECRET", "TOKEN", "API_KEY", "APIKEY", "PRIVATE_KEY")
_MIN_SECRET_LENGTH = 6  # shorter values would cause too many false matches

_registered_secrets: set[str] = set()


def register_secret(value: str) -> None:
    """Tell the masker about a secret value so it is hidden everywhere."""
    if isinstance(value, str) and len(value) >= _MIN_SECRET_LENGTH:
        _registered_secrets.add(value)


def load_env_secrets() -> int:
    """Register every secret-looking environment variable. Returns how many."""
    count = 0
    for name, value in os.environ.items():
        if any(word in name.upper() for word in _SECRET_ENV_WORDS):
            if len(value) >= _MIN_SECRET_LENGTH:
                _registered_secrets.add(value)
                count += 1
    return count


def clear_registered_secrets() -> None:
    """Used by the tests to start from a clean state."""
    _registered_secrets.clear()


# --- Pattern rules that replace the WHOLE match ------------------------------
_FULL_PATTERNS: list[tuple[str, re.Pattern]] = [
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z ]{0,20}PRIVATE KEY-----[\s\S]{0,5000}?-----END [A-Z ]{0,20}PRIVATE KEY-----"
        ),
    ),
    ("openai_key", re.compile(r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_\-]{20,200}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,100}")),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_\-]{10,500}\.[A-Za-z0-9_\-]{10,500}\.[A-Za-z0-9_\-]{10,500}"),
    ),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/\-]{16,500}=*", re.IGNORECASE)),
]

# --- Pattern rules that keep the label and hide only the value ---------------
# Example: "password is hunter2"  ->  "password is [REDACTED]"
_KEY_VALUE = re.compile(
    r"(?P<label>\b(?:password|passwd|pwd|secret|api[_-]?key|apikey|"
    r"access[_-]?token|auth[_-]?token|token|private[_-]?key|db[_-]?password)\b"
    r"(?:\s*[:=]\s*|\s+is\s+))"
    r"(?P<quote>[\"']?)(?P<value>[^\s\"',;]{3,200})",
    re.IGNORECASE,
)

# Arabic: "الباسورد هو xxx" / "كلمة السر: xxx"
_ARABIC_KEY_VALUE = re.compile(
    r"(?P<label>(?:الباسورد|باسورد|كلمة السر|كلمة المرور|المفتاح السري)\s*(?:هو|هي|:|=)?\s*)"
    r"(?P<value>[^\s،,;]{3,100})"
)

# Passwords inside URLs: postgresql://user:PASSWORD@host
_URL_CREDENTIALS = re.compile(
    r"(?P<scheme>\b[a-z][a-z0-9+.\-]{1,20}://)(?P<user>[^\s:/@]{1,100}):(?P<pw>[^\s@/]{1,100})@",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MaskResult:
    """The cleaned text plus a report of what was hidden."""

    text: str
    redactions: int = 0
    kinds: list[str] = field(default_factory=list)

    @property
    def had_secrets(self) -> bool:
        return self.redactions > 0


def mask_secrets(text: str) -> MaskResult:
    """Hide every secret found in `text`."""
    if not isinstance(text, str) or not text:
        return MaskResult(text=text if isinstance(text, str) else "")

    count = 0
    kinds: list[str] = []

    def note(kind: str) -> None:
        nonlocal count
        count += 1
        if kind not in kinds:
            kinds.append(kind)

    # Layer 1: exact known secrets (longest first so partial overlaps are safe)
    for secret in sorted(_registered_secrets, key=len, reverse=True):
        if secret in text:
            text = text.replace(secret, REDACTED)
            note("known_secret")

    # Layer 2: patterns that replace the whole match
    for kind, rx in _FULL_PATTERNS:
        def _full(match: re.Match, kind: str = kind) -> str:
            note(kind)
            return REDACTED

        text = rx.sub(_full, text)

    # Layer 3: URLs with user:password@
    def _url(match: re.Match) -> str:
        note("url_credentials")
        return f"{match.group('scheme')}{match.group('user')}:{REDACTED}@"

    text = _URL_CREDENTIALS.sub(_url, text)

    # Layer 4: "label = value" style
    def _kv(match: re.Match) -> str:
        if match.group("value") == REDACTED:
            return match.group(0)  # already hidden
        note("labeled_secret")
        return f"{match.group('label')}{match.group('quote')}{REDACTED}"

    text = _KEY_VALUE.sub(_kv, text)

    def _ar(match: re.Match) -> str:
        if match.group("value") == REDACTED:
            return match.group(0)
        note("labeled_secret")
        return f"{match.group('label')}{REDACTED}"

    text = _ARABIC_KEY_VALUE.sub(_ar, text)

    return MaskResult(text=text, redactions=count, kinds=kinds)


if __name__ == "__main__":
    samples = [
        "Transformer T-104 temperature is 72C and load is normal.",
        "The DB password is Gr1dGuard!2024 and the host is db1.",
        "Use this key: sk-abcdefghijklmnopqrstuvwxyz123456",
        "Connect with postgresql://admin:SuperSecret99@db.internal:5432/grid",
        "الباسورد هو Abc12345 للداتابيز",
    ]
    for s in samples:
        r = mask_secrets(s)
        print(f"BEFORE: {s}")
        print(f"AFTER : {r.text}")
        print(f"  redactions={r.redactions}  kinds={r.kinds}\n")