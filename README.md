# job-queue-service

A multi-tenant background-job service. Clients submit jobs over an API. Workers claim them
with Postgres row locks, retry failures, and complete each job once. A fault-injection run and
a load test report what this machine actually measured.

## Results

Measured on a cloud VM with 4 vCPU (Intel Xeon), 15 GiB RAM, Python 3.12.3, Docker 29.1.3,
and Compose 2.40.3. The load generator ran on the same VM as the API, the worker, Postgres,
and Redis.

| Check | Result |
|---|---|
| Tests | 93 passed. Coverage of `jobqueue`: 88% (520 statements, 56 missed, branch coverage on). |
| Kill the worker mid-run | 12 submitted, 12 succeeded, 0 lost, 0 completed twice. Handler starts: 13. Jobs whose handler started more than once: 1. |
| Restart Postgres mid-run | 12 submitted, 12 succeeded, 0 lost, 0 completed twice. Handler starts: 12. |
| Load test, 8 Locust users, 60 s | 12558 `POST /jobs`, 0 failures. Submit p50 / p95 / p99: 37 / 49 / 63 ms. |
| Same load test, completions | 151.00325301849827 jobs/s after a 10 s warmup. All 12558 jobs succeeded. |
| Same load test, end to end | p50 / p95 / p99: 9068.458999999999 / 16711.73445 / 16751.25747 ms. |

The fault run used one worker, a 30 second lease, and 12 jobs that each slept 4 seconds. After
the worker was killed, one job's handler started twice and the job was still completed once.
The load test set `JOBQUEUE_RATE_LIMIT=0` so the default cap of 120 requests per 60 seconds
was not the limit being measured. The single worker finished jobs more slowly than the eight
clients submitted them, so end-to-end latency is mostly time spent queued. Raw output is in
[`docs/results/`](docs/results/).

## Quick start

Requirements: [uv](https://docs.astral.sh/uv/) and Docker with Compose v2.

```bash
git clone https://github.com/Rohankeshav/job-queue-service && cd job-queue-service
docker compose up -d --build   # API http://localhost:8000, a worker, Postgres :5432, Redis :6379
docker compose exec api jobqueue-create-tenant --name acme
```

The API key is printed once and is not stored. Submit a job, replacing `KEY`:

```bash
curl -sS -X POST http://localhost:8000/jobs \
  -H "Authorization: Bearer KEY" -H "Content-Type: application/json" \
  -d '{"kind":"echo","payload":{"hello":"world"}}'
```

Interactive docs are at http://localhost:8000/docs. Built-in kinds are `echo`, `sleep`, and
`fail`.

| Method | Path | What it does |
|---|---|---|
| POST | `/jobs` | Submit a job. Optional `Idempotency-Key`: a repeat returns the original job. |
| GET | `/jobs/{id}` | Fetch one of the caller's jobs. Another tenant's job returns 404. |
| GET | `/jobs` | List the caller's jobs, newest first. |
| GET | `/health` | Liveness. No API key. |
| GET | `/ready` | Readiness. Checks Postgres and Redis. |

Every job endpoint requires `Authorization: Bearer <api key>`. A missing, unknown, or revoked
key returns 401. Each tenant may make 120 job requests per 60 seconds by default. The next
request returns 429.

## How it works

```mermaid
flowchart LR
    C[Client] -->|API key| A[FastAPI]
    A -->|insert queued job| P[(Postgres)]
    A -->|count request| R[(Redis)]
    W[Worker] -->|FOR UPDATE SKIP LOCKED| P
    W -->|handler| W
    W -->|succeed or retry| P
```

1. **The job row is the queue.** A worker claims one due job with `FOR UPDATE SKIP LOCKED`, so
   two workers do not take the same row.
2. **A lease covers a dead worker.** The worker renews `lease_expires_at` while the handler
   runs. If renewal stops, another worker can claim the job after the lease expires.
3. **Retries back off.** A failed attempt waits `uniform(0, min(60, 2^(attempts-1)))` seconds.
   After `max_attempts` the job moves to `dead`.
4. **Completion is one transaction.** The success update and the `job_completions` row commit
   together. `job_id` is the primary key, so a second completion cannot be stored. The handler
   itself can start again after a crash. That is at-least-once execution.
5. **Tenants are isolated by the API key.** The database stores only the SHA-256 hash of the
   key. Every job query filters on the tenant from that key.

## Stack

Python 3.12 · uv · FastAPI · Pydantic v2 · SQLAlchemy 2 · Alembic · Postgres 16 · Redis 7 ·
Docker Compose · GitHub Actions · pytest · ruff · Locust

## Milestones

| | Scope | Walkthrough |
|---|---|---|
| M1 | Skeleton, job model, state machine, migrations | [M1](docs/WALKTHROUGH_M1.md) |
| M2 | Job API, hashed API keys, tenant isolation | [M2](docs/WALKTHROUGH_M2.md) |
| M3 | Workers, retries, leases, idempotency keys | [M3](docs/WALKTHROUGH_M3.md) |
| M4 | Per-tenant rate limits, JSON logs, health checks | [M4](docs/WALKTHROUGH_M4.md) |
| M5 | Tests against Postgres and Redis in CI, coverage report | [M5](docs/WALKTHROUGH_M5.md) |
| M6 | Fault injection: kill a worker, restart the database | [M6](docs/WALKTHROUGH_M6.md) |
| M7 | Load test: completions per second and latency percentiles | [M7](docs/WALKTHROUGH_M7.md) |
| M8 | This README, the walkthroughs, and interview prep | [M8](docs/WALKTHROUGH_M8.md) |

Each walkthrough covers the files from that milestone, the design choices and the alternatives,
and likely interview questions. Resume bullets that use only the measured numbers are in
[`docs/INTERVIEW_PREP.md`](docs/INTERVIEW_PREP.md).

## Development

```bash
uv sync
docker compose up -d db redis
uv run alembic upgrade head
TEST_DATABASE_URL=postgresql+psycopg://jobqueue:jobqueue@localhost:5432/jobqueue_test \
  TEST_REDIS_URL=redis://localhost:6379/15 \
  uv run pytest --cov=jobqueue --cov-report=term-missing
uv run ruff check . && uv run ruff format --check .
```

Without `TEST_DATABASE_URL`, the database tests skip. The tests wipe the database they are
given, which is why they use `jobqueue_test`.

```bash
uv run python scripts/fault_inject.py
JOBQUEUE_RATE_LIMIT=0 docker compose up -d api
uv run python scripts/load_test.py
docker compose up -d api   # restore the default rate limit
```

Settings come from environment variables. See [`.env.example`](.env.example). Never commit a
real `.env`.

## Limits

- One Compose worker was used for the fault run and the load test. The load-test rate is not a
  measurement of several workers.
- Handler execution is at-least-once. The kill run recorded 13 handler starts for 12 jobs.
- The load test and the service shared one 4 vCPU VM.
- Coverage is reported. CI does not fail the build for a coverage percentage.

## License

MIT
