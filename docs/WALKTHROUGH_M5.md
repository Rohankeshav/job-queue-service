# M5 walkthrough: tests and CI

This document explains every file added or changed in M5, the alternatives, and the questions
that usually follow.

**What M5 delivers:** GitHub Actions runs ruff and the test suite against Postgres and Redis
on every pull request, and uploads a coverage report.

## File by file

### `.github/workflows/ci.yml`
The workflow starts Postgres 16 and Redis 7, installs the locked environment with uv, then
runs `ruff check`, `ruff format --check`, and pytest with coverage. It sets
`TEST_DATABASE_URL` and `TEST_REDIS_URL`, so the integration tests run instead of skipping.
`coverage.xml` is uploaded as an artifact.

### `pyproject.toml`
Adds `pytest-cov`. Coverage is measured on the `jobqueue` package, with branch coverage on.

### `tests/test_ops.py`
Checks that readiness returns 503 when Redis is down, that the JSON formatter keeps extra
fields, and that `sleep` rejects a duration outside 0 to 30.

### `.gitignore`
`coverage.xml` and `.coverage` are not committed.

## Design choices

**Real services in CI.** The claim query, JSONB, partial indexes, and `SKIP LOCKED` are
Postgres behaviour. SQLite would test a different system. The rate limiter needs Redis.

**Coverage is reported, not gated.** A percentage chosen in advance either fails for the
wrong reason or is set so low that it means nothing. The report shows the missed lines. A
gate would be the alternative, and it rewards tests that raise the number without checking
behaviour.

## Verified

At the time of M5, on the cloud VM: ruff clean, 93 tests passed, coverage 88% (499 statements,
51 missed, branch coverage on). Later milestones added statements. The M8 local run is 88%
(520 statements, 56 missed).

Uncovered lines are mostly process entry points, the lease heartbeat loop, and the
idempotency race branch.

## Interview questions

**Why not use SQLite in CI?** The claim query and the indexes are Postgres behaviour.

**Why upload coverage instead of failing under a percentage?** The report shows gaps. A
percentage gate encourages tests that raise the number without checking behaviour.
