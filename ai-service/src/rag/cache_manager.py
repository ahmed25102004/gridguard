"""
GridGuard AI - Redis Semantic Query Cache Manager
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)

Stores generated RAG responses keyed by query embedding similarity in a Redis
Hash (with transparent thread-safe in-memory fallback when Redis is unavailable).
Returns cached responses with verified citations verbatim whenever cosine
similarity to a previously cached query exceeds 0.96.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from ..config import settings

logger = logging.getLogger(__name__)

EmbedFn = Callable[[str], List[float]]

DEFAULT_CACHE_PREFIX = "gridguard:rag_semantic_cache"


@dataclass
class SemanticCacheHit:
    """Result of a successful semantic cache lookup."""

    response: Dict[str, Any]
    similarity: float
    matched_query: str
    cache_key: str
    lookup_latency_ms: float
    backend: str


def _normalize_vector(vec: List[float]) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12:
        return arr / norm
    return arr


def cosine_similarity(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    """Compute cosine similarity between two L2-normalized vectors."""
    if vec_a.shape != vec_b.shape or vec_a.size == 0:
        return 0.0
    sim = float(np.dot(vec_a, vec_b))
    return max(-1.0, min(1.0, sim))


def build_scope_fingerprint(
    manual_id: Optional[str] = None,
    manufacturer: Optional[str] = None,
    asset_type: Optional[str] = None,
    language: Optional[str] = None,
) -> str:
    """
    Create a deterministic scope hash so cached answers never leak across
    different equipment manuals, manufacturers, asset types, or languages.
    """
    canonical = json.dumps(
        {
            "manual_id": (manual_id or "").strip().lower(),
            "manufacturer": (manufacturer or "").strip().lower(),
            "asset_type": (asset_type or "").strip().lower(),
            "language": (language or "auto").strip().lower(),
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


class RedisSemanticCacheManager:
    """
    Semantic query cache backed by Redis Hash storage with automatic,
    transparent in-memory fallback when Redis is unreachable.

    Invariants:
      - Semantic hit triggers strictly when cosine_similarity > similarity_threshold (0.96).
      - Cached responses preserve original document citations and page references verbatim.
      - Scope-isolated by filter fingerprint (manual_id, manufacturer, asset_type, language).
    """

    def __init__(
        self,
        redis_url: Optional[str] = None,
        similarity_threshold: float = 0.96,
        ttl_seconds: int = 3600,
        max_entries_per_scope: int = 1000,
        embed_fn: Optional[EmbedFn] = None,
        redis_client: Optional[Any] = None,
        key_prefix: str = DEFAULT_CACHE_PREFIX,
        enable_redis: bool = True,
    ) -> None:
        self.redis_url = redis_url or settings.REDIS_URL
        self.similarity_threshold = float(similarity_threshold)
        self.ttl_seconds = max(1, int(ttl_seconds))
        self.max_entries_per_scope = max(1, int(max_entries_per_scope))
        self.key_prefix = key_prefix
        self._embed_fn = embed_fn

        self._lock = threading.RLock()
        self._redis: Optional[Any] = None
        self._backend: str = "memory"

        # In-memory mirror/fallback: scope_key -> {entry_id: serialized_record_dict}
        self._memory_store: Dict[str, Dict[str, Dict[str, Any]]] = {}

        # Observability counters
        self._total_lookups: int = 0
        self._cache_hits: int = 0
        self._cache_misses: int = 0
        self._cache_writes: int = 0
        self._total_lookup_ms: float = 0.0

        if redis_client is not None:
            self._redis = redis_client
            self._backend = "redis"
        elif enable_redis:
            self._connect_redis()

    def _connect_redis(self) -> None:
        try:
            import redis as redis_lib

            client = redis_lib.Redis.from_url(
                self.redis_url,
                decode_responses=True,
                socket_connect_timeout=0.25,
                socket_timeout=0.5,
            )
            client.ping()
            self._redis = client
            self._backend = "redis"
            logger.info("Connected RedisSemanticCacheManager to %s", self.redis_url)
        except Exception as exc:
            self._redis = None
            self._backend = "memory"
            logger.info("Redis unavailable (%s); using in-memory semantic cache fallback.", exc)

    def _get_embedder_fn(self) -> EmbedFn:
        if self._embed_fn is not None:
            return self._embed_fn
        from ..embeddings.embedder import get_embedder

        embedder = get_embedder()
        self._embed_fn = embedder.embed_query
        return self._embed_fn

    def _embed(self, query: str) -> np.ndarray:
        fn = self._get_embedder_fn()
        return _normalize_vector(fn(query))

    def _redis_hash_key(self, scope: str) -> str:
        return f"{self.key_prefix}:{scope}"

    @staticmethod
    def _entry_id(query: str) -> str:
        return hashlib.sha256(query.strip().lower().encode("utf-8")).hexdigest()[:24]

    def _load_scope_entries(self, scope: str) -> Dict[str, Dict[str, Any]]:
        now = time.time()
        if self._redis is not None:
            hkey = self._redis_hash_key(scope)
            try:
                raw_map = self._redis.hgetall(hkey)
                entries: Dict[str, Dict[str, Any]] = {}
                expired_ids: List[str] = []
                for eid, raw_json in raw_map.items():
                    if isinstance(eid, bytes):
                        eid = eid.decode("utf-8")
                    if isinstance(raw_json, bytes):
                        raw_json = raw_json.decode("utf-8")
                    rec = json.loads(raw_json)
                    if rec.get("expires_at", 0.0) <= now:
                        expired_ids.append(eid)
                        continue
                    entries[eid] = rec
                if expired_ids:
                    self._redis.hdel(hkey, *expired_ids)
                return entries
            except Exception as exc:
                logger.warning("Redis read failed (%s); falling back to memory store.", exc)
                self._redis = None
                self._backend = "memory"

        scope_map = self._memory_store.get(scope, {})
        expired = [eid for eid, rec in scope_map.items() if rec.get("expires_at", 0.0) <= now]
        for eid in expired:
            scope_map.pop(eid, None)
        return scope_map

    def lookup(
        self,
        query: str,
        *,
        manual_id: Optional[str] = None,
        manufacturer: Optional[str] = None,
        asset_type: Optional[str] = None,
        language: Optional[str] = None,
    ) -> Optional[SemanticCacheHit]:
        """
        Look up a semantically equivalent cached RAG response.
        Returns SemanticCacheHit iff cosine_similarity > self.similarity_threshold (0.96).
        Original citations and page references are deep-copied verbatim without modification.
        """
        clean_query = (query or "").strip()
        if not clean_query:
            return None

        t0 = time.perf_counter()
        scope = build_scope_fingerprint(
            manual_id=manual_id,
            manufacturer=manufacturer,
            asset_type=asset_type,
            language=language,
        )
        query_vec = self._embed(clean_query)

        with self._lock:
            self._total_lookups += 1
            entries = self._load_scope_entries(scope)

            best_sim = -1.0
            best_entry: Optional[Dict[str, Any]] = None
            best_eid: str = ""

            for eid, rec in entries.items():
                cached_vec = _normalize_vector(rec["embedding"])
                sim = cosine_similarity(query_vec, cached_vec)
                if sim > best_sim:
                    best_sim = sim
                    best_entry = rec
                    best_eid = eid

            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 4)
            self._total_lookup_ms += elapsed_ms

            if best_entry is not None and best_sim > self.similarity_threshold:
                self._cache_hits += 1
                # Deep-copy verbatim so citations/page_num are never modified
                verbatim_response = copy.deepcopy(best_entry["response"])
                return SemanticCacheHit(
                    response=verbatim_response,
                    similarity=round(best_sim, 6),
                    matched_query=str(best_entry["query"]),
                    cache_key=f"{self._redis_hash_key(scope)}:{best_eid}",
                    lookup_latency_ms=elapsed_ms,
                    backend=self._backend,
                )

            self._cache_misses += 1
            return None

    def store(
        self,
        query: str,
        response: Dict[str, Any],
        *,
        manual_id: Optional[str] = None,
        manufacturer: Optional[str] = None,
        asset_type: Optional[str] = None,
        language: Optional[str] = None,
        ttl_seconds: Optional[int] = None,
    ) -> str:
        """
        Store a verified RAG response along with its normalized query embedding
        and verbatim citations.
        """
        clean_query = (query or "").strip()
        if not clean_query:
            return ""

        scope = build_scope_fingerprint(
            manual_id=manual_id,
            manufacturer=manufacturer,
            asset_type=asset_type,
            language=language,
        )
        eid = self._entry_id(clean_query)
        query_vec = self._embed(clean_query)
        ttl = max(1, int(ttl_seconds if ttl_seconds is not None else self.ttl_seconds))
        now = time.time()

        record = {
            "query": clean_query,
            "embedding": query_vec.astype(float).tolist(),
            "response": copy.deepcopy(response),
            "created_at": now,
            "expires_at": now + ttl,
        }

        with self._lock:
            self._cache_writes += 1
            if self._redis is not None:
                hkey = self._redis_hash_key(scope)
                try:
                    self._redis.hset(hkey, eid, json.dumps(record, ensure_ascii=False))
                    self._redis.expire(hkey, ttl)
                    return f"{hkey}:{eid}"
                except Exception as exc:
                    logger.warning("Redis write failed (%s); falling back to memory store.", exc)
                    self._redis = None
                    self._backend = "memory"

            scope_map = self._memory_store.setdefault(scope, {})
            if len(scope_map) >= self.max_entries_per_scope and eid not in scope_map:
                # Evict oldest entry in this scope
                oldest_id = min(
                    scope_map.keys(),
                    key=lambda k: scope_map[k].get("created_at", 0.0),
                )
                scope_map.pop(oldest_id, None)
            scope_map[eid] = record
            return f"{self._redis_hash_key(scope)}:{eid}"

    def invalidate_all(self) -> int:
        """Clear all semantic cache entries (e.g., after ingesting or deleting a manual)."""
        removed = 0
        with self._lock:
            if self._redis is not None:
                try:
                    pattern = f"{self.key_prefix}:*"
                    keys = list(self._redis.scan_iter(match=pattern))
                    if keys:
                        removed += int(self._redis.delete(*keys))
                except Exception as exc:
                    logger.warning("Redis invalidate_all failed: %s", exc)
            for scope_map in self._memory_store.values():
                removed += len(scope_map)
            self._memory_store.clear()
        return removed

    def get_stats(self) -> Dict[str, Any]:
        """Return cache hit rate, entry count, backend type, and lookup latency metrics."""
        with self._lock:
            entries_stored = 0
            if self._redis is not None:
                try:
                    for key in self._redis.scan_iter(match=f"{self.key_prefix}:*"):
                        entries_stored += int(self._redis.hlen(key))
                except Exception:
                    entries_stored = sum(len(m) for m in self._memory_store.values())
            else:
                entries_stored = sum(len(m) for m in self._memory_store.values())

            hit_rate = (
                round(self._cache_hits / self._total_lookups, 4)
                if self._total_lookups > 0
                else 0.0
            )
            avg_lookup_ms = (
                round(self._total_lookup_ms / self._total_lookups, 4)
                if self._total_lookups > 0
                else 0.0
            )
            return {
                "backend": self._backend,
                "similarity_threshold": self.similarity_threshold,
                "ttl_seconds": self.ttl_seconds,
                "total_lookups": self._total_lookups,
                "cache_hits": self._cache_hits,
                "cache_misses": self._cache_misses,
                "cache_writes": self._cache_writes,
                "hit_rate": hit_rate,
                "entries_stored": entries_stored,
                "avg_lookup_ms": avg_lookup_ms,
            }
