# M2 walkthrough: job API, hashed API keys, tenant isolation

This document explains every file added or changed in M2, why it exists, and the trade-offs
behind it. Read it alongside the code.

**What M2 delivers:** an HTTP API to submit, fetch and list jobs. Each request carries an API
key. The database stores only a hash of that key. Every job query is limited to the tenant the
key belongs to, so one tenant cannot read another tenant's jobs. There is still no worker:
a submitted job stays `queued` until M3.

---

## 1. File by file

### `pyproject.toml` and `uv.lock`
M2 adds the packages the API needs, and nothing else:

- `fastapi`: the HTTP framework. It validates requests with Pydantic and serves `/docs`.
- `uvicorn`: the server that runs the app.
- `pydantic`: request and response shapes. FastAPI depends on it; it is listed directly because
  the API code imports it.

Dev dependencies gain `httpx`, which FastAPI's `TestClient` uses. Two console commands are
declared: `jobqueue-api` and `jobqueue-create-tenant`. At the time of M2 the lockfile pins
FastAPI 0.168.3, Pydantic 2.14.4 and uvicorn 0.58.0.

### `src/jobqueue/models.py`
Two new tables, and a foreign key on the one M1 created.

- `tenants`: `id`, `name`, `created_at`. A customer of the service.
- `api_keys`: `id`, `tenant_id`, `key_hash`, `created_at`, `revoked_at`. `key_hash` is unique,
  so looking a key up is one indexed query. `revoked_at` is null while the key works. Setting
  it revokes the key without deleting the row.
- `jobs.tenant_id` now has a foreign key to `tenants.id`. A job cannot be inserted for a tenant
  that does not exist. M1 left the column unconstrained because the tenants table did not
  exist yet.

### `src/jobqueue/auth.py`
- `generate_api_key()` returns `jq_` plus 32 random bytes from `secrets.token_urlsafe`. The
  prefix makes a leaked key recognizable in logs and secret scanners.
- `hash_api_key()` returns the SHA-256 hex digest, 64 characters.
- `tenant_for_key()` hashes the presented key, looks up that hash, and returns the tenant only
  if the key exists and `revoked_at` is null. An unknown key, a revoked key, and a string that
  does not start with `jq_` all return `None`. The API turns all three into the same 401.

The plaintext key is never written to the database, a log, or a response other than the one
printed by `jobqueue-create-tenant`.

### `src/jobqueue/api/schemas.py`
The JSON contract.

- `JobCreate`: `kind` (1 to 100 characters), `payload` (an object, default `{}`),
  `max_attempts` (1 to 20, default 5). `extra="forbid"` rejects unknown fields, including a
  client-supplied `tenant_id`. The tenant always comes from the API key.
- `JobOut`: the fields a client may see. It includes status, attempts, result and the
  timestamps. It does not include anything the client did not already know.
- `JobList`: `items`, plus the `limit` and `offset` that were applied.

### `src/jobqueue/api/deps.py`
Two FastAPI dependencies.

- `get_session` opens one SQLAlchemy session per request and closes it when the request ends.
- `get_current_tenant` reads `Authorization: Bearer <key>`. A missing header, the wrong scheme,
  an unknown key and a revoked key all raise the same 401, `invalid or missing API key`, with
  `WWW-Authenticate: Bearer`. The response does not say which of those happened.

`HTTPBearer(auto_error=False)` is what makes a missing header reach this code instead of
FastAPI's default 403.

### `src/jobqueue/api/jobs.py`
The three endpoints. Each one takes the authenticated tenant and adds `Job.tenant_id ==
tenant.id` to the query.

- `POST /jobs` inserts a job for that tenant and returns 201. The client cannot choose the
  tenant, the status, or the attempt count.
- `GET /jobs/{id}` loads the job by id **and** tenant. If the id belongs to someone else, the
  result is the same 404 as an id that does not exist. A 403 would confirm that the job exists.
- `GET /jobs` lists that tenant's jobs, newest first, with optional `status`, `limit` (1 to
  100, default 50) and `offset`. The M1 index on `(tenant_id, created_at)` serves this query.

