# M5 walkthrough: tests and CI

**What M5 delivers:** GitHub Actions runs ruff and the full test suite against real Postgres
and Redis on every pull request, and uploads a coverage report.

## Files

- `.github/workflows/ci.yml`: starts Postgres 16 and Redis 7 as service containers, installs
  the locked environment with uv, then runs `ruff check`, `ruff format --check`, and pytest
  with coverage.
- `pyproject.toml`: coverage is measured on the `jobqueue` package, with branch coverage.
- `tests/test_ops.py`: readiness returns 503 when Redis is down, the JSON formatter keeps
  the extra fields, and `sleep` rejects an out-of-range duration.
- `.gitignore`: `coverage.xml` is not committed. CI uploads it as an artifact.

## Design choices

**Real services in CI.** The database tests need Postgres features SQLite does not have, and
the rate limiter needs Redis. CI starts both, and sets `TEST_DATABASE_URL` and
`TEST_REDIS_URL`, so those tests cannot silently skip.

**Coverage is reported, not gated.** A threshold picked before looking at the code either
fails for the wrong reason or is set so low it means nothing. The report shows which lines
the tests miss. The local run below is one measurement on this machine; the CI run is the
one that counts for a pull request.

## Verified

Local run on the cloud VM, with Compose Postgres and Redis:

- ruff clean.
- 93 passed.
- Coverage of `jobqueue`: 88% (499 statements, 51 missed, branch coverage on).

Uncovered lines are mostly process entry points (`main` functions), the lease heartbeat
loop, and the idempotency race branch.

## Interview questions

**Why not use SQLite in CI?** The claim query, JSONB, partial indexes and `SKIP LOCKED` are
Postgres behaviour. A SQLite test would pass against a different system.

**Why upload coverage instead of failing under a percentage?** The report is useful for
seeing gaps. A percentage gate encourages tests that raise the number without checking
behaviour.
