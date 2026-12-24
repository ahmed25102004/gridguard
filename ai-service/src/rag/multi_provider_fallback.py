"""
GridGuard AI - Multi-Provider LLM Fallback Handler & Circuit Breaker
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)

Chains Google Gemini -> OpenAI GPT-4o -> Local Ollama (Llama 3) with:
  - 3-state Circuit Breaker (CLOSED / OPEN / HALF_OPEN) tripping in <500ms on
    HTTP 429 (rate limit), 5xx errors, or transport timeouts.
  - Transparent failover without dropping active client connections.
  - Strict citation format enforcement for smaller local Ollama weights.
  - Structured observability logging (latency, token usage, fallback events).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple

import httpx

from ..config import settings

logger = logging.getLogger(__name__)

_CANONICAL_CITATION_RE = re.compile(
    r"\[Document:\s*([^|\]]+?)\s*\|\s*Page:\s*(\d+)\]"
)
_LOOSE_PAGE_RE = re.compile(
    r"(?:\(|\[)\s*(?:p\.?|pg\.?|page)\s*(\d+)\s*(?:\)|\])",
    re.IGNORECASE,
)


class CircuitState(str, Enum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class ProviderError(RuntimeError):
    """Structured LLM provider failure carrying HTTP status code for circuit breaker decisions."""

    def __init__(
        self,
        provider: str,
        message: str,
        status_code: Optional[int] = None,
        retryable: bool = True,
    ) -> None:
        super().__init__(f"[{provider}] {message}")
        self.provider = provider
        self.message = message
        self.status_code = status_code
        self.retryable = retryable

    @property
    def is_circuit_tripping(self) -> bool:
        if self.status_code is not None:
            return self.status_code == 429 or (500 <= self.status_code <= 599)
        return self.retryable


@dataclass
class ProviderResponse:
    """Normalized response returned by any LLM provider adapter."""

    text: str
    provider: str
    model: str
    latency_ms: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    fallback_used: bool = False
    failover_chain: List[str] = field(default_factory=list)
    switchover_ms: float = 0.0


@dataclass
class ProviderTelemetryEvent:
    """Single provider invocation log for observability dashboard."""

    timestamp: str
    provider: str
    model: str
    success: bool
    latency_ms: float
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    status_code: Optional[int] = None
    error: Optional[str] = None


@dataclass
class FallbackEvent:
    """Recorded failover transition between providers."""

    timestamp: str
    from_provider: str
    to_provider: str
    reason: str
    status_code: Optional[int]
    switchover_ms: float


class ProviderCircuitBreaker:
    """
    Fast 3-state circuit breaker for an individual LLM provider.
    Trips immediately on HTTP 429 (rate limit) or 5xx errors so subsequent
    calls fail over in sub-millisecond time (<500ms SLA).
    """

    def __init__(
        self,
        provider_name: str,
        failure_threshold: int = 1,
        recovery_timeout_sec: float = 30.0,
    ) -> None:
        self.provider_name = provider_name
        self.failure_threshold = max(1, int(failure_threshold))
        self.recovery_timeout_sec = max(0.05, float(recovery_timeout_sec))

        self._lock = threading.Lock()
        self._state: CircuitState = CircuitState.CLOSED
        self._failure_count: int = 0
        self._opened_at: Optional[float] = None
        self._last_error: Optional[str] = None
        self._trip_count: int = 0

    @property
    def state(self) -> CircuitState:
        with self._lock:
            if (
                self._state == CircuitState.OPEN
                and self._opened_at is not None
                and (time.monotonic() - self._opened_at) >= self.recovery_timeout_sec
            ):
                self._state = CircuitState.HALF_OPEN
            return self._state

    def allow_request(self) -> bool:
        with self._lock:
            if self._state == CircuitState.CLOSED:
                return True
            if self._state == CircuitState.OPEN:
                if (
                    self._opened_at is not None
                    and (time.monotonic() - self._opened_at) >= self.recovery_timeout_sec
                ):
                    self._state = CircuitState.HALF_OPEN
                    return True
                return False
            # HALF_OPEN: allow probe call
            return True

    def record_success(self) -> None:
        with self._lock:
            self._state = CircuitState.CLOSED
            self._failure_count = 0
            self._opened_at = None
            self._last_error = None

    def record_failure(
        self,
        status_code: Optional[int] = None,
        reason: str = "",
    ) -> bool:
        """Record failure and return True if circuit transitioned to OPEN."""
        with self._lock:
            self._failure_count += 1
            self._last_error = reason
            immediate_trip = status_code == 429 or (
                status_code is not None and 500 <= status_code <= 599
            )
            if (
                immediate_trip
                or self._failure_count >= self.failure_threshold
                or self._state == CircuitState.HALF_OPEN
            ):
                was_open = self._state == CircuitState.OPEN
                self._state = CircuitState.OPEN
                self._opened_at = time.monotonic()
                if not was_open:
                    self._trip_count += 1
                return True
            return False

    def reset(self) -> None:
        with self._lock:
            self._state = CircuitState.CLOSED
            self._failure_count = 0
            self._opened_at = None
            self._last_error = None

    def snapshot(self) -> Dict[str, Any]:
        current = self.state
        with self._lock:
            return {
                "provider": self.provider_name,
                "state": current.value,
                "failure_count": self._failure_count,
                "trip_count": self._trip_count,
                "last_error": self._last_error,
                "recovery_timeout_sec": self.recovery_timeout_sec,
            }


def enforce_ollama_citation_formatting(
    answer: str,
    citations: Optional[Sequence[Dict[str, Any]]] = None,
) -> str:
    """
    Guarantee valid `[Document: <doc> | Page: <page>]` citation formatting on
    local Ollama (Llama 3) outputs, even when smaller model weights emit loose
    page markers like `(Page 12)` or omit the canonical bracket tag.
    """
    cleaned = (answer or "").strip()
    if not cleaned or not citations:
        return cleaned

    # Build lookup of valid (document_name, page_num) pairs
    page_to_doc: Dict[int, str] = {}
    valid_pairs: List[Tuple[str, int]] = []
    for c in citations:
        doc_name = str(
            c.get("document_name") if isinstance(c, dict) else getattr(c, "document_name", "")
        ).strip()
        page_num = int(
            c.get("page_num") if isinstance(c, dict) else getattr(c, "page_num", 1)
        )
        if doc_name:
            page_to_doc.setdefault(page_num, doc_name)
            pair = (doc_name, page_num)
            if pair not in valid_pairs:
                valid_pairs.append(pair)

    if not valid_pairs:
        return cleaned

    primary_doc, primary_page = valid_pairs[0]

    # 1. Normalize loose `(Page 12)` / `[p. 12]` markers into canonical format
    def _replace_loose(match: re.Match) -> str:
        pg = int(match.group(1))
        doc = page_to_doc.get(pg)
        if doc:
            return f"[Document: {doc} | Page: {pg}]"
        return f"[Document: {primary_doc} | Page: {primary_page}]"

    if not _CANONICAL_CITATION_RE.search(cleaned):
        cleaned = _LOOSE_PAGE_RE.sub(_replace_loose, cleaned)

    # 2. If still no canonical citation tag exists, append verified citations cleanly
    if not _CANONICAL_CITATION_RE.search(cleaned):
        tags = " ".join(
            f"[Document: {doc} | Page: {pg}]" for doc, pg in valid_pairs[:2]
        )
        cleaned = f"{cleaned}\n\nSources: {tags}"

    return cleaned


def _estimate_tokens(text: str) -> int:
    """Lightweight token estimate (~4 chars/token) when a provider omits usage metadata."""
    return max(1, len(text) // 4) if text else 0


def _extract_http_status(exc: Exception) -> Optional[int]:
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int) and 100 <= val <= 599:
            return val
    msg = str(exc)
    if "429" in msg or "RESOURCE_EXHAUSTED" in msg.upper() or "RATE LIMIT" in msg.upper():
        return 429
    for code in (500, 502, 503, 504):
        if str(code) in msg:
            return code
    return None


class BaseLLMProvider:
    """Abstract base adapter for an LLM backend in the fallback chain."""

    name: str = "base"
    model: str = "unknown"

    def is_configured(self) -> bool:
        return True

    def generate(
        self,
        prompt: str,
        *,
        max_tokens: int = 380,
        timeout_seconds: float = 10.0,
        citations: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> ProviderResponse:
        raise NotImplementedError


class GeminiProvider(BaseLLMProvider):
    """Primary provider: Google Gemini API via `google-genai` SDK."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
    ) -> None:
        self.name = "gemini"
        self.api_key = api_key if api_key is not None else settings.GEMINI_API_KEY
        self.model = model or settings.GEMINI_CHAT_MODEL

    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_key.strip())

    def generate(
        self,
        prompt: str,
        *,
        max_tokens: int = 380,
        timeout_seconds: float = 10.0,
        citations: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> ProviderResponse:
        if not self.is_configured():
            raise ProviderError(self.name, "GEMINI_API_KEY is not configured", status_code=None, retryable=False)

        t0 = time.perf_counter()
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=self.api_key)
            resp = client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    max_output_tokens=max_tokens,
                ),
            )
            text = (getattr(resp, "text", None) or "").strip()
            if not text:
                raise ProviderError(self.name, "Empty response from Gemini", status_code=502)

            usage = getattr(resp, "usage_metadata", None)
            p_tok = int(getattr(usage, "prompt_token_count", 0) or _estimate_tokens(prompt))
            c_tok = int(getattr(usage, "candidates_token_count", 0) or _estimate_tokens(text))
            tot_tok = int(getattr(usage, "total_token_count", 0) or (p_tok + c_tok))

            return ProviderResponse(
                text=text,
                provider=self.name,
                model=self.model,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=tot_tok,
            )
        except ProviderError:
            raise
        except Exception as exc:
            status_code = _extract_http_status(exc)
            raise ProviderError(
                self.name,
                str(exc),
                status_code=status_code,
                retryable=True,
            ) from exc


