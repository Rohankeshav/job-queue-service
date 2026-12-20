"""Per-tenant rate limiting with a fixed window in Redis.

Each tenant gets a counter for the current window. `INCR` is atomic, so two API processes
share one limit. The first request in a window sets the key's expiry, so old counters
disappear on their own.

A fixed window can allow a burst at the boundary: the last requests of one window and the
first requests of the next can arrive close together. The limit is still a hard cap inside
each window, and the implementation is small enough to explain. A sliding window would
smooth the boundary and cost more Redis commands.
"""

import time

from redis import Redis


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("rate limit exceeded")
        self.retry_after = retry_after


def check_rate_limit(
    redis: Redis,
    tenant_id,
    *,
    limit: int,
    window_seconds: int,
    now: float | None = None,
) -> None:
    """Count this request. Raise RateLimitExceeded if the tenant is over the limit."""
    if limit <= 0:
        return
    now = time.time() if now is None else now
    window = int(now // window_seconds)
    key = f"ratelimit:{tenant_id}:{window}"
    count = redis.incr(key)
    if count == 1:
        redis.expire(key, window_seconds)
    if count > limit:
        retry_after = window_seconds - int(now % window_seconds)
        raise RateLimitExceeded(max(retry_after, 1))
