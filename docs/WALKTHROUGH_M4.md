# M4 walkthrough: rate limits, structured logs, health

**What M4 delivers:** each tenant has a request limit stored in Redis. API logs are one JSON
object per line. `/health` says the process is alive. `/ready` checks Postgres and Redis.

## Files

- `src/jobqueue/ratelimit.py`: a fixed window. `INCR` the tenant's counter for the current
  window, set the expiry on the first request, reject when the count passes the limit.
- `src/jobqueue/log.py`: a JSON formatter. Request logs include method, path, status and
  duration.
- `src/jobqueue/api/health.py`: `/health` and `/ready`. Neither needs an API key.
- `src/jobqueue/api/deps.py`: after a key is accepted, the request is counted. Over the limit
  returns 429 and `Retry-After`. If Redis is down, the API returns 503 rather than silently
  dropping the limit.
- Settings: `REDIS_URL`, `JOBQUEUE_RATE_LIMIT` (default 120), `JOBQUEUE_RATE_WINDOW_SECONDS`
  (default 60). A limit of 0 turns limiting off.

## Design choices

**Redis, not Postgres, for the counter.** The counter changes on every request and does not
need to survive forever. Redis `INCR` is atomic across API processes, and the key expires on
its own.

**Fixed window.** It is one counter and one expiry. The cost is a possible burst at the
window boundary. A sliding window is smoother and harder to explain.

**Fail closed.** If the limiter cannot reach Redis, authenticated requests get 503. Failing
open would turn a Redis outage into an unlimited API.

**Health versus ready.** A process can be alive and still unable to serve, because Postgres
or Redis is down. `/health` is the liveness check. `/ready` is the one a load balancer should
use before sending traffic.

## Verified

- ruff clean.
- `pytest` with Postgres and Redis: 90 passed.
- Live Compose: `GET /health` returned `{"status":"ok"}`. `GET /ready` returned database and
  redis both `ok`. An authenticated `GET /jobs` returned 200. The API log line was JSON and
  included the path and status.

## Interview questions

**Why Redis for rate limits?** The limit is a counter with a short lifetime, shared by every
API process. Redis does that with one atomic increment.

**What happens at the window boundary?** A client can use the end of one window and the start
of the next close together. The cap inside each window still holds.

**Why does a Redis outage return 503?** So the limit cannot disappear without anyone noticing.
Readiness fails for the same reason.