The handlers are plain `def`, not `async def`. SQLAlchemy's psycopg calls block, and FastAPI
runs a plain `def` handler in a thread pool, so one slow query does not stall the event loop.

### `src/jobqueue/api/app.py`
`create_app` builds the FastAPI app and stores the session factory on `app.state`. Tests pass
a factory bound to the test database; a normal run builds one from `DATABASE_URL`.
`jobqueue-api` runs uvicorn. `JOBQUEUE_HOST` defaults to `127.0.0.1`; the Docker image sets
`0.0.0.0` so the published port works.

### `src/jobqueue/api/create_tenant.py`
`jobqueue-create-tenant --name acme` inserts a tenant and one API key, then prints the tenant
id and the plaintext key. The key is printed to stdout once. A note on stderr says it cannot
be shown again. There is no HTTP endpoint that creates tenants: that would be an unauthenticated
way to mint keys, and M2 has no admin identity to protect it.

### `alembic/versions/0002_tenants_and_api_keys.py`
Creates `tenants` and `api_keys`, then adds `fk_jobs_tenant_id`. Before adding the foreign key
it checks for jobs whose `tenant_id` matches no tenant, and raises rather than deleting them.
A database that only ever ran these migrations has no such rows. `downgrade` drops the foreign
key and the two new tables, and leaves the M1 `jobs` table in place.

### `Dockerfile`, `.dockerignore`, `docker-compose.yml`
The image installs the locked dependencies with uv, copies the app, and runs as a non-root
user. On start it runs `alembic upgrade head` and then `jobqueue-api`, so a fresh
`docker compose up --build` serves the current schema. Compose starts the API only after
Postgres reports healthy. Redis is still unused; M4 uses it for rate limiting.

### Tests
- `tests/test_auth.py`: generated keys are unique and prefixed; the hash is 64 hex characters
  and does not contain the key; a live key resolves to its tenant; an unknown key, a key
  without the prefix, and a revoked key do not.
- `tests/test_api.py`: submit, fetch and list; pagination and status filter; missing and bad
  keys get 401; tenant B gets 404 for tenant A's job, with the same body as a missing id, and
  B's list does not include A's job; the stored value is the hash, not the key; a revoked key
  gets 401; invalid bodies get 422 and create no job.
- `tests/test_jobs_db.py` now creates a tenant before inserting a job, and checks that a job
  for a nonexistent tenant is rejected by `fk_jobs_tenant_id`.
- `tests/conftest.py` gains a `tenant` fixture. Database tests still run the real migrations.

### `README.md`
Status, how to start the stack, how to create a tenant, and the three endpoints.

---

## 2. Design choices and alternatives

### SHA-256 vs bcrypt or argon2
API keys are 32 random bytes. Guessing one is not a practical attack, so the hash does not
need to be slow. Password hashes are slow on purpose, because people choose weak passwords.
Using bcrypt here would add tens of milliseconds to every request and buy nothing against an
attacker who has to guess a 256-bit secret. SHA-256 is enough to make a stolen database dump
useless: the attacker has hashes, not keys. The hash is looked up directly. A per-key salt
would stop that lookup and force a scan of every key, and salting does not help a secret that
is already unguessable.

### 404 vs 403 for another tenant's job
Returning 403 would tell the caller that the job id exists and belongs to someone else. The
API returns 404 with the same body as a missing id. Combined with random UUID ids, a tenant
cannot probe for another tenant's jobs.

### Tenant comes from the key, never from the request
`JobCreate` forbids extra fields, so a body containing `tenant_id` is rejected. Even if it
were accepted, the handler ignores the body and uses the authenticated tenant. Isolation is
a property of every query, not of the client remembering to send the right id.

### Bearer token vs a custom header
`Authorization: Bearer` is the usual place HTTP clients and proxies already know to put a
secret, and `/docs` can send it. A custom `X-API-Key` header would work too. One scheme is
enough.

