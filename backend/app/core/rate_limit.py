from __future__ import annotations

import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import HTTPException, status

from app.config import get_settings

_memory_buckets: dict[str, deque[float]] = defaultdict(deque)
_memory_lock = Lock()


def clear_rate_limit_cache() -> None:
    """Reset process-local rate limit buckets for tests."""
    with _memory_lock:
        _memory_buckets.clear()


def enforce_user_rate_limit(user_id: str, *, scope: str, limit_per_minute: int) -> None:
    """Enforce per-user sliding-window rate limit using Redis with in-memory fallback."""
    if limit_per_minute <= 0:
        return

    settings = get_settings()
    window_seconds = 60
    bucket_key = f"dtm:ratelimit:{scope}:{user_id}:{int(time.time() // window_seconds)}"

    try:
        from redis import Redis

        client = Redis.from_url(settings.redis_url, socket_connect_timeout=0.5)
        count = int(client.incr(bucket_key))
        if count == 1:
            client.expire(bucket_key, window_seconds + 5)
        client.close()
        if count > limit_per_minute:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded for chat requests. Please wait a minute and retry.",
                headers={"Retry-After": str(window_seconds)},
            )
        return
    except HTTPException:
        raise
    except Exception:
        # Fall back cleanly when Redis is unavailable (e.g. isolated unit tests)
        pass

    now = time.monotonic()
    mem_key = f"{scope}:{user_id}"
    with _memory_lock:
        q = _memory_buckets[mem_key]
        while q and now - q[0] > window_seconds:
            q.popleft()
        if len(q) >= limit_per_minute:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded for chat requests. Please wait a minute and retry.",
                headers={"Retry-After": str(window_seconds)},
            )
        q.append(now)