class OpenAIProvider(BaseLLMProvider):
    """Secondary fallback provider: OpenAI GPT-4o via lightweight HTTP adapter."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> None:
        self.name = "openai"
        self.api_key = api_key if api_key is not None else settings.OPENAI_API_KEY
        self.model = model or settings.OPENAI_CHAT_MODEL
        self.base_url = (base_url or settings.OPENAI_BASE_URL).rstrip("/")

    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_key.strip())

    def generate(
        self,
        prompt: str,
        *,
        max_tokens: int = 380,
        timeout_seconds: float = 10.0,
        citations: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> ProviderResponse:
        if not self.is_configured():
            raise ProviderError(self.name, "OPENAI_API_KEY is not configured", status_code=None, retryable=False)

        t0 = time.perf_counter()
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "temperature": 0.0,
            "max_tokens": max_tokens,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are GridGuard AI, a high-voltage substation engineering assistant. "
                        "Cite every factual claim using [Document: <doc> | Page: <page>]."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
        }
        try:
            with httpx.Client(trust_env=False, timeout=timeout_seconds) as client:
                resp = client.post(url, headers=headers, json=payload)

            if resp.status_code == 429 or resp.status_code >= 500:
                raise ProviderError(
                    self.name,
                    f"HTTP {resp.status_code}: {resp.text[:200]}",
                    status_code=resp.status_code,
                    retryable=True,
                )
            if resp.status_code >= 400:
                raise ProviderError(
                    self.name,
                    f"HTTP {resp.status_code}: {resp.text[:200]}",
                    status_code=resp.status_code,
                    retryable=False,
                )

            data = resp.json()
            text = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
                .strip()
            )
            if not text:
                raise ProviderError(self.name, "Empty completion from OpenAI", status_code=502)

            usage = data.get("usage", {})
            p_tok = int(usage.get("prompt_tokens") or _estimate_tokens(prompt))
            c_tok = int(usage.get("completion_tokens") or _estimate_tokens(text))
            tot_tok = int(usage.get("total_tokens") or (p_tok + c_tok))

            return ProviderResponse(
                text=text,
                provider=self.name,
                model=self.model,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=tot_tok,
            )
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            raise ProviderError(self.name, f"Timeout: {exc}", status_code=504, retryable=True) from exc
        except Exception as exc:
            raise ProviderError(self.name, str(exc), status_code=503, retryable=True) from exc


class OllamaProvider(BaseLLMProvider):
    """Tertiary local fallback provider: Ollama (Llama 3) with strict citation post-validation."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        enabled: Optional[bool] = None,
    ) -> None:
        self.name = "ollama"
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model = model or settings.OLLAMA_MODEL
        self.enabled = settings.OLLAMA_ENABLED if enabled is None else bool(enabled)

    def is_configured(self) -> bool:
        return bool(self.enabled and self.base_url)

    def generate(
        self,
        prompt: str,
        *,
        max_tokens: int = 380,
        timeout_seconds: float = 10.0,
        citations: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> ProviderResponse:
        if not self.is_configured():
            raise ProviderError(self.name, "Local Ollama provider is disabled", status_code=None, retryable=False)

        t0 = time.perf_counter()
        url = f"{self.base_url}/api/chat"
        citation_hint = (
            "IMPORTANT: Cite every claim verbatim using [Document: <filename> | Page: <number>]."
        )
        payload = {
            "model": self.model,
            "stream": False,
            "options": {"temperature": 0.0, "num_predict": max_tokens},
            "messages": [
                {"role": "system", "content": citation_hint},
                {"role": "user", "content": prompt},
            ],
        }
        try:
            with httpx.Client(trust_env=False, timeout=timeout_seconds) as client:
                resp = client.post(url, json=payload)

            if resp.status_code == 429 or resp.status_code >= 500:
                raise ProviderError(
                    self.name,
                    f"HTTP {resp.status_code}: {resp.text[:200]}",
                    status_code=resp.status_code,
                    retryable=True,
                )
            if resp.status_code >= 400:
                raise ProviderError(
                    self.name,
                    f"HTTP {resp.status_code}: {resp.text[:200]}",
                    status_code=resp.status_code,
                    retryable=False,
                )

            data = resp.json()
            raw_text = (data.get("message", {}).get("content") or "").strip()
            if not raw_text:
                raise ProviderError(self.name, "Empty completion from Ollama", status_code=502)

            # Enforce valid citation formatting even on smaller Llama 3 weights
            formatted_text = enforce_ollama_citation_formatting(raw_text, citations=citations)

            p_tok = int(data.get("prompt_eval_count") or _estimate_tokens(prompt))
            c_tok = int(data.get("eval_count") or _estimate_tokens(formatted_text))

            return ProviderResponse(
                text=formatted_text,
                provider=self.name,
                model=self.model,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=p_tok + c_tok,
            )
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            raise ProviderError(self.name, f"Timeout: {exc}", status_code=504, retryable=True) from exc
        except Exception as exc:
            raise ProviderError(self.name, str(exc), status_code=503, retryable=True) from exc


class MultiProviderFallbackHandler:
    """
    Executes LLM generation across an ordered provider chain
    (Gemini -> OpenAI GPT-4o -> Local Ollama Llama 3) with per-provider
    circuit breakers and observability telemetry.
    """

    def __init__(
        self,
        providers: Optional[Sequence[BaseLLMProvider]] = None,
        failure_threshold: int = 1,
        recovery_timeout_sec: float = 30.0,
        max_event_history: int = 500,
        redis_client: Optional[Any] = None,
        redis_key_prefix: str = "gridguard:rag_obs",
    ) -> None:
        self.providers: List[BaseLLMProvider] = (
            list(providers)
            if providers is not None
            else [GeminiProvider(), OpenAIProvider(), OllamaProvider()]
        )
        self.breakers: Dict[str, ProviderCircuitBreaker] = {
            p.name: ProviderCircuitBreaker(
                provider_name=p.name,
                failure_threshold=failure_threshold,
                recovery_timeout_sec=recovery_timeout_sec,
            )
            for p in self.providers
        }

        self._lock = threading.RLock()
        self._max_event_history = max(10, int(max_event_history))
        self._redis = redis_client
        self._redis_key_prefix = redis_key_prefix
        self._telemetry: Deque[ProviderTelemetryEvent] = deque(maxlen=self._max_event_history)
        self._fallbacks: Deque[FallbackEvent] = deque(maxlen=self._max_event_history)
        self._provider_stats: Dict[str, Dict[str, Any]] = {
            p.name: {
                "model": p.model,
                "requests": 0,
                "successes": 0,
                "failures": 0,
                "circuit_skips": 0,
                "total_latency_ms": 0.0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
            }
            for p in self.providers
        }

    def has_configured_provider(self) -> bool:
        return any(p.is_configured() for p in self.providers)

    def _persist_redis_event(self, list_suffix: str, payload: Dict[str, Any]) -> None:
        """Best-effort persistence of observability events into Redis (never blocks failover)."""
        if self._redis is None:
            return
        try:
            key = f"{self._redis_key_prefix}:{list_suffix}"
            self._redis.lpush(key, json.dumps(payload, ensure_ascii=False))
            self._redis.ltrim(key, 0, self._max_event_history - 1)
        except Exception as exc:
            logger.debug("Redis observability persistence skipped: %s", exc)

    def _record_attempt(self, event: ProviderTelemetryEvent) -> None:
        with self._lock:
            self._telemetry.append(event)
            st = self._provider_stats.setdefault(
                event.provider,
                {
                    "model": event.model,
                    "requests": 0,
                    "successes": 0,
                    "failures": 0,
                    "circuit_skips": 0,
                    "total_latency_ms": 0.0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                },
            )
            st["requests"] += 1
            st["total_latency_ms"] += event.latency_ms
            if event.success:
                st["successes"] += 1
                st["prompt_tokens"] += event.prompt_tokens
                st["completion_tokens"] += event.completion_tokens
                st["total_tokens"] += event.total_tokens
            else:
                st["failures"] += 1
        self._persist_redis_event("invocations", asdict(event))

    def _record_fallback(self, event: FallbackEvent) -> None:
        with self._lock:
            self._fallbacks.append(event)
        self._persist_redis_event("fallbacks", asdict(event))
        logger.warning(
            "LLM Fallback: %s -> %s (status=%s, switchover=%.2fms) | reason=%s",
            event.from_provider,
            event.to_provider,
            event.status_code,
            event.switchover_ms,
            event.reason,
        )

    def generate(
        self,
        prompt: str,
        *,
        max_tokens: int = 380,
        timeout_seconds: float = 10.0,
        citations: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> ProviderResponse:
        """
        Attempt providers in priority order. If primary raises 429/5xx or has an
        OPEN circuit, fail over transparently in <500ms to the next healthy provider.
        """
        attempted_chain: List[str] = []
        last_failed_provider: Optional[str] = None
        last_failure_reason: str = ""
        last_status_code: Optional[int] = None
        failure_timestamp: Optional[float] = None
        errors: List[str] = []

        for idx, provider in enumerate(self.providers):
            if not provider.is_configured():
                continue

            breaker = self.breakers[provider.name]
            now_iso = datetime.now(timezone.utc).isoformat()

            if not breaker.allow_request():
                with self._lock:
                    self._provider_stats[provider.name]["circuit_skips"] += 1
                last_failed_provider = provider.name
                last_failure_reason = "circuit_open"
                last_status_code = 503
                failure_timestamp = time.perf_counter()
                errors.append(f"{provider.name}: circuit OPEN (skipped)")
                continue

            # Record failover transition timing when moving from a failed provider
            switchover_ms = 0.0
            if last_failed_provider is not None and failure_timestamp is not None:
                switchover_ms = round((time.perf_counter() - failure_timestamp) * 1000.0, 4)
                self._record_fallback(
                    FallbackEvent(
                        timestamp=now_iso,
                        from_provider=last_failed_provider,
                        to_provider=provider.name,
                        reason=last_failure_reason,
                        status_code=last_status_code,
                        switchover_ms=switchover_ms,
                    )
                )

            attempted_chain.append(provider.name)
            t_call = time.perf_counter()
            try:
                response = provider.generate(
                    prompt,
                    max_tokens=max_tokens,
                    timeout_seconds=timeout_seconds,
                    citations=citations,
                )
                # Ensure Ollama citation formatting even for custom/mocked Ollama adapters
                if provider.name == "ollama" and citations:
                    response.text = enforce_ollama_citation_formatting(
                        response.text, citations=citations
                    )

                breaker.record_success()
                response.fallback_used = idx > 0 or last_failed_provider is not None
                response.failover_chain = list(attempted_chain)
                response.switchover_ms = switchover_ms

                self._record_attempt(
                    ProviderTelemetryEvent(
                        timestamp=now_iso,
                        provider=provider.name,
                        model=response.model,
                        success=True,
                        latency_ms=response.latency_ms,
                        prompt_tokens=response.prompt_tokens,
                        completion_tokens=response.completion_tokens,
                        total_tokens=response.total_tokens,
                    )
                )
                return response

            except ProviderError as exc:
                elapsed_ms = round((time.perf_counter() - t_call) * 1000.0, 3)
                if exc.is_circuit_tripping:
                    breaker.record_failure(status_code=exc.status_code, reason=exc.message)

                self._record_attempt(
                    ProviderTelemetryEvent(
                        timestamp=now_iso,
                        provider=provider.name,
                        model=provider.model,
                        success=False,
                        latency_ms=elapsed_ms,
                        prompt_tokens=0,
                        completion_tokens=0,
                        total_tokens=0,
                        status_code=exc.status_code,
                        error=exc.message,
                    )
                )
                last_failed_provider = provider.name
                last_failure_reason = exc.message
                last_status_code = exc.status_code
                failure_timestamp = time.perf_counter()
                errors.append(f"{provider.name} ({exc.status_code}): {exc.message}")

            except Exception as exc:
                elapsed_ms = round((time.perf_counter() - t_call) * 1000.0, 3)
                status_code = _extract_http_status(exc)
                breaker.record_failure(status_code=status_code, reason=str(exc))

                self._record_attempt(
                    ProviderTelemetryEvent(
                        timestamp=now_iso,
                        provider=provider.name,
                        model=provider.model,
                        success=False,
                        latency_ms=elapsed_ms,
                        prompt_tokens=0,
                        completion_tokens=0,
                        total_tokens=0,
                        status_code=status_code,
                        error=str(exc),
                    )
                )
                last_failed_provider = provider.name
                last_failure_reason = str(exc)
                last_status_code = status_code
                failure_timestamp = time.perf_counter()
                errors.append(f"{provider.name}: {exc}")

        raise RuntimeError(
            "All LLM providers in fallback chain failed or were unconfigured: "
            + " | ".join(errors or ["no configured providers"])
        )

    def get_observability_report(self) -> Dict[str, Any]:
        """Return aggregated provider latency, token consumption, circuit states, and fallback events."""
        with self._lock:
            providers_summary: Dict[str, Any] = {}
            for name, st in self._provider_stats.items():
                reqs = st["requests"]
                avg_lat = round(st["total_latency_ms"] / reqs, 3) if reqs > 0 else 0.0
                providers_summary[name] = {
                    "model": st["model"],
                    "requests": reqs,
                    "successes": st["successes"],
                    "failures": st["failures"],
                    "circuit_skips": st["circuit_skips"],
                    "avg_latency_ms": avg_lat,
                    "prompt_tokens": st["prompt_tokens"],
                    "completion_tokens": st["completion_tokens"],
                    "total_tokens": st["total_tokens"],
                    "circuit_breaker": self.breakers[name].snapshot(),
                }

            return {
                "telemetry_backend": "redis" if self._redis is not None else "memory",
                "providers": providers_summary,
                "total_fallback_events": len(self._fallbacks),
                "recent_fallbacks": [asdict(ev) for ev in list(self._fallbacks)[-20:]],
                "recent_invocations": [asdict(ev) for ev in list(self._telemetry)[-20:]],
            }
