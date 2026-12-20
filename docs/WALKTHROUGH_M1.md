# M1 walkthrough: skeleton, job model, state machine, migrations

This document explains every file added in M1, why it exists, and the trade-offs behind it.
Read it alongside the code; each section points at the file it describes.

**What M1 delivers:** a Python package `jobqueue` with (1) a `jobs` table in Postgres, created by
an Alembic migration, (2) a state machine that says which status changes are legal
(`queued`, `running`, `succeeded`, `failed`, `dead`), and (3) methods on the `Job` model that
move a job through that machine and refuse anything else. Docker Compose runs Postgres and
Redis locally. M1 has no API and no worker yet; those build on top of this.

---

## 1. File by file

### `pyproject.toml`
The single config file for the project (PEP 621). It declares:

- **Package metadata and dependencies.** Three runtime dependencies, all for the database:
  - `sqlalchemy` (2.x): the ORM and SQL toolkit.
  - `alembic`: schema migrations, from the SQLAlchemy authors.
  - `psycopg[binary]` (version 3): the Postgres driver. `[binary]` ships a prebuilt C library,
    so no compiler or `libpq` headers are needed to install it.

  FastAPI, Pydantic and the Redis client are part of the stack but are *not* added yet. Each one
  arrives in the milestone that first uses it (M2 and M4), so every dependency in the file has
  a reason to be there.
- **`[dependency-groups] dev`**: `pytest` and `ruff`, needed only to develop, not to run.
- **`[build-system]`**: `hatchling` builds the package. A build backend is needed because of the
  src layout: the package has to be *installed* (in editable mode, which `uv sync` does) to be
  importable.
- **`[tool.ruff]`**: line length 100, Python 3.12 syntax. The lint rules are `E`/`F` (style
  errors, unused imports, undefined names), `I` (import sorting), `UP` (modern syntax, e.g.
  `str | None`), `B` (likely bugs) and `SIM` (simplifications). The same set as P1.
- **`[tool.pytest.ini_options]`**: tests live in `tests/`. `-ra` prints a summary of skipped
  and failed tests, which matters here because the database tests skip without a database.

### `uv.lock` and `.python-version`
`uv.lock` records the exact version and hash of every package, including dependencies of
dependencies, so `uv sync` produces the same environment everywhere. At the time of M1 it pins
SQLAlchemy 2.1.10, Alembic 1.20.1, psycopg 3.3.10, pytest 9.2.0 and ruff 0.17.8.
`.python-version` tells uv to use Python 3.12. `requires-python = ">=3.12"` because the code uses
`enum.StrEnum` (3.11+) and `datetime.UTC` (3.11+), and 3.12 is what we test on.

### `.gitignore`
Ignores virtual environments, Python and tool caches, and `.env`, so local credentials can
never be committed by accident.

### `.env.example`
Lists every environment variable the project reads, with local-development values. Copy it to
`.env` (git-ignored). Docker Compose reads `.env` automatically; the app and tests read real
environment variables, so export them in your shell if you change anything. The values are
throwaway credentials for a database that only listens on your machine.

### `docker-compose.yml`
Two services:

