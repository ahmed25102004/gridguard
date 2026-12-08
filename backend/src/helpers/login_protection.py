import hashlib
import os
import time

import redis


REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

redis_client = redis.Redis.from_url(
    REDIS_URL,
    decode_responses=True,
    socket_connect_timeout=0.25,
    socket_timeout=0.5,
)

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_WINDOW_SECONDS = 15 * 60


def _key(kind: str, value: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return f"login-protection:{kind}:{digest}"


_login_redis_cooldown_until = {}


def is_login_blocked(email: str, client_ip: str) -> bool:
    """Check whether the account or IP has reached the attempt limit."""
    client_id = id(redis_client)
    now = time.monotonic()
    if now < _login_redis_cooldown_until.get(client_id, 0.0):
        return False
    try:
        email_key = _key("email", email.strip().lower())
        ip_key = _key("ip", client_ip)

        email_count, ip_count = redis_client.mget(email_key, ip_key)

        return (
            int(email_count or 0) >= MAX_FAILED_ATTEMPTS
            or int(ip_count or 0) >= MAX_FAILED_ATTEMPTS
        )
    except (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError):
        _login_redis_cooldown_until[client_id] = now + 15.0
        return False


def record_failed_login(email: str, client_ip: str) -> None:
    """Atomically increment failure counters and set their expiry."""
    script = """
    for i, key in ipairs(KEYS) do
        local count = redis.call('INCR', key)
        if count == 1 then
            redis.call('EXPIRE', key, ARGV[1])
        end
    end
    return 1
    """

    try:
        try:
            redis_client.eval(
                script,
                2,
                _key("email", email.strip().lower()),
                _key("ip", client_ip),
                LOCKOUT_WINDOW_SECONDS,
            )
        except redis.exceptions.ResponseError:
            # Fallback to pipeline when Lua scripting is unsupported (e.g. fakeredis without lupa)
            pipe = redis_client.pipeline()
            for key in (_key("email", email.strip().lower()), _key("ip", client_ip)):
                pipe.incr(key)
                pipe.expire(key, LOCKOUT_WINDOW_SECONDS)
            pipe.execute()
    except (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError):
        pass


def clear_account_login_failures(email: str) -> None:
    """Clear the account counter after successful authentication."""
    try:
        redis_client.delete(_key("email", email.strip().lower()))
    except (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError):
        pass
