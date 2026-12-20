# job-queue-service

A reliable, multi-tenant background-job service in Python: clients submit jobs over an API,
workers run them with retries, and the system guarantees no job is lost or run twice. Built to
be proved, not claimed: tests, CI, a fault-injection test and a load test, with measured results.

**Status: M1 of 8.** The skeleton, the job model and its state machine, and the database
migrations exist. There is no API or worker yet; see the roadmap.

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| M1 | Repo skeleton (uv, src layout, ruff, pytest), Docker Compose with Postgres and Redis, job model and state machine, migrations | done |
| M2 | API to submit, fetch and list jobs; API-key auth (hashed keys); per-tenant isolation | |
| M3 | Workers that claim jobs safely under concurrency (`FOR UPDATE SKIP LOCKED`), retries with exponential backoff and jitter, dead-letter state, idempotency keys | |
| M4 | Per-tenant rate limiting, structured logging, health endpoints | |
| M5 | Unit and integration tests against real Postgres/Redis in CI; GitHub Actions with coverage | |
| M6 | Fault injection: kill a worker, restart the DB, prove no job is lost or run twice | |
| M7 | Load test: sustained jobs/sec and p50/p95/p99 latency, with the machine spec | |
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
uv sync                      # create .venv and install the exact locked versions
docker compose up -d         # Postgres on :5432 (plus a jobqueue_test database), Redis on :6379
uv run alembic upgrade head  # create the jobs table in the development database
```

Tests and lint:

```bash
uv run ruff check . && uv run ruff format --check .
TEST_DATABASE_URL=postgresql+psycopg://jobqueue:jobqueue@localhost:5432/jobqueue_test uv run pytest
```

Without `TEST_DATABASE_URL`, the database tests are skipped (pytest prints why) and only the
pure-Python state-machine tests run. The tests wipe the database they are given, which is why
they use the separate `jobqueue_test` database.

Other useful commands:

```bash
uv run alembic upgrade head --sql   # print the migration SQL without running it
uv run alembic downgrade base       # drop everything the migrations created
docker compose down -v              # stop the containers and delete their data
```

Settings come from environment variables (see [`.env.example`](.env.example)). The defaults
match the Compose file, so nothing needs configuring locally. Never commit a real `.env`; it is
git-ignored.

## Docs

- [docs/WALKTHROUGH_M1.md](docs/WALKTHROUGH_M1.md): every file in M1, the design choices and
  their alternatives, and likely interview questions.

## License

MIT