- **`db`: Postgres 16.** User, password and database name come from environment variables
  with local defaults (`${POSTGRES_USER:-jobqueue}` means "use the variable, or `jobqueue` if
  unset"). Data lives in a named volume, `pgdata`, so it survives `docker compose down`
  (`down -v` deletes it). The healthcheck runs `pg_isready`; in M2 the API container will use
  `depends_on: condition: service_healthy` so it never starts before the database accepts
  connections. `$$` in the healthcheck escapes `$` so the variable is expanded inside the
  container, not by Compose.
- **`redis`: Redis 7**, with a `redis-cli ping` healthcheck. Nothing uses it in M1; M4 uses it
  for per-tenant rate limiting. It is here now because the brief puts it in M1, and so the local
  environment is complete from the start.

Both ports can be changed (`POSTGRES_PORT`, `REDIS_PORT`) if something else on your machine
already uses 5432 or 6379.

### `docker/postgres-init/01-create-test-db.sql`
The official Postgres image runs any `.sql` file in `/docker-entrypoint-initdb.d` once, when the
data volume is first created. This one creates a second database, `jobqueue_test`. The tests
drop and recreate every table, so they must never point at the development database. A
separate database in the same container is the cheapest way to guarantee that. Because it only
runs on first creation, an existing volume from before this file existed needs
`docker compose down -v` once.

### `src/jobqueue/__init__.py`
Marks `jobqueue` as a package and re-exports the three names most callers need: `Job`,
`JobStatus` and `InvalidTransition`.

### `src/jobqueue/settings.py`
Configuration from environment variables (12-factor style), in a frozen dataclass like P1.
M1 has one setting, `DATABASE_URL`. Its default matches the Compose database, so a fresh
checkout works with no setup. `from_env()` is a classmethod rather than reading `os.environ` at
import time, so tests can build `Settings` with any values.

### `src/jobqueue/states.py` (the most important file in M1)
The state machine, in pure Python with no database code.

- `JobStatus` is a `StrEnum`. Each member *is* a string (`JobStatus.QUEUED == "queued"` is
  true), so it can be written to a `VARCHAR` column, compared with values read back from the
  database, and serialized to JSON without conversion.
- `TRANSITIONS` maps each status to the set of statuses it may move to. This one dict *is* the
  state machine; everything else is derived from it or checked against it:

  | From | Allowed to | When |
  |---|---|---|
  | queued | running | a worker claims it |
  | running | succeeded | the handler returned |
  | running | failed | the handler raised and attempts remain; a retry is scheduled |
  | running | dead | the handler raised and no attempts remain |
  | failed | running | a worker claims it again once `run_at` has passed |
  | succeeded, dead | nothing | terminal |

- `TERMINAL_STATUSES` is computed from the table (statuses with no exits), so it cannot drift
  from it. `CLAIMABLE_STATUSES` (`queued`, `failed`) is what M3's workers will look for.
- `InvalidTransition` carries `current` and `target`, so a caller (or a log line in M4) can see
  exactly which move was refused.
- `can_transition` answers yes/no; `check_transition` raises. The model uses the latter.

### `src/jobqueue/db.py`
- `Base`: the SQLAlchemy 2.0 declarative base every model inherits from.
- `make_engine(url)`: creates the connection pool with `pool_pre_ping=True`, which tests a
  pooled connection with a cheap round trip before handing it out. Without it, the first query
  after a Postgres restart fails on a dead connection. M6 restarts the database on purpose, so
  this matters later.
- `make_session_factory(engine)`: `expire_on_commit=False` keeps an object's attributes
  readable after `commit()` instead of reloading them from the database on next access. That
  is the usual choice for request/response code, where you commit and then return the object.

### `src/jobqueue/models.py`
The `jobs` table and the methods that change a job's status.

**Columns:**

| Column | Type | Why |
|---|---|---|
| `id` | UUID, default `gen_random_uuid()` | Job ids will appear in API URLs. Random UUIDs can't be guessed or counted the way 1, 2, 3 can. `gen_random_uuid()` is built into Postgres 13+. |
| `tenant_id` | UUID, not null | Which customer owns the job. M2 adds a `tenants` table and a foreign key. UUID now so that step needs no type change. |
| `kind` | VARCHAR(100) | The job type, e.g. `send_email`. M3's workers map it to a handler function. |
| `payload` | JSONB, default `{}` | The handler's input. JSONB is Postgres' binary JSON: validated on write, queryable. |
| `status` | VARCHAR(16), default `queued` | One of the five statuses, enforced by a CHECK constraint. |
| `attempts` | INTEGER, default 0 | Attempts started so far, including the running one. |
| `max_attempts` | INTEGER, default 5 | When `attempts` reaches this and the attempt fails, the job goes `dead`. Per job, so a client can ask for fewer or more. |
| `run_at` | TIMESTAMPTZ, default `now()` | Earliest time a worker may pick it up. A retry sets it in the future; that is how backoff will be implemented. |
| `result` | JSONB, nullable | The handler's return value, set on success. |
| `last_error` | TEXT, nullable | The most recent failure message, for debugging and the dead-letter view. |
| `created_at`, `updated_at` | TIMESTAMPTZ | Audit. `updated_at` gets `onupdate=func.now()`, so every ORM update sets it. |
| `started_at`, `finished_at` | TIMESTAMPTZ, nullable | When the latest attempt started; when the job reached a terminal status. M7 computes latency from these. |

All timestamps are `timezone=True` (`TIMESTAMPTZ`): stored as UTC instants, so there is no
ambiguity across servers in different time zones or around daylight-saving changes.

**Constraints (`__table_args__`):**
- `ck_jobs_status`: status must be one of the five values. Built from `JobStatus`, so the enum
  is the single source of truth in Python.
- `ck_jobs_max_attempts_positive`: `max_attempts >= 1`.
- `ck_jobs_attempts_in_range`: `0 <= attempts <= max_attempts`. A worker bug that tried to run a
  job a sixth time would fail loudly at the database instead of silently over-running.

**Indexes:**
- `ix_jobs_tenant_id_created_at` on `(tenant_id, created_at)`: M2's "list my jobs, newest
  first" query filters by tenant and sorts by time. A composite index in that order serves both
  the filter and the sort.
- `ix_jobs_claimable_run_at` on `(run_at) WHERE status IN ('failed', 'queued')`: M3's workers
  ask "which claimable job is due soonest?". This is a **partial index**: only rows matching
  the `WHERE` are in it. Finished jobs accumulate forever but never enter it, so it stays small
  and fast no matter how much history the table holds.

**Methods:**
- `__init__` sets `status`, `attempts`, `max_attempts` and `payload` defaults in Python. Server
  defaults only exist once a row is inserted, so without this a brand-new `Job()` would have
  `attempts = None` and `job.start()` would crash. The database keeps its own server defaults
  too, so rows inserted by raw SQL get the same values.
- `start()`: `queued`/`failed` to `running`; increments `attempts`; sets `started_at`.
- `succeed(result)`: `running` to `succeeded`; stores the result; clears `last_error` (it may
  hold an error from an earlier attempt); sets `finished_at`.
- `fail(error, retry_at)`: if `attempts >= max_attempts`, `running` to `dead` (and sets
  `finished_at`); otherwise `running` to `failed` with `run_at = retry_at`. The caller computes
  `retry_at` because the backoff policy (exponential with jitter) is M3's job; the model only
  decides *whether* a retry happens.
- All three go through `_move_to`, which calls `check_transition` **before** changing anything.
  An illegal call raises `InvalidTransition` and leaves the job exactly as it was (a test
  checks that `last_error` is untouched after a refused `fail`).

`utcnow()` is a one-line helper so every timestamp the app writes is timezone-aware UTC. A
naive `datetime.now()` would be interpreted in the server's local time zone.

### `alembic.ini`
Alembic's config, trimmed to what we use: where the migration scripts live, a file-name template
so migrations are named `0001_create_jobs_table.py` (sorted by number rather than by a random
hash), and logging. It deliberately contains no database URL; see `env.py`.

### `alembic/env.py`
Alembic runs this for every command. It imports the models (so `Base.metadata` knows about the
`jobs` table) and gets the database URL from `sqlalchemy.url` if a caller set one (the tests
do, to point at the test database), otherwise from `Settings.from_env()`. The app and the
migrations therefore always read the same `DATABASE_URL`, and no credentials live in a config
file. It supports offline mode (`alembic upgrade head --sql`), which prints the SQL instead of
running it; useful for review, or for a DBA who applies changes by hand.

### `alembic/script.py.mako`
The template `alembic revision` uses for new migration files, edited to use the same modern
type hints as the rest of the code so new migrations pass ruff unchanged.

### `alembic/versions/0001_create_jobs_table.py`
Creates the table, its three CHECK constraints and its two indexes; `downgrade()` drops them in
reverse order. It is written by hand rather than autogenerated so every line is deliberate.
It repeats the status list as a literal instead of importing `JobStatus`. That is on purpose: a
migration is a snapshot of the schema *at that point in history*. If M5 added a status and
0001 imported the enum, replaying 0001 on a fresh database would silently create the new
schema, and the migration that adds the status would then fail. Tests catch the two drifting
apart (next sections).

### `tests/conftest.py`
Fixtures for the tests that need Postgres:

- `database_url` reads `TEST_DATABASE_URL`. If it is unset, those tests are **skipped** with a
  printed reason, so `uv run pytest` still runs the pure-Python tests on a machine with no
  database. In M5's CI the variable will always be set, so nothing is silently skipped there.
- `alembic_config` points Alembic at the test database.
- `migrated_engine` downgrades to empty (in case an earlier run was interrupted), upgrades to
  the latest migration, yields an engine, and downgrades again afterwards. Every database test
  therefore starts from a freshly migrated, empty schema, created by **the real migrations**
  rather than `Base.metadata.create_all()`. Tests run against the schema production will have.
- `session_factory` wraps that engine for ORM tests.

Running the migrations per test costs a few tens of milliseconds against local Postgres; the
whole suite of 57 tests took about 1.2 s on the machine described in section 3. Faster schemes (one migration per session plus rollback per test) can wait
until the suite is big enough to need them.

### `tests/test_states.py` (31 tests, no database)
- Writes the allowed moves out **a second time, by hand**, as the expected answer, then checks
  all 25 (from, to) pairs against the real table. A typo in either copy fails a test.
- Every status has a table entry; terminal statuses are exactly `succeeded` and `dead`;
  claimable statuses are exactly `queued` and `failed`; no status moves to itself.
- Every status is reachable from `queued` (a breadth-first walk of the table), so the machine
  has no unreachable states.

### `tests/test_job_lifecycle.py` (10 tests, no database)
The model's methods in plain Python: defaults on a new job, the happy path, failure with a
retry scheduled, retry-then-success clearing the error, going dead after `max_attempts`, a
one-attempt job going straight to dead, and the refusals: finishing a job that never started,
restarting a terminal job, starting a running job twice. Each refusal also checks the job did
not change.

### `tests/test_jobs_db.py` (13 tests, Postgres)
- Inserting through the ORM fills the server defaults (`id`, `created_at`, `run_at`).
- A **raw SQL** insert gets the same defaults as the ORM, so scripts and other services can't
  create a half-initialized row.
- A full lifecycle (start, fail, start, succeed) across separate sessions, reading back from the
  database each time: JSONB payload and result, UUID tenant, attempts, timestamps.
- The CHECK constraints **reject** bad rows (`status = 'paused'`, `max_attempts = 0`,
  `attempts = -1`, `attempts = max_attempts + 1`), and **accept** the valid edge values (every
  `JobStatus`, and `max_attempts = attempts = 1`).

### `tests/test_migrations.py` (3 tests, Postgres)
- After `upgrade head`, Alembic's `compare_metadata` finds **no differences** between the
  database and the models: same tables, columns, types, nullability and indexed columns.
- The three CHECK constraints and two indexes exist, and the partial index's `WHERE` covers
  `failed` and `queued`.
- `downgrade base` leaves only Alembic's own `alembic_version` table, and upgrading again works.

**Why both of these and the CHECK tests above?** `compare_metadata` does not compare CHECK
constraint bodies or partial-index `WHERE` clauses. I checked this directly: editing the
migration to `max_attempts >= 2`, or to drop `failed` from the index's `WHERE`, still passed
`test_upgrade_matches_models`. The explicit index test catches the `WHERE` change, and the
"accepts valid edge values" test catches a constraint that is stricter than the model (it fails
on `max_attempts = 1` and on `status = 'dead'` if `dead` is left out). This is the kind of gap
that is easy to assume away.

### `README.md`, `LICENSE`
The README has the goal, the M1 to M8 roadmap, the job lifecycle diagram (Mermaid, which GitHub
renders) and copy-pasteable commands. MIT license, the same as P1.

---

## 2. Design choices and alternatives

### Postgres as the queue vs Redis (or RabbitMQ, SQS) as the queue
The jobs live in a Postgres table, and in M3 workers will claim them with
`SELECT ... FOR UPDATE SKIP LOCKED`. Reasons:

- **One source of truth, with transactions.** Job state, tenant data, API keys and idempotency
  keys are all in one database. "Record the result and mark the job succeeded" is one ACID
  transaction. With Redis as the queue and Postgres for state, every handoff between the two is
  a place where a crash can lose or duplicate a job, and M6 has to prove neither happens.
- **Queryable history.** Listing a tenant's jobs, filtering by status and inspecting dead jobs
  are plain SQL. A Redis list or a broker queue can't answer "show me tenant X's failed jobs".
- **Durability by default.** Postgres writes to its WAL before confirming a commit. Redis is
  in-memory with optional persistence that, by default, can lose the last second of writes.

The cost is throughput: a dedicated broker can move far more messages per second than a table
with row locks. For a service whose jobs do real work (emails, image resizing), the database
is rarely the bottleneck. M7 will measure where the ceiling actually is on this design rather
than guess. Redis is still in the stack, for what it's best at: fast counters for rate limiting
(M4).

This is a well-trodden pattern; libraries such as Oban (Elixir), good_job (Rails), and
graphile-worker and pg-boss (Node) all queue jobs in Postgres.

### `VARCHAR` + CHECK constraint vs a native Postgres `ENUM` type
Postgres has `CREATE TYPE job_status AS ENUM (...)`. It was rejected because changing an enum is
awkward: you can add a value but not remove or rename one without recreating the type, and
`ALTER TYPE ... ADD VALUE` has transaction restrictions that complicate migrations. A CHECK
constraint is changed with a plain drop-and-add inside a normal migration. The storage
difference for five short strings is negligible.

### Statuses: why both `failed` and `dead`?
The brief lists five statuses. `failed` means "this attempt failed; a retry is scheduled", and
`dead` means "out of attempts; a person needs to look" (the dead-letter state). Keeping them
separate lets a worker claim `failed` jobs once `run_at` passes, while `dead` jobs are never
claimed. The alternative of sending a failed attempt straight back to `queued` would lose the
information that the job has failed before, which matters for dashboards and debugging.

A worker that crashes mid-job leaves it in `running`. Recovering those (a lease or heartbeat
that expires) is part of M3 and M6. That will add columns such as a lease expiry, in a new
migration, rather than guessing at them now.

### State machine in Python *and* constraints in the database
The Python state machine enforces *moves* (queued may become running, but not succeeded). That
needs to know the old and new status, which a CHECK constraint cannot see. The database
enforces *values* (status is one of five, attempts in range), which holds no matter what code
writes the row. Each layer does what it can do well. A database trigger could enforce the
moves too, but it would put business logic in PL/pgSQL, which is harder to test and to explain.

In M3, claiming a job will be a single SQL `UPDATE ... WHERE status IN ('queued', 'failed')`,
so the database does the concurrency-safe part, and the Python methods handle the rest of the
lifecycle on a job the worker already owns.

### Methods on the model vs a separate service layer
`start`/`succeed`/`fail` live on `Job` because they only touch that job's own fields, a pattern
often called a rich domain model. A separate `JobService` would add a layer with nothing else
in it yet. If later logic needs other objects (e.g. emitting metrics on every transition), it
can move out then.

### UUID vs auto-increment integer ids
An integer id leaks information (job 1,000,000 tells a competitor your volume) and invites
enumeration (`GET /jobs/1`, `/jobs/2`, ...). Tenant isolation in M2 is the real defence against
reading other tenants' jobs, but unguessable ids are a cheap second layer. Random UUIDs cost
16 bytes instead of 8 and make the primary-key index a little less compact, because inserts
land at random positions. UUIDv7 (time-ordered) would fix that, but Postgres 16 has no built-in
generator for it (Postgres 18 adds `uuidv7()`), so `gen_random_uuid()` (v4) keeps the setup
simple.

### Hand-written migrations vs `--autogenerate`
Autogenerate is a good starting point but misses things: it doesn't compare CHECK constraints
or partial-index `WHERE` clauses (verified, see `tests/test_migrations.py` above), and it sees a
renamed column as a drop plus an add, which would delete the data. Writing migrations by hand and then *testing* them against the models
gives the convenience check without trusting the generator blindly.

### Tests against real Postgres vs SQLite
P1 ran its database tests on SQLite as well as Postgres. This project uses Postgres only:
JSONB, `gen_random_uuid()`, partial indexes and (in M3) `SKIP LOCKED` don't exist in SQLite or
behave differently there, so a SQLite test would be testing a different system. The cost is
that database tests need Docker running; without it they skip, and the 41 pure-Python tests
still run.

### src layout and uv
Same choices as P1, for the same reasons. With a src layout, the package can only be imported
once it is installed, so tests can't accidentally import it from the working directory. uv
creates the venv, resolves and locks dependencies, and runs commands, all in one fast tool.

---

## 3. What I verified

Run on the cloud development VM used to build M1 (Linux x86_64, Docker 29.1.3 with Compose
2.40.3, Postgres 16.16 and Redis 7.4.12 from `docker compose up -d`, Python 3.12.3, uv 0.14.0):

- `uv run ruff check .` and `uv run ruff format --check .`: clean.
- `uv run pytest` with `TEST_DATABASE_URL` set: 57 passed.
- `uv run pytest` without it: 41 passed, 16 skipped, with the reason printed.
- `uv run alembic upgrade head` on the development database, then `\d jobs` in psql: the
  columns, defaults, CHECK constraints and both indexes appear as described above.
- `alembic downgrade base` and `alembic upgrade head --sql` both work.
- `docker compose exec redis redis-cli ping` returns `PONG`; both containers report `healthy`.
- Deliberately breaking the migration (a stricter CHECK, a narrower index `WHERE`, a missing
  status) makes the suite fail, as described under `tests/test_migrations.py`.

---

## 4. Likely interview questions

**Q1. Why store jobs in Postgres instead of using Redis or RabbitMQ as the queue?**
Because job state, tenants and idempotency keys then share one transactional store. Finishing a
job and recording its result is one ACID commit, so there's no window where the two systems
disagree. History is queryable with SQL, and commits are durable by default. The trade-off is
peak throughput, which M7 measures instead of guessing. `SKIP LOCKED` (M3) is what makes a
table usable as a queue under concurrency.

**Q2. Walk me through the state machine.**
A job starts `queued`. A worker claims it and it becomes `running`, with `attempts` going up by
one. If the handler returns, it's `succeeded`. If it raises and attempts remain, it's `failed`
with `run_at` set in the future; once that time passes a worker claims it again. If it raises
on the last allowed attempt, it's `dead`. `succeeded` and `dead` are terminal. The table lives
in one dict in `states.py`, and a test re-states it by hand and checks all 25 pairs.

**Q3. What's the difference between `failed` and `dead`?**
`failed` is temporary: one attempt failed and a retry is scheduled. `dead` is permanent: all
`max_attempts` failed, so it's in the dead-letter state for a human to look at. Workers claim
`failed` jobs but never `dead` ones.

**Q4. Why both a Python state machine and database constraints?**
They protect different things. Python knows the old and new status, so it enforces legal
*moves*. The database can't see the previous value in a CHECK constraint, but it enforces legal
*values* no matter who writes the row: an ad-hoc script, a future service, a buggy migration.

**Q5. Why a CHECK constraint and not a Postgres ENUM?**
Enums are hard to change: you can't remove or rename a value without recreating the type, and
adding one has transaction restrictions. Changing a CHECK constraint is a normal migration.

**Q6. What is a partial index and why use one here?**
An index with a `WHERE` clause: only matching rows are indexed. Workers only ever look for
`queued` or `failed` jobs that are due, while the table fills up with finished jobs. The
partial index on `run_at` only contains claimable rows, so it stays small and the claim query
stays fast however much history accumulates.

**Q7. Why UUIDs for job ids?**
Job ids go in URLs. Sequential integers leak volume and invite enumeration. Tenant checks are
the real protection, and unguessable ids are a cheap extra layer. The cost is a larger, less
ordered primary-key index; UUIDv7 would fix the ordering but isn't built into Postgres 16.

**Q8. How do you know the migrations match the models?**
A test runs the real migrations on an empty Postgres database and uses Alembic's
`compare_metadata` to diff the result against the models; it must be empty. That diff ignores
CHECK constraint bodies and partial-index `WHERE` clauses, which I verified by breaking them on
purpose. So other tests check the index definition and that the constraints accept and reject
exactly the right values. Every database test also builds its schema with the real migrations
rather than `create_all()`.

**Q9. Why doesn't migration 0001 import `JobStatus`?**
A migration is a snapshot of history. If it imported the current enum, replaying it later
would create today's schema instead of the original one, and the later migration that changed
it would break. So the migration holds literals, and tests check the two agree.

**Q10. What happens if a worker dies while a job is `running`?**
In M1, nothing yet: the job would stay `running`. Detecting and recovering it (a lease that
expires, so the job becomes claimable again) is part of M3, and M6 proves it works by killing
a worker mid-run. I left it out of M1 rather than adding columns before the code that uses them
exists.

**Q11. Why do the tests skip instead of fail without a database?**
So a contributor without Docker can still run the 41 pure-Python tests, and pytest's `-ra`
summary says exactly what was skipped and why. In CI (M5) `TEST_DATABASE_URL` is always set, so
nothing is skipped there.

**Q12. Why `TIMESTAMPTZ` everywhere?**
It stores an absolute instant (UTC internally), so times from servers in different time zones
compare correctly and daylight-saving changes can't create duplicate or missing hours. The app
writes timezone-aware UTC (`utcnow()`), never naive datetimes.
