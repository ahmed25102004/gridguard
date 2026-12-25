"""
GridGuard AI - Sprint 6 Redis Semantic Query Cache Test Suite
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)

Verifies:
  1. Semantic cache hit when cosine similarity > 0.96 and miss when <= 0.96.
  2. Verbatim preservation of original document citations and page references.
  3. Scope isolation across manual_id / manufacturer / asset_type / language.
  4. TTL expiration and invalidation.
  5. Redis Hash protocol persistence + transparent fallback to memory if Redis errors.
  6. Cache hit-rate observability metrics.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List

import pytest

from src.rag.cache_manager import RedisSemanticCacheManager


class _FakeRedisHashClient:
    """Minimal in-memory Redis Hash mock implementing the exact Redis commands used."""

    def __init__(self, fail_on_read: bool = False) -> None:
        self.hashes: Dict[str, Dict[str, str]] = {}
        self.ttls: Dict[str, int] = {}
        self.fail_on_read = fail_on_read

    def ping(self) -> bool:
        return True

    def hset(self, key: str, field: str, value: str) -> int:
        self.hashes.setdefault(key, {})[field] = value
        return 1

    def hgetall(self, key: str) -> Dict[str, str]:
        if self.fail_on_read:
            raise ConnectionError("Simulated Redis connection drop")
        return dict(self.hashes.get(key, {}))

    def hdel(self, key: str, *fields: str) -> int:
        removed = 0
        bucket = self.hashes.get(key, {})
        for f in fields:
            if f in bucket:
                del bucket[f]
                removed += 1
        return removed

    def hlen(self, key: str) -> int:
        return len(self.hashes.get(key, {}))

    def expire(self, key: str, ttl: int) -> bool:
        self.ttls[key] = ttl
        return True

    def scan_iter(self, match: str = "*"):
        prefix = match.rstrip("*")
        for k in list(self.hashes.keys()):
            if k.startswith(prefix):
                yield k

    def delete(self, *keys: str) -> int:
        count = 0
        for k in keys:
            if k in self.hashes:
                del self.hashes[k]
                count += 1
        return count


def _sample_verified_rag_response() -> Dict[str, Any]:
    return {
        "answer": (
            "Inspect transformer bushings for cracks, oil leakage, and contamination "
            "[Document: ABB_Transformer_Manual.pdf | Page: 30]."
        ),
        "grounded": True,
        "verification_status": "Verified Manual Answer",
        "status_reason": "Verified against relevant OEM equipment manual passages.",
        "citations": [
            {
                "document_name": "ABB_Transformer_Manual.pdf",
                "manual_id": "ABB_TX_001",
                "manufacturer": "ABB",
                "asset_type": "transformer",
                "page_num": 30,
                "similarity_score": 0.91,
                "relevance_score": 0.88,
                "verified": True,
                "excerpt": "Bushing inspection interval: 12 months. Check porcelain for cracks and oil seepage.",
                "images": [],
            }
        ],
    }


def _controlled_embedder(mapping: Dict[str, List[float]]):
    def _fn(text: str) -> List[float]:
        if text in mapping:
            return mapping[text]
        return [0.0, 0.0, 1.0]

    return _fn


def test_semantic_cache_hit_above_096_and_miss_at_or_below_096():
    """Cosine similarity > 0.96 returns cached hit; <= 0.96 returns cache miss."""
    # Construct unit vectors with exact cosine angles:
    # cos(theta_hit) = 0.985 (> 0.96)
    # cos(theta_boundary) = 0.960 (NOT > 0.96)
    # cos(theta_miss) = 0.800 (< 0.96)
    v_base = [1.0, 0.0, 0.0]
    v_hit = [0.985, math.sqrt(1.0 - 0.985**2), 0.0]
    v_boundary = [0.960, math.sqrt(1.0 - 0.960**2), 0.0]
    v_miss = [0.800, 0.600, 0.0]

    embed_fn = _controlled_embedder(
        {
            "How do I inspect transformer bushings?": v_base,
            "How should I inspect transformer bushings?": v_hit,
            "Transformer bushing maintenance checks": v_boundary,
            "What is the SF6 gas pressure limit?": v_miss,
        }
    )

    fake_redis = _FakeRedisHashClient()
    cache = RedisSemanticCacheManager(
        similarity_threshold=0.96,
        ttl_seconds=600,
        embed_fn=embed_fn,
        redis_client=fake_redis,
    )

    original = _sample_verified_rag_response()
    cache.store("How do I inspect transformer bushings?", original)

    # 1. Near-duplicate query (sim = 0.985 > 0.96) -> HIT
    hit = cache.lookup("How should I inspect transformer bushings?")
    assert hit is not None
    assert hit.backend == "redis"
    assert hit.similarity > 0.96
    assert hit.matched_query == "How do I inspect transformer bushings?"

    # 2. Boundary query (sim = 0.960, not > 0.96) -> MISS
    assert cache.lookup("Transformer bushing maintenance checks") is None

    # 3. Dissimilar query (sim = 0.800) -> MISS
    assert cache.lookup("What is the SF6 gas pressure limit?") is None

    stats = cache.get_stats()
    assert stats["total_lookups"] == 3
    assert stats["cache_hits"] == 1
    assert stats["cache_misses"] == 2
    assert stats["hit_rate"] == pytest.approx(1 / 3, abs=1e-3)


def test_cached_response_preserves_original_citations_and_pages_verbatim():
    """Cached responses must preserve original document citations and page numbers without modification."""
    v = [1.0, 0.0, 0.0]
    cache = RedisSemanticCacheManager(
        similarity_threshold=0.96,
        embed_fn=lambda _: v,
        enable_redis=False,
    )
    original = _sample_verified_rag_response()
    cache.store("Check transformer bushings", original)

    hit_1 = cache.lookup("Check transformer bushings")
    assert hit_1 is not None
    assert hit_1.response == original
    assert hit_1.response["citations"][0]["document_name"] == "ABB_Transformer_Manual.pdf"
    assert hit_1.response["citations"][0]["page_num"] == 30

    # Mutating the returned object must NOT mutate the cached entry
    hit_1.response["citations"][0]["page_num"] = 999
    hit_1.response["citations"][0]["document_name"] = "TAMPERED.pdf"

    hit_2 = cache.lookup("Check transformer bushings")
    assert hit_2 is not None
    assert hit_2.response["citations"][0]["page_num"] == 30
    assert hit_2.response["citations"][0]["document_name"] == "ABB_Transformer_Manual.pdf"


def test_cache_scope_isolation_prevents_cross_manual_leakage():
    """Queries scoped to different manuals or manufacturers must not collide."""
    v = [1.0, 0.0, 0.0]
    cache = RedisSemanticCacheManager(
        similarity_threshold=0.96,
        embed_fn=lambda _: v,
        enable_redis=False,
    )
    cache.store(
        "Oil breakdown voltage limit",
        _sample_verified_rag_response(),
        manufacturer="ABB",
        asset_type="transformer",
    )

    assert cache.lookup("Oil breakdown voltage limit", manufacturer="ABB", asset_type="transformer") is not None
    assert cache.lookup("Oil breakdown voltage limit", manufacturer="Siemens", asset_type="transformer") is None
    assert cache.lookup("Oil breakdown voltage limit", manufacturer="ABB", asset_type="switchgear") is None


def test_cache_ttl_expiration_and_invalidation():
    """Expired entries are evicted on lookup; invalidate_all clears all entries."""
    v = [1.0, 0.0, 0.0]
    cache = RedisSemanticCacheManager(
        similarity_threshold=0.96,
        ttl_seconds=1,
        embed_fn=lambda _: v,
        enable_redis=False,
    )
    cache.store("Short lived query", _sample_verified_rag_response(), ttl_seconds=1)
    assert cache.lookup("Short lived query") is not None

    time.sleep(1.05)
    assert cache.lookup("Short lived query") is None

    cache.store("Fresh query", _sample_verified_rag_response(), ttl_seconds=300)
    removed = cache.invalidate_all()
    assert removed >= 1
    assert cache.lookup("Fresh query") is None


def test_redis_runtime_error_falls_back_transparently_to_memory():
    """If Redis drops mid-flight, cache manager degrades cleanly to in-memory store without 500s."""
    broken_redis = _FakeRedisHashClient(fail_on_read=True)
    cache = RedisSemanticCacheManager(
        similarity_threshold=0.96,
        embed_fn=lambda _: [1.0, 0.0],
        redis_client=broken_redis,
    )
    # Lookup triggers Redis failure -> switches transparently to memory backend
    assert cache.lookup("Any query") is None
    assert cache.get_stats()["backend"] == "memory"

    # Subsequent store & lookup work seamlessly in memory
    cache.store("Any query", _sample_verified_rag_response())
    hit = cache.lookup("Any query")
    assert hit is not None
    assert hit.backend == "memory"


def test_cache_hit_rate_on_repeated_workload():
    """Verify high cache hit rate (>80%) across repeated semantically equivalent queries."""
    v1 = [1.0, 0.0, 0.0]
    v1_near = [0.99, math.sqrt(1.0 - 0.99**2), 0.0]
    v2 = [0.0, 1.0, 0.0]
    v2_near = [math.sqrt(1.0 - 0.98**2), 0.98, 0.0]

    embed_fn = _controlled_embedder(
        {
            "q1": v1,
            "q1_v": v1_near,
            "q2": v2,
            "q2_v": v2_near,
        }
    )
    cache = RedisSemanticCacheManager(
        similarity_threshold=0.96,
        embed_fn=embed_fn,
        enable_redis=False,
    )
    resp = _sample_verified_rag_response()
    cache.store("q1", resp)
    cache.store("q2", resp)

    for _ in range(5):
        assert cache.lookup("q1_v") is not None
        assert cache.lookup("q2_v") is not None

    stats = cache.get_stats()
    assert stats["hit_rate"] == 1.0
    assert stats["cache_hits"] == 10


def test_real_onnx_embedder_semantic_hit_and_table_citation_preservation():
    """
    End-to-end check using the real local ONNX MiniLM-L6-v2 embedder (384-dim):
      - Paraphrased maintenance query hits (> 0.96)
      - Distinct SF6 pressure query misses (<= 0.96)
      - Extended Table-RAG citation fields (printed_page, content_manufacturer, section_title)
        are preserved verbatim without modification.
    """
    from src.embeddings.embedder import OnnxMiniLMEmbedder

    embedder = OnnxMiniLMEmbedder()
    cache = RedisSemanticCacheManager(
        similarity_threshold=0.96,
        embed_fn=embedder.embed_query,
        enable_redis=False,
    )

    rich_response = {
        "answer": "Section 6 Maintenance Schedule (PDF page 30, printed page 29).",
        "is_grounded": True,
        "verification_status": "Verified Manual Answer",
        "citations": [
            {
                "document_name": "ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf",
                "manual_id": "ABB_DIST_TRAFO_01",
                "manufacturer": "Raychem RPG",
                "content_manufacturer": "Raychem RPG",
                "asset_type": "transformer",
                "page_num": 30,
                "printed_page": 29,
                "section_title": "6 RECOMMENDED MAINTENANCE SCHEDULE FOR TRANSFORMER",
                "has_table": True,
                "similarity_score": 0.89,
                "excerpt": "| 1 | Hourly / Daily | Ambient Temp. | For reference | - |",
            }
        ],
    }

    cache.store(
        "What is the recommended maintenance schedule for transformer Section 6?",
        rich_response,
    )

    # Very close wording should score > 0.96 with MiniLM-L6-v2
    hit = cache.lookup(
        "What is the recommended maintenance schedule for transformer Section 6"
    )
    assert hit is not None
    assert hit.similarity > 0.96
    cit = hit.response["citations"][0]
    assert cit["page_num"] == 30
    assert cit["printed_page"] == 29
    assert cit["content_manufacturer"] == "Raychem RPG"
    assert cit["has_table"] is True

    # Completely different substation topic must MISS
    miss = cache.lookup("What is the minimum SF6 gas lockout pressure in Siemens 8DA10 switchgear?")
    assert miss is None
