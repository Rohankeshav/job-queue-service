# job-queue-service

A reliable, multi-tenant background-job service in Python: clients submit jobs over an API,
workers run them with retries, and a job is not lost if a worker or the database dies. A handler
can start again after a crash; a job is completed once. Built to be proved, not claimed: tests,
CI, a fault-injection test and a load test, with measured results.

**Status: M7 of 8.** A load test on this machine measured sustained completions and latency
percentiles. See the roadmap and the M7 walkthrough.

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| M1 | Repo skeleton (uv, src layout, ruff, pytest), Docker Compose with Postgres and Redis, job model and state machine, migrations | done |
| M2 | API to submit, fetch and list jobs; API-key auth (hashed keys); per-tenant isolation | done |
| M3 | Workers that claim jobs safely under concurrency (`FOR UPDATE SKIP LOCKED`), retries with exponential backoff and jitter, dead-letter state, idempotency keys | done |
| M4 | Per-tenant rate limiting, structured logging, health endpoints | done |
| M5 | Unit and integration tests against real Postgres/Redis in CI; GitHub Actions with coverage | done |
| M6 | Fault injection: kill a worker, restart the DB, report lost and completed-twice counts | done |
| M7 | Load test: sustained jobs/sec and p50/p95/p99 latency, with the machine spec | done |
| M8 | Portfolio README with measured results, walkthroughs, interview prep | |

## Job lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued: submitted
    queued --> running: worker claims it
    running --> succeeded: handler returned
    running --> failed: error, attempts left
    failed --> running: claimed again after run_at
    running --> dead: error, no attempts left
    succeeded --> [*]
    dead --> [*]
```

The allowed moves live in one table in [`src/jobqueue/states.py`](src/jobqueue/states.py). The
`Job` model refuses any other move, and CHECK constraints in Postgres reject unknown statuses
and impossible attempt counts even from raw SQL.

## Run it locally

Requirements: [uv](https://docs.astral.sh/uv/) and Docker (with Compose v2).

```bash
git clone https://github.com/Rohankeshav/job-queue-service && cd job-queue-service
docker compose up -d --build   # API http://localhost:8000, a worker, Postgres :5432, Redis :6379
```

Compose runs migrations once, then starts the API and a worker. Interactive docs are at
http://localhost:8000/docs. Built-in job kinds are `echo`, `sleep` and `fail`.

Create a tenant. The API key is printed once and is not stored:

```bash
docker compose exec api jobqueue-create-tenant --name acme
```

Then submit and fetch a job, replacing `KEY` with the printed key:

```bash
curl -sS -X POST http://localhost:8000/jobs \
  -H "Authorization: Bearer KEY" -H "Content-Type: application/json" \
  -d '{"kind":"send_email","payload":{"to":"a@example.com"}}'

curl -sS http://localhost:8000/jobs -H "Authorization: Bearer KEY"
```

| Method | Path | What it does |
|---|---|---|
| POST | `/jobs` | Submit a job. Body: `kind`, optional `payload`, optional `max_attempts` (1 to 20). Optional header `Idempotency-Key`: a repeat returns the original job. |
| GET | `/jobs/{id}` | Fetch one of the caller's jobs. Another tenant's job returns 404. |
| GET | `/jobs` | List the caller's jobs, newest first. Optional `status`, `limit` (1 to 100), `offset`. |
| GET | `/health` | Liveness. No API key. |
| GET | `/ready` | Readiness. Checks Postgres and Redis. No API key. |

Every job endpoint requires `Authorization: Bearer <api key>`. A missing, unknown or revoked
key returns 401. Each tenant may make 120 job requests per 60 seconds by default; the next
request returns 429. The limits are `JOBQUEUE_RATE_LIMIT` and `JOBQUEUE_RATE_WINDOW_SECONDS`.

To run the API on the host instead of in Docker:

```bash
uv sync
docker compose up -d db redis
uv run alembic upgrade head
uv run jobqueue-create-tenant --name acme
uv run jobqueue-api
```

Tests and lint:

```bash
uv run ruff check . && uv run ruff format --check .
TEST_DATABASE_URL=postgresql+psycopg://jobqueue:jobqueue@localhost:5432/jobqueue_test \
  TEST_REDIS_URL=redis://localhost:6379/15 \
  uv run pytest --cov=jobqueue --cov-report=term-missing
```

Without `TEST_DATABASE_URL`, the database tests are skipped (pytest prints why) and only the
pure-Python tests run. The tests wipe the database they are given, which is why they use the
separate `jobqueue_test` database.

Other useful commands:

```bash
uv run alembic upgrade head --sql   # print the migration SQL without running it
uv run alembic downgrade base       # drop everything the migrations created
docker compose down -v              # stop the containers and delete their data
uv run python scripts/fault_inject.py   # kill the worker, restart Postgres, print the counts
JOBQUEUE_RATE_LIMIT=0 docker compose up -d api   # the load test turns the per-tenant cap off
uv run python scripts/load_test.py               # 8 Locust users for 60 seconds, then print the counts
```

Settings come from environment variables (see [`.env.example`](.env.example)). The defaults
match the Compose file, so nothing needs configuring locally. Never commit a real `.env`; it is
git-ignored.

## Docs

- [docs/WALKTHROUGH_M1.md](docs/WALKTHROUGH_M1.md): skeleton, job model, state machine, migrations.
- [docs/WALKTHROUGH_M2.md](docs/WALKTHROUGH_M2.md): the API, hashed API keys, and tenant isolation.
- [docs/WALKTHROUGH_M3.md](docs/WALKTHROUGH_M3.md): workers, retries, leases, and idempotency.
- [docs/WALKTHROUGH_M4.md](docs/WALKTHROUGH_M4.md): rate limits, JSON logs, and health checks.
- [docs/WALKTHROUGH_M5.md](docs/WALKTHROUGH_M5.md): CI against Postgres and Redis, and coverage.
- [docs/WALKTHROUGH_M6.md](docs/WALKTHROUGH_M6.md): fault injection, and the counts from the run.
- [docs/WALKTHROUGH_M7.md](docs/WALKTHROUGH_M7.md): the load test, the machine, and the measured rates.

## License

MIT
