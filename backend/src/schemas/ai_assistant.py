from datetime import datetime
import html
import re
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_BLOCK_RE = re.compile(r"<script[^>]*>.*?</script>", re.IGNORECASE | re.DOTALL)
_WHITESPACE_RE = re.compile(r"\s+")


def sanitize_query_text(raw_query: str) -> str:
    """
    Sanitize technician/engineer natural-language queries before forwarding
    to the AI microservice:
      - Strips script blocks, HTML tags, and ASCII control/null characters.
      - Normalizes whitespace and unescapes benign HTML entities after tag stripping.
      - Rejects queries that become empty or shorter than 3 characters.
    """
    if not isinstance(raw_query, str):
        raise ValueError("Query must be a string.")

    cleaned = _CONTROL_CHARS_RE.sub(" ", raw_query)
    cleaned = _SCRIPT_BLOCK_RE.sub(" ", cleaned)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()

    if len(cleaned) < 3:
        raise ValueError("Query must contain at least 3 valid characters after sanitization.")
    if len(cleaned) > 1000:
        cleaned = cleaned[:1000].rstrip()

    return cleaned


class AssistantQueryRequest(BaseModel):
    """Request payload sent from Web Dashboard / Mobile client to the Backend AI Proxy."""

    query: str = Field(
        ...,
        min_length=3,
        max_length=1200,
        description="Technical maintenance or troubleshooting question",
    )
    previous_query: Optional[str] = Field(
        default=None,
        max_length=1200,
        description="Optional prior technical query for conversational follow-up / Arabic explanation",
    )
    language: Optional[str] = Field(
        default=None,
        max_length=16,
        description="Optional preferred response language ('en', 'ar', or 'auto')",
    )
    asset_id: Optional[int] = Field(
        default=None,
        ge=1,
        description="Optional internal asset primary key ID for context enrichment and audit logging",
    )
    manual_id: Optional[str] = Field(default=None, max_length=120)
    manufacturer: Optional[str] = Field(default=None, max_length=100)
    asset_type: Optional[str] = Field(default=None, max_length=80)
    top_k: int = Field(default=4, ge=1, le=10)

    @field_validator("query")
    @classmethod
    def _sanitize_query(cls, value: str) -> str:
        return sanitize_query_text(value)

    @field_validator("previous_query")
    @classmethod
    def _sanitize_previous_query(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = _CONTROL_CHARS_RE.sub(" ", value)
        cleaned = _SCRIPT_BLOCK_RE.sub(" ", cleaned)
        cleaned = _HTML_TAG_RE.sub(" ", cleaned)
        cleaned = html.unescape(cleaned)
        cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
        return cleaned[:1000] if len(cleaned) >= 3 else None

    @field_validator("language")
    @classmethod
    def _validate_language(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        norm = value.strip().lower()
        return norm if norm in {"en", "ar", "auto"} else None

    @field_validator("manual_id", "manufacturer", "asset_type")
    @classmethod
    def _clean_optional_filter(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = _CONTROL_CHARS_RE.sub("", value).strip()
        return cleaned or None


class CitationBadgeData(BaseModel):
    """Structured citation metadata rendered as clickable badges in the Chat UI."""

    model_config = ConfigDict(from_attributes=True)

    document_name: str = Field(..., description="Equipment manual PDF filename")
    manual_id: str = Field(default="", description="Unique equipment manual identifier")
    manufacturer: str = Field(default="Unknown", description="OEM manufacturer")
    asset_type: str = Field(default="Equipment", description="Substation equipment class")
    page_num: int = Field(..., ge=1, description="Exact 1-indexed cited page number")
    similarity_score: float = Field(default=0.0, ge=0.0, le=1.0)
    excerpt: str = Field(default="", description="Grounded excerpt text from the cited page")
    images: List[str] = Field(default_factory=list)


class AssistantQueryResponse(BaseModel):
    """Proxy response returned to the authenticated client with persisted audit log ID."""

    model_config = ConfigDict(from_attributes=True)

    log_id: int
    query: str
    answer: str
    citations: List[CitationBadgeData] = Field(default_factory=list)
    is_grounded: bool
    max_similarity: float = 0.0
    asset_id: Optional[int] = None
    latency_ms: float
    timestamp: datetime


class QALogResponse(BaseModel):
    """Audit log entry returned by GET /api/v1/ai/assistant/history."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    asset_id: Optional[int] = None
    query: str
    ai_response: str
    citations: List[CitationBadgeData] = Field(default_factory=list)
    is_grounded: bool
    max_similarity: float
    latency_ms: Optional[float] = None
    timestamp: datetime
