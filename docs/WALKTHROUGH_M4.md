# M4 walkthrough: rate limits, structured logs, health

This document explains every file added or changed in M4, the alternatives, and the questions
that usually follow.

**What M4 delivers:** a per-tenant request limit in Redis, one JSON log object per request,
and `/health` and `/ready`.

## File by file

### `src/jobqueue/ratelimit.py`
Each tenant has a counter for the current fixed window. `INCR` is atomic. The first request
in a window sets the key's expiry. When the count passes the limit, the function raises
`RateLimitExceeded` with `Retry-After`. A limit of 0 returns without touching Redis.

A sliding window would smooth the boundary and cost more Redis commands. A token bucket is
another common limiter. The fixed window is one counter and one expiry.

### `src/jobqueue/log.py`
The formatter writes one JSON object per line. Extra fields passed by the API, such as path
and status, are copied onto that object. Plain text logs are easier to read by eye and harder
to filter. JSON keeps the fields separate.

### `src/jobqueue/api/health.py`
`GET /health` returns `{"status":"ok"}` and does not check dependencies. `GET /ready` checks
Postgres and Redis and returns 503 if either check fails. Neither endpoint requires an API
key.

### `src/jobqueue/api/deps.py`
After the API key resolves to a tenant, the request is counted. Over the limit, the API
returns 429. If Redis raises, the API returns 503. Failing open would drop the limit during a
Redis outage.

### `src/jobqueue/api/app.py`
The app opens a Redis client from `REDIS_URL` and logs each request with method, path,
status, and duration.

### `src/jobqueue/settings.py`
Reads `REDIS_URL`, `JOBQUEUE_RATE_LIMIT` (default 120), and `JOBQUEUE_RATE_WINDOW_SECONDS`
(default 60).

### `pyproject.toml`
Adds the `redis` client. The lockfile pins the version `uv` resolved.

### Tests
`tests/test_ratelimit.py` checks that a tenant is allowed up to the limit and then rejected,
that two tenants have separate counters, and that the API returns 429 after the limit.
`tests/test_ops.py` checks that `/ready` returns 503 when Redis is down.

## Design choices

**Redis, not Postgres, for the counter.** The counter changes on every request and does not
need to last. Redis `INCR` is shared by every API process.

**Fail closed.** A Redis error becomes 503, so the limit cannot disappear unnoticed.

**Liveness and readiness are different.** The process can be up while Postgres or Redis is
down. A load balancer should use `/ready` before sending traffic.

## Verified

At the time of M4: ruff clean, 90 tests passed. Live Compose: `/health` returned
`{"status":"ok"}`, `/ready` reported database and Redis `ok`, and an authenticated `GET /jobs`
wrote a JSON log line with the path and status.

## Interview questions

**Why Redis for rate limits?** The limit is a short-lived counter shared by every API process.

**What happens at the window boundary?** A client can use the end of one window and the start
of the next close together. The cap inside each window still holds.

**Why does a Redis outage return 503?** So the limit cannot disappear without the caller
seeing an error. Readiness fails for the same reason.
