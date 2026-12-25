"""
GridGuard AI - Sprint 6 Multi-Provider LLM Fallback & Circuit Breaker Test Suite
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)

Verifies:
  1. Primary Gemini happy path with latency & token observability logging.
  2. Automatic circuit breaker tripping in <500ms on HTTP 429 (rate limit) -> OpenAI GPT-4o.
  3. Full chain failover Gemini (503) -> OpenAI GPT-4o (429) -> Local Ollama (Llama 3) in <500ms.
  4. OPEN circuit fast-skip on subsequent calls & HALF_OPEN -> CLOSED recovery.
  5. Local Ollama fallback preserves valid `[Document: ... | Page: ...]` citation formatting.
  6. FastAPI observability endpoints (`GET /rag/observability`, `DELETE /rag/cache`).
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Sequence

import pytest
from fastapi.testclient import TestClient

from src.rag.cache_manager import RedisSemanticCacheManager
from src.rag.llm_router import LLMRouter, reset_llm_router
from src.rag.multi_provider_fallback import (
    BaseLLMProvider,
    CircuitState,
    MultiProviderFallbackHandler,
    ProviderError,
    ProviderResponse,
    enforce_ollama_citation_formatting,
)

_CITATION_TAG_RE = re.compile(r"\[Document:\s*([^|\]]+?)\s*\|\s*Page:\s*(\d+)\]")


class _StubProvider(BaseLLMProvider):
    """Deterministic stub LLM provider for failover, latency, and circuit-breaker tests."""

    def __init__(
        self,
        name: str,
        model: str,
        *,
        response_text: str = "Verified answer [Document: ABB_Manual.pdf | Page: 12].",
        fail_with_status: Optional[int] = None,
        fail_message: str = "simulated failure",
        prompt_tokens: int = 120,
        completion_tokens: int = 45,
        configured: bool = True,
    ) -> None:
        self.name = name
        self.model = model
        self.response_text = response_text
        self.fail_with_status = fail_with_status
        self.fail_message = fail_message
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self._configured = configured
        self.call_count = 0

    def is_configured(self) -> bool:
        return self._configured

    def generate(
        self,
        prompt: str,
        *,
        max_tokens: int = 380,
        timeout_seconds: float = 10.0,
        citations: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> ProviderResponse:
        self.call_count += 1
        if self.fail_with_status is not None:
            raise ProviderError(
                self.name,
                self.fail_message,
                status_code=self.fail_with_status,
                retryable=True,
            )
        return ProviderResponse(
            text=self.response_text,
            provider=self.name,
            model=self.model,
            latency_ms=12.5,
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            total_tokens=self.prompt_tokens + self.completion_tokens,
        )


def test_primary_gemini_succeeds_and_logs_observability():
    """Primary Gemini provider handles request without triggering fallback."""
    gemini = _StubProvider("gemini", "gemini-3.1-flash-lite")
    openai = _StubProvider("openai", "gpt-4o")
    ollama = _StubProvider("ollama", "llama3")

    handler = MultiProviderFallbackHandler(providers=[gemini, openai, ollama])
    resp = handler.generate("Explain transformer Buchholz relay alarm.")

    assert resp.provider == "gemini"
    assert resp.fallback_used is False
    assert resp.failover_chain == ["gemini"]
    assert gemini.call_count == 1
    assert openai.call_count == 0
    assert ollama.call_count == 0

    report = handler.get_observability_report()
    assert report["total_fallback_events"] == 0
    assert report["providers"]["gemini"]["successes"] == 1
    assert report["providers"]["gemini"]["total_tokens"] == 165
    assert report["providers"]["gemini"]["circuit_breaker"]["state"] == CircuitState.CLOSED.value


def test_http_429_trips_circuit_breaker_and_fails_over_to_openai_under_500ms():
    """HTTP 429 on Gemini must trip circuit breaker and fail over to OpenAI GPT-4o in <500ms."""
    gemini = _StubProvider("gemini", "gemini-3.1-flash-lite", fail_with_status=429, fail_message="Rate limit exceeded")
    openai = _StubProvider("openai", "gpt-4o", response_text="OpenAI grounded answer [Document: ABB_Manual.pdf | Page: 14].")
    ollama = _StubProvider("ollama", "llama3")

    handler = MultiProviderFallbackHandler(
        providers=[gemini, openai, ollama],
        failure_threshold=1,
        recovery_timeout_sec=30.0,
    )

    t0 = time.perf_counter()
    resp = handler.generate("What causes transformer overheating?")
    total_failover_ms = (time.perf_counter() - t0) * 1000.0

    assert resp.provider == "openai"
    assert resp.model == "gpt-4o"
    assert resp.fallback_used is True
    assert resp.failover_chain == ["gemini", "openai"]
    assert resp.switchover_ms < 500.0
    assert total_failover_ms < 500.0
    assert handler.breakers["gemini"].state == CircuitState.OPEN

    # Second call skips OPEN Gemini circuit immediately (call_count remains 1)
    resp2 = handler.generate("Follow-up overheating query")
    assert resp2.provider == "openai"
    assert gemini.call_count == 1
    assert openai.call_count == 2

    report = handler.get_observability_report()
    assert report["total_fallback_events"] == 2
    assert report["providers"]["gemini"]["circuit_skips"] == 1
    assert report["recent_fallbacks"][0]["from_provider"] == "gemini"
    assert report["recent_fallbacks"][0]["to_provider"] == "openai"
    assert report["recent_fallbacks"][0]["status_code"] == 429


def test_full_failover_chain_to_local_ollama_with_valid_citation_formatting():
    """
    When Gemini (503) and OpenAI (429) both fail, handler fails over transparently
    to local Ollama (Llama 3) in <500ms and enforces valid citation formatting.
    """
    gemini = _StubProvider("gemini", "gemini-3.1-flash-lite", fail_with_status=503, fail_message="Service Unavailable")
    openai = _StubProvider("openai", "gpt-4o", fail_with_status=429, fail_message="Quota Exceeded")
    # Simulate smaller Llama 3 weight emitting loose "(Page 30)" instead of canonical tag
    ollama = _StubProvider(
        "ollama",
        "llama3",
        response_text="Inspect oil level and silica gel breather every 6 months (Page 30).",
    )

    citations = [
        {
            "document_name": "ABB_Transformer_Manual.pdf",
            "page_num": 30,
            "manual_id": "ABB_TX_001",
        }
    ]

    handler = MultiProviderFallbackHandler(providers=[gemini, openai, ollama])
    t0 = time.perf_counter()
    resp = handler.generate(
        "List transformer maintenance intervals.",
        citations=citations,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert resp.provider == "ollama"
    assert resp.model == "llama3"
    assert resp.fallback_used is True
    assert resp.failover_chain == ["gemini", "openai", "ollama"]
    assert elapsed_ms < 500.0
    assert "[Document: ABB_Transformer_Manual.pdf | Page: 30]" in resp.text
    assert _CITATION_TAG_RE.search(resp.text) is not None


def test_ollama_citation_enforcer_handles_missing_and_loose_citations():
    """Ollama post-validator guarantees canonical citations even if smaller weights omit them."""
    citations = [
        {"document_name": "Siemens_GIS_8DN8.pdf", "page_num": 18},
        {"document_name": "Siemens_GIS_8DN8.pdf", "page_num": 19},
    ]

    # Case 1: Model omits citations completely
    plain = "SF6 nominal operating pressure is 6.0 bar abs at 20 C."
    formatted_1 = enforce_ollama_citation_formatting(plain, citations=citations)
    assert "[Document: Siemens_GIS_8DN8.pdf | Page: 18]" in formatted_1

    # Case 2: Model uses loose [p. 19] notation
    loose = "Check gas density monitor alarm threshold [p. 19]."
    formatted_2 = enforce_ollama_citation_formatting(loose, citations=citations)
    assert "[Document: Siemens_GIS_8DN8.pdf | Page: 19]" in formatted_2


def test_circuit_breaker_half_open_recovery():
    """After recovery_timeout_sec, OPEN circuit transitions to HALF_OPEN and closes on success."""
    gemini = _StubProvider("gemini", "gemini-3.1-flash-lite", fail_with_status=500)
    openai = _StubProvider("openai", "gpt-4o")

    handler = MultiProviderFallbackHandler(
        providers=[gemini, openai],
        failure_threshold=1,
        recovery_timeout_sec=0.12,
    )

    r1 = handler.generate("First query")
    assert r1.provider == "openai"
    assert handler.breakers["gemini"].state == CircuitState.OPEN

    # Recover Gemini and wait for recovery window
    gemini.fail_with_status = None
    time.sleep(0.15)
    assert handler.breakers["gemini"].state == CircuitState.HALF_OPEN

    r2 = handler.generate("Probe query after recovery")
    assert r2.provider == "gemini"
    assert handler.breakers["gemini"].state == CircuitState.CLOSED


def test_fastapi_observability_and_cache_clear_endpoints():
    """Verify GET /rag/observability and DELETE /rag/cache expose live router telemetry."""
    from src.main import app

    gemini = _StubProvider("gemini", "gemini-3.1-flash-lite", fail_with_status=429)
    openai = _StubProvider("openai", "gpt-4o")
    custom_cache = RedisSemanticCacheManager(
        similarity_threshold=0.96,
        embed_fn=lambda _: [1.0, 0.0],
        enable_redis=False,
    )
    custom_handler = MultiProviderFallbackHandler(providers=[gemini, openai])
    custom_router = LLMRouter(
        cache_manager=custom_cache,
        fallback_handler=custom_handler,
        cache_enabled=True,
    )

    # Trigger 1 failover + 1 cache store/hit
    custom_router.generate("Test failover")
    custom_router.store_cache("Test query", {"answer": "cached", "citations": []})
    assert custom_router.lookup_cache("Test query") is not None

    reset_llm_router(custom_router)
    try:
        client = TestClient(app)
        obs = client.get("/rag/observability")
        assert obs.status_code == 200
        payload = obs.json()
        assert payload["total_fallback_events"] == 1
        assert payload["semantic_cache"]["cache_hits"] == 1
        assert payload["semantic_cache"]["hit_rate"] == 1.0
        assert payload["llm_providers"]["openai"]["successes"] == 1
        assert payload["llm_providers"]["gemini"]["circuit_breaker"]["state"] == "OPEN"

        # Versioned alias works too
        obs_v1 = client.get("/api/v1/rag/observability")
        assert obs_v1.status_code == 200

        clr = client.delete("/rag/cache")
        assert clr.status_code == 200
        assert clr.json()["status"] == "cleared"
        assert clr.json()["entries_removed"] >= 1
    finally:
        reset_llm_router(None)


def test_langchain_runnable_composition_and_cache_short_circuit():
    """LLMRouter.as_runnable() composes natively in a LangChain LCEL chain (prompt | router)."""
    from langchain_core.runnables import RunnableLambda

    gemini = _StubProvider("gemini", "gemini-3.1-flash-lite", fail_with_status=429)
    openai = _StubProvider("openai", "gpt-4o", response_text="GPT-4o answer [Document: ABB.pdf | Page: 30].")
    cache = RedisSemanticCacheManager(
        similarity_threshold=0.96,
        embed_fn=lambda _: [1.0, 0.0],
        enable_redis=False,
    )
    router = LLMRouter(
        cache_manager=cache,
        fallback_handler=MultiProviderFallbackHandler(providers=[gemini, openai]),
        cache_enabled=True,
    )

    chain = RunnableLambda(lambda d: {"prompt": f"Grounded Q: {d['q']}", "query": d["q"]}) | router.as_runnable()

    # 1. Cache miss -> Gemini 429 -> transparent OpenAI fallback
    out1 = chain.invoke({"q": "Check Buchholz relay maintenance"})
    assert out1["cache_hit"] is False
    assert out1["provider"] == "openai"
    assert out1["fallback_used"] is True
    assert out1["total_tokens"] == 165

    # 2. Store verified response -> LCEL chain hits semantic cache with 0 tokens
    cache.store(
        "Check Buchholz relay maintenance",
        {"answer": out1["text"], "citations": [{"document_name": "ABB.pdf", "page_num": 30}]},
    )
    out2 = chain.invoke({"q": "Check Buchholz relay maintenance"})
    assert out2["cache_hit"] is True
    assert out2["provider"] == "semantic_cache"
    assert out2["total_tokens"] == 0
    assert out2["citations"][0]["page_num"] == 30


def test_redis_observability_persistence_and_concurrent_failover_burst():
    """
    Verify:
      1. Invocations and fallback transitions persist into Redis lists when Redis is attached.
      2. 25 concurrent requests under Gemini HTTP 429 storm fail over transparently to OpenAI
         with zero dropped requests and <500ms switchover latency.
    """
    from concurrent.futures import ThreadPoolExecutor

    class _FakeRedisList:
        def __init__(self) -> None:
            self.lists: Dict[str, List[str]] = {}

        def lpush(self, key: str, value: str) -> int:
            self.lists.setdefault(key, []).insert(0, value)
            return len(self.lists[key])

        def ltrim(self, key: str, start: int, end: int) -> bool:
            if key in self.lists:
                self.lists[key] = self.lists[key][start : end + 1]
            return True

    fake_redis = _FakeRedisList()
    gemini = _StubProvider("gemini", "gemini-3.1-flash-lite", fail_with_status=429)
    openai = _StubProvider("openai", "gpt-4o")
    handler = MultiProviderFallbackHandler(
        providers=[gemini, openai],
        failure_threshold=1,
        recovery_timeout_sec=30.0,
        redis_client=fake_redis,
    )

    def _run_one(i: int) -> ProviderResponse:
        return handler.generate(f"Concurrent transformer fault query #{i}")

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_run_one, range(25)))
    total_ms = (time.perf_counter() - t0) * 1000.0

    assert len(results) == 25
    assert all(r.provider == "openai" and r.fallback_used for r in results)
    assert all(r.switchover_ms < 500.0 for r in results)
    assert total_ms < 2000.0

    report = handler.get_observability_report()
    assert report["telemetry_backend"] == "redis"
    assert len(fake_redis.lists.get("gridguard:rag_obs:invocations", [])) >= 25
    assert len(fake_redis.lists.get("gridguard:rag_obs:fallbacks", [])) >= 1