### Creating tenants with a command, not an endpoint
An open `POST /tenants` would let anyone mint a key. Protecting it needs an admin credential,
which is a second auth system. For M2 the operator creates a tenant with a command that talks
to the database directly. The key is shown once.

### Storing a prefix as well as the hash
Some systems store the first few characters of the key so a person can tell keys apart in a
list. M2 issues one key per tenant and has no key-management API, so the prefix is not stored.
The `jq_` prefix on the key itself is only so the key is recognizable if it leaks.

### Sync handlers vs async
An async handler that calls synchronous SQLAlchemy blocks the event loop. The choices are
async handlers with an async driver, or sync handlers that FastAPI runs in a thread pool.
Sync handlers keep the database code the same as the rest of the project, and the thread pool
is enough for this service. M7's load test will show whether that holds under load.

---

## 3. What I verified

Run on the cloud development VM used to build M2 (Linux x86_64, Docker 29.1.3, Postgres 16
from Compose, Python 3.12.3):

- `uv run ruff check .` and `uv run ruff format --check .`: clean.
- `uv run pytest` with `TEST_DATABASE_URL` set: 74 passed. Pytest also printed one warning
  from Starlette's test client, that using `httpx` is deprecated in favour of `httpx2`. The
  tests themselves passed.
- `uv run pytest` without `TEST_DATABASE_URL`: 43 passed, 31 skipped.
- `uv run alembic upgrade head` on the development database reached revision `0002`.
- `docker compose up -d --build` started the API. `POST /jobs` with a real key returned 201
  and a `queued` job. The same tenant could fetch it (200). A second tenant got 404 with
  `{"detail":"job not found"}`, and that tenant's list was empty. A request with no key got
  401. `GET /docs` returned 200. The `api_keys` table held 64-character hashes, not the keys.
- `docker compose exec api jobqueue-create-tenant --name readme-check` printed a tenant id
  and a key.

On this VM, traffic between Compose containers was dropped until the legacy iptables
`FORWARD` policy was changed from `DROP` to `ACCEPT`. That is a property of this machine's
firewall, not of the service. The checks above were run after that change.

---

## 4. Likely interview questions

**Q1. Why hash API keys with SHA-256 instead of bcrypt?**
The keys are 32 random bytes, so they are not guessable the way a password is. A slow hash
would tax every request and would not make guessing meaningfully harder. SHA-256 means a
stolen database contains hashes, not keys, and the lookup stays a single indexed query.

**Q2. How do you stop one tenant from reading another's jobs?**
The API key identifies the tenant. Every query includes `tenant_id = <that tenant>`. Fetching
another tenant's job id returns 404, the same as an id that does not exist, so the response
does not confirm the job is real. A test creates two tenants and checks both the fetch and
the list.

**Q3. Why 404 and not 403?**
403 says "this exists, and you may not see it." That leaks the existence of another tenant's
job. 404 says only that this caller has no such job.

**Q4. Where is the plaintext API key stored?**
Nowhere, after creation. `jobqueue-create-tenant` prints it once. The database stores
`sha256(key)`. If the key is lost, the old one can be revoked by setting `revoked_at`, and a
new key issued.

**Q5. What happens if someone sends another tenant's id in the JSON body?**
`JobCreate` rejects unknown fields with 422. The handler would ignore the field anyway: the
tenant id written on the job is the one from the API key.

**Q6. Why is there no endpoint to create a tenant?**
Creating a tenant mints a credential. An open endpoint would let anyone do that. An admin
endpoint needs its own authentication. A local command is enough until there is an operator
identity to protect.

**Q7. Why are the route handlers synchronous?**
The database driver blocks. A synchronous handler runs in FastAPI's thread pool, so a blocked
query does not freeze the event loop. The alternative is an async driver and async sessions,
which would split the database code in two styles.

**Q8. How does a request get from the header to a tenant?**
`get_current_tenant` reads the Bearer token, hashes it, and looks up `api_keys.key_hash`. A
missing, unknown or revoked key becomes the same 401. A live key loads the tenant, and the
route uses that tenant's id.
