"""
GridGuard AI - Unified RAG LLM Router & Observability Coordinator
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)

Coordinates:
  1. RedisSemanticCacheManager (cosine similarity > 0.96, verbatim citations)
  2. MultiProviderFallbackHandler (Gemini -> OpenAI GPT-4o -> Local Ollama Llama 3)
  3. Observability dashboard telemetry (latency, token usage, fallback events, cache hit rate)
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, Optional, Sequence, Union

from langchain_core.runnables import Runnable, RunnableConfig

from ..config import settings
from .cache_manager import RedisSemanticCacheManager, SemanticCacheHit
from .multi_provider_fallback import (
    BaseLLMProvider,
    MultiProviderFallbackHandler,
    ProviderResponse,
)

logger = logging.getLogger(__name__)


class LLMRouter:
    """
    Facade uniting semantic query caching and resilient multi-provider LLM
    synthesis with unified observability reporting.
    """

    def __init__(
        self,
        cache_manager: Optional[RedisSemanticCacheManager] = None,
        fallback_handler: Optional[MultiProviderFallbackHandler] = None,
        cache_enabled: Optional[bool] = None,
    ) -> None:
        self.cache_enabled = (
            settings.RAG_CACHE_ENABLED if cache_enabled is None else bool(cache_enabled)
        )
        self.cache_manager = cache_manager or RedisSemanticCacheManager(
            redis_url=settings.REDIS_URL,
            similarity_threshold=settings.RAG_CACHE_SIMILARITY_THRESHOLD,
            ttl_seconds=settings.RAG_CACHE_TTL_SECONDS,
            max_entries_per_scope=settings.RAG_CACHE_MAX_ENTRIES,
        )
        self.fallback_handler = fallback_handler or MultiProviderFallbackHandler(
            failure_threshold=settings.LLM_CIRCUIT_FAILURE_THRESHOLD,
            recovery_timeout_sec=settings.LLM_CIRCUIT_RECOVERY_TIMEOUT_SEC,
            redis_client=self.cache_manager._redis,
        )

    def has_configured_provider(self) -> bool:
        return self.fallback_handler.has_configured_provider()

    def lookup_cache(
        self,
        query: str,
        *,
        manual_id: Optional[str] = None,
        manufacturer: Optional[str] = None,
        asset_type: Optional[str] = None,
        language: Optional[str] = None,
    ) -> Optional[SemanticCacheHit]:
        if not self.cache_enabled:
            return None
        return self.cache_manager.lookup(
            query,
            manual_id=manual_id,
            manufacturer=manufacturer,
            asset_type=asset_type,
            language=language,
        )

    def store_cache(
        self,
        query: str,
        response: Dict[str, Any],
        *,
        manual_id: Optional[str] = None,
        manufacturer: Optional[str] = None,
        asset_type: Optional[str] = None,
        language: Optional[str] = None,
    ) -> Optional[str]:
        if not self.cache_enabled:
            return None
        return self.cache_manager.store(
            query,
            response,
            manual_id=manual_id,
            manufacturer=manufacturer,
            asset_type=asset_type,
            language=language,
        )

    def invalidate_cache(self) -> int:
        return self.cache_manager.invalidate_all()

    def generate(
        self,
        prompt: str,
        *,
        max_tokens: int = 380,
        timeout_seconds: Optional[float] = None,
        citations: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> ProviderResponse:
        """
        Generate grounded RAG answer via Multi-Provider Fallback Chain
        (Gemini -> OpenAI GPT-4o -> Local Ollama Llama 3).
        """
        effective_timeout = (
            float(timeout_seconds)
            if timeout_seconds is not None
            else float(settings.LLM_PROVIDER_TIMEOUT_SEC)
        )
        return self.fallback_handler.generate(
            prompt,
            max_tokens=max_tokens,
            timeout_seconds=effective_timeout,
            citations=citations,
        )

    def as_runnable(self) -> "LLMRouterRunnable":
        """Expose this router as a LangChain-compatible LCEL Runnable."""
        return LLMRouterRunnable(router=self)

    def get_observability_dashboard(self) -> Dict[str, Any]:
        """Return combined cache and multi-provider telemetry for the observability dashboard."""
        llm_report = self.fallback_handler.get_observability_report()
        cache_stats = self.cache_manager.get_stats()
        return {
            "service": settings.SERVICE_NAME,
            "cache_enabled": self.cache_enabled,
            "telemetry_backend": llm_report.get("telemetry_backend", "memory"),
            "semantic_cache": cache_stats,
            "llm_providers": llm_report["providers"],
            "total_fallback_events": llm_report["total_fallback_events"],
            "recent_fallbacks": llm_report["recent_fallbacks"],
            "recent_invocations": llm_report["recent_invocations"],
        }


class LLMRouterRunnable(Runnable[Union[str, Dict[str, Any]], Dict[str, Any]]):
    """
    LangChain LCEL Runnable wrapping LLMRouter (semantic cache + multi-provider
    Gemini -> OpenAI GPT-4o -> Local Ollama fallback).
    Supports `prompt | llm_router.as_runnable()`.
    """

    def __init__(self, router: LLMRouter) -> None:
        self.router = router

    def invoke(
        self,
        input: Union[str, Dict[str, Any]],
        config: Optional[RunnableConfig] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        if isinstance(input, str):
            prompt = input
            query = None
            citations = None
            max_tokens = int(kwargs.get("max_tokens", 380))
            timeout_seconds = kwargs.get("timeout_seconds")
            scope_kwargs: Dict[str, Any] = {}
        else:
            prompt = str(input.get("prompt") or input.get("text") or input.get("query") or "")
            query = input.get("query")
            citations = input.get("citations")
            max_tokens = int(input.get("max_tokens", kwargs.get("max_tokens", 380)))
            timeout_seconds = input.get("timeout_seconds", kwargs.get("timeout_seconds"))
            scope_kwargs = {
                "manual_id": input.get("manual_id"),
                "manufacturer": input.get("manufacturer"),
                "asset_type": input.get("asset_type"),
                "language": input.get("language"),
            }

        if query:
            hit = self.router.lookup_cache(str(query), **scope_kwargs)
            if hit is not None:
                return {
                    "text": str(hit.response.get("answer") or hit.response.get("text") or ""),
                    "provider": "semantic_cache",
                    "model": hit.backend,
                    "latency_ms": hit.lookup_latency_ms,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "fallback_used": False,
                    "failover_chain": ["semantic_cache"],
                    "cache_hit": True,
                    "cache_similarity": hit.similarity,
                    "citations": hit.response.get("citations", []),
                }

        resp = self.router.generate(
            prompt,
            max_tokens=max_tokens,
            timeout_seconds=timeout_seconds,
            citations=citations,
        )
        result = {
            "text": resp.text,
            "provider": resp.provider,
            "model": resp.model,
            "latency_ms": resp.latency_ms,
            "prompt_tokens": resp.prompt_tokens,
            "completion_tokens": resp.completion_tokens,
            "total_tokens": resp.total_tokens,
            "fallback_used": resp.fallback_used,
            "failover_chain": resp.failover_chain,
            "switchover_ms": resp.switchover_ms,
            "cache_hit": False,
            "citations": list(citations) if citations else [],
        }
        return result


_ROUTER_LOCK = threading.Lock()
_ROUTER_SINGLETON: Optional[LLMRouter] = None


def get_llm_router() -> LLMRouter:
    """Thread-safe singleton accessor for the global RAG LLMRouter."""
    global _ROUTER_SINGLETON
    if _ROUTER_SINGLETON is None:
        with _ROUTER_LOCK:
            if _ROUTER_SINGLETON is None:
                _ROUTER_SINGLETON = LLMRouter()
    return _ROUTER_SINGLETON


def reset_llm_router(custom_router: Optional[LLMRouter] = None) -> None:
    """Replace or clear the global LLMRouter singleton (used in tests)."""
    global _ROUTER_SINGLETON
    with _ROUTER_LOCK:
        _ROUTER_SINGLETON = custom_router
