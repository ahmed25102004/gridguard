"""
Unified Metadata Normalizer for GridGuard RAG Ingestion & Query Filtering.

Guarantees identical canonical values at WRITE time and FILTER time across
manufacturers and asset categories, preventing silent 0-candidate filter misses
caused by casing, punctuation, legal suffixes, or category synonyms.
"""
from __future__ import annotations

import re
from typing import Optional

_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:pvt\.?\s*ltd\.?|\(p\)\s*ltd\.?|private\s+limited|limited|ltd\.?|inc\.?|corp\.?|corporation|gmbh|ag|llc|co\.?)\b",
    re.IGNORECASE,
)

# Canonical OEM manufacturer aliases (lowercase key -> canonical display name)
_MANUFACTURER_ALIASES = {
    "raychem": "Raychem RPG",
    "raychem rpg": "Raychem RPG",
    "rpg raychem": "Raychem RPG",
    "siemens": "Siemens",
    "siemens energy": "Siemens",
    "siemens power": "Siemens",
    "abb": "ABB",
    "abb power": "ABB",
    "abb group": "ABB",
    "abb india": "ABB",
    "schneider": "Schneider Electric",
    "schneider electric": "Schneider Electric",
    "ge": "GE Grid Solutions",
    "ge grid": "GE Grid Solutions",
    "ge grid solutions": "GE Grid Solutions",
    "ge vernova": "GE Grid Solutions",
    "general electric": "GE Grid Solutions",
    "hitachi": "Hitachi Energy",
    "hitachi energy": "Hitachi Energy",
    "hitachi abb": "Hitachi Energy",
    "el sewedy": "El Sewedy Electric",
    "elsewedy": "El Sewedy Electric",
    "el sewedy electric": "El Sewedy Electric",
    "eaton": "Eaton",
    "toshiba": "Toshiba",
    "weg": "WEG",
    "hyundai": "Hyundai Electric",
    "hyundai electric": "Hyundai Electric",
    "alstom": "Alstom",
}

# Canonical lowercase asset categories (all synonyms collapse to one token)
_CATEGORY_KEYWORDS = (
    ("transformer", ("transformer", "trafo", "autotransformer", "power transformer", "distribution transformer")),
    (
        "switchgear",
        (
            "switchgear",
            "switchboard",
            "switch",
            "circuit breaker",
            "breaker",
            "gis",
            "rmu",
            "ring main",
            "disconnector",
            "isolator",
            "recloser",
        ),
    ),
    ("relay", ("relay", "protection relay", "protective relay", "ied", "multilin", "relion", "siprotec")),
    ("cable", ("cable", "xlpe", "feeder cable", "underground cable", "conductor")),
    ("meter", ("meter", "smart meter", "pq meter", "ion9000", "pm8000", "sicam")),
    ("pole", ("pole", "tower", "pylon", "overhead line")),
)


def normalize_manufacturer(value: Optional[str]) -> str:
    """
    Canonicalize manufacturer names across casing, whitespace, legal suffixes,
    and brand variants (e.g. 'Raychem RPG (P) Ltd.' -> 'Raychem RPG').
    """
    if not value:
        return ""
    cleaned = _LEGAL_SUFFIX_RE.sub("", str(value))
    cleaned = re.sub(r"[(),/]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""
    low = cleaned.lower()
    if low in _MANUFACTURER_ALIASES:
        return _MANUFACTURER_ALIASES[low]
    # Substring match for longer brand headers (e.g., "Siemens Medium Voltage Division")
    for alias, canonical in sorted(_MANUFACTURER_ALIASES.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{re.escape(alias)}\b", low):
            return canonical
    return cleaned


def normalize_asset_category(value: Optional[str]) -> str:
    """
    Canonicalize asset types/categories so UI dropdowns ('Switch / Circuit Breaker'),
    DB enums ('Switch', 'TRANSFORMER'), and PDF tags ('Power Transformer') all map
    to the exact same lowercase category key.
    """
    if not value:
        return ""
    low = re.sub(r"[\s_\-/]+", " ", str(value).strip().lower()).strip()
    if not low:
        return ""
    for canonical, keywords in _CATEGORY_KEYWORDS:
        if any(kw in low for kw in keywords):
            return canonical
    return low


def resolve_canonical_manufacturer(
    *,
    form_manufacturer: Optional[str],
    content_manufacturer: Optional[str],
) -> str:
    """
    Derive the authoritative manufacturer strictly from document content first,
    then the explicit upload form — NEVER from the uploaded file name.
    """
    norm_content = normalize_manufacturer(content_manufacturer)
    if norm_content:
        return norm_content
    norm_form = normalize_manufacturer(form_manufacturer)
    return norm_form or "Unknown"


def normalize_filter_field(field: str, value: Optional[str]) -> str:
    """Dispatch normalization for query/write metadata fields."""
    if not value:
        return ""
    if field in {"asset_type", "asset_category"}:
        return normalize_asset_category(value)
    if field in {"manufacturer", "content_manufacturer"}:
        return normalize_manufacturer(value)
    return str(value).strip()
