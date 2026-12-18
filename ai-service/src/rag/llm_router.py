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
from typing import Any, Dict, Optional, Sequence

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

    def get_observability_dashboard(self) -> Dict[str, Any]:
        """Return combined cache and multi-provider telemetry for the observability dashboard."""
        llm_report = self.fallback_handler.get_observability_report()
        cache_stats = self.cache_manager.get_stats()
        return {
            "service": settings.SERVICE_NAME,
            "cache_enabled": self.cache_enabled,
            "semantic_cache": cache_stats,
            "llm_providers": llm_report["providers"],
            "total_fallback_events": llm_report["total_fallback_events"],
            "recent_fallbacks": llm_report["recent_fallbacks"],
            "recent_invocations": llm_report["recent_invocations"],
        }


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
