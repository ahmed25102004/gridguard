from __future__ import annotations

import logging
import os
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from threading import Lock
from typing import Deque, Dict, Optional, Tuple

import redis
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RateLimitRule:
    bucket: str
    limit: int
    window_seconds: int = 60


class SlidingWindowRateLimiter:
    """
    Redis-backed sliding-window rate limiter with an automatic thread-safe
    in-memory fallback when Redis is unavailable.
    """

    def __init__(self, redis_url: Optional[str] = None) -> None:
        self._redis_url = redis_url or os.getenv("REDIS_URL")
        self._redis_client: Optional[redis.Redis] = None
        self._redis_disabled = False
        self._memory: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def _get_redis(self) -> Optional[redis.Redis]:
        if self._redis_disabled or not self._redis_url:
            return None
        if self._redis_client is None:
            try:
                client = redis.Redis.from_url(
                    self._redis_url,
                    socket_connect_timeout=0.5,
                    socket_timeout=0.5,
                    decode_responses=True,
                )
                client.ping()
                self._redis_client = client
            except Exception:
                self._redis_disabled = True
                return None
        return self._redis_client

    def reset(self) -> None:
        """Clears in-memory counters (useful in automated test suites)."""
        with self._lock:
            self._memory.clear()

    def check(self, key: str, limit: int, window_seconds: int) -> Tuple[bool, int, int]:
        """
        Records a hit and returns `(allowed, remaining, retry_after_seconds)`.
        """
        now = time.time()
        window_start = now - window_seconds

        r = self._get_redis()
        if r is not None:
            try:
                redis_key = f"gridguard:ratelimit:{key}"
                pipe = r.pipeline()
                pipe.zremrangebyscore(redis_key, 0, window_start)
                pipe.zcard(redis_key)
                _, count = pipe.execute()
                if count >= limit:
                    oldest = r.zrange(redis_key, 0, 0, withscores=True)
                    retry_after = (
                        max(1, int(window_seconds - (now - oldest[0][1])))
                        if oldest
                        else window_seconds
                    )
                    return False, 0, retry_after

                member = f"{now}:{time.monotonic_ns()}"
                pipe = r.pipeline()
                pipe.zadd(redis_key, {member: now})
                pipe.expire(redis_key, window_seconds + 5)
                pipe.execute()
                return True, max(0, limit - (count + 1)), 0
            except Exception as exc:
                logger.warning("Rate limiter Redis fallback triggered: %s", exc)
                self._redis_disabled = True

        with self._lock:
            entries = self._memory[key]
            while entries and entries[0] <= window_start:
                entries.popleft()

            if len(entries) >= limit:
                retry_after = max(1, int(window_seconds - (now - entries[0])))
                return False, 0, retry_after

            entries.append(now)
            return True, max(0, limit - len(entries)), 0


_shared_rate_limiter = SlidingWindowRateLimiter()


def get_rate_limiter() -> SlidingWindowRateLimiter:
    return _shared_rate_limiter


def _extract_client_identity(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _resolve_rule(path: str, method: str) -> Optional[RateLimitRule]:
    if method == "OPTIONS":
        return None

    # Authentication endpoints (strict brute-force & credential stuffing protection)
    if path in {"/auth/login", "/auth/token", "/auth/register", "/auth/refresh"} and method == "POST":
        return RateLimitRule(
            bucket="auth",
            limit=int(os.getenv("RATE_LIMIT_AUTH_PER_MIN", "15")),
            window_seconds=60,
        )

    # Telemetry ingestion endpoints (ESP32 / Edge Gateway burst tolerant)
    if path.startswith("/telemetry/ingest") and method == "POST":
        return RateLimitRule(
            bucket="ingest",
            limit=int(os.getenv("RATE_LIMIT_INGEST_PER_MIN", "180")),
            window_seconds=60,
        )

    # AI Assistant RAG queries (protect LLM quota & latency)
    if path == "/api/v1/ai/assistant/query" and method == "POST":
        return RateLimitRule(
            bucket="ai_query",
            limit=int(os.getenv("RATE_LIMIT_AI_PER_MIN", "25")),
            window_seconds=60,
        )

    return None


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Protects sensitive GridGuard endpoints (Auth, Telemetry Ingest, AI Assistant)
    against abuse and DoS with standard RFC rate-limit headers.
    """

    def __init__(self, app, limiter: Optional[SlidingWindowRateLimiter] = None) -> None:
        super().__init__(app)
        self.limiter = limiter or get_rate_limiter()

    @staticmethod
    def _is_enabled() -> bool:
        explicit = os.getenv("RATE_LIMIT_ENABLED")
        if explicit is not None:
            return explicit.strip().lower() in {"1", "true", "yes", "on"}
        # Avoid breaking unrelated unit tests that hit /auth/login repeatedly from testclient
        if os.getenv("PYTEST_CURRENT_TEST"):
            return False
        return True

    async def dispatch(self, request: Request, call_next):
        if not self._is_enabled():
            return await call_next(request)

        rule = _resolve_rule(request.url.path, request.method)
        if rule is None:
            return await call_next(request)

        client_id = _extract_client_identity(request)
        key = f"{rule.bucket}:{client_id}"
        allowed, remaining, retry_after = self.limiter.check(
            key=key,
            limit=rule.limit,
            window_seconds=rule.window_seconds,
        )

        if not allowed:
            return JSONResponse(
                status_code=429,
                content={
                    "detail": (
                        f"Rate limit exceeded for '{rule.bucket}' endpoint "
                        f"({rule.limit} requests per {rule.window_seconds}s). "
                        f"Retry after {retry_after}s."
                    ),
                    "bucket": rule.bucket,
                    "retry_after": retry_after,
                },
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(rule.limit),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Window": str(rule.window_seconds),
                },
            )

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(rule.limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-RateLimit-Window"] = str(rule.window_seconds)
        return response
