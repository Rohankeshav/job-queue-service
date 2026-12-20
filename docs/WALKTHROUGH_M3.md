# M3 walkthrough: workers, retries, leases, idempotency

This document explains every file added or changed in M3, the alternatives, and the questions
that usually follow.

**What M3 delivers:** a worker that claims jobs with `FOR UPDATE SKIP LOCKED`, retries
failures with exponential backoff and full jitter, and moves a job to `dead` when attempts
run out. A dead worker's job becomes claimable again when its lease expires. A repeated
`Idempotency-Key` returns the original job.

## File by file

### `src/jobqueue/backoff.py`
`retry_delay_seconds` returns `uniform(0, min(60, 1 * 2^(attempts-1)))`. The base is 1 second
and the cap is 60 seconds. Full jitter spreads a burst of retries. A fixed delay would retry
every failed job at the same instant. Equal jitter is another common choice; full jitter is
one random call and is easy to test by passing a seeded `random.Random`.

### `src/jobqueue/handlers.py`
The worker looks up `job.kind`. `echo` returns the payload. `sleep` waits for `seconds`, from
0 to 30. `fail` always raises. An unknown kind raises `UnknownJobKind`, which the worker
records as a failed attempt, so a typo does not leave the job `running`.

### `src/jobqueue/claim.py`
One SQL statement selects the next due job with `FOR UPDATE SKIP LOCKED` and marks it
`running`, with `lease_expires_at` and `worker_id`. A job already locked by another worker is
skipped. The alternative, `FOR UPDATE` without `SKIP LOCKED`, makes every worker wait on the
same row. Redis or a dedicated broker could hold the queue; keeping the queue in Postgres
means the claim and the status change are one transaction.

Reclaiming a job whose lease expired does not increment `attempts`. The attempt was counted
on the first claim. `renew_lease` extends the lease only if this worker still owns the row.

### `src/jobqueue/worker.py`
The loop claims one job, starts a heartbeat thread, runs the handler, and calls `_finish`.
The heartbeat renews the lease about every third of the lease period. The default lease is
30 seconds, overridable with `JOBQUEUE_LEASE_SECONDS`. `_finish` updates the job only if this
worker still owns the lease and the status is still `running`. If another worker already took
the job, the result is discarded.

The alternative to a lease is a visibility timeout inside a broker. The lease keeps recovery
in the same table as the job.

### `src/jobqueue/api/jobs.py`
`POST /jobs` accepts `Idempotency-Key`. If that tenant already has the key, the handler
returns the existing job with status 200. A new job returns 201. If two requests race, the
unique index rejects one insert, and the loser reads the winner's row.

### `alembic/versions/0003_workers_and_idempotency.py`
Adds `idempotency_key`, `lease_expires_at`, and `worker_id`. The unique index on
`(tenant_id, idempotency_key)` ignores null keys. A partial index on `lease_expires_at`
covers `running` jobs.

### `docker-compose.yml` and `Dockerfile`
Compose gains a one-shot `migrate` service and a `worker` service. The API and the worker
wait until migrations finish. The image runs as a non-root user.

### Tests
`tests/test_worker.py` covers claiming, lease recovery, and retries. `tests/test_backoff.py`
checks the delay bounds. `tests/test_idempotency.py` checks that a repeated key returns the
same job.

## Design choices

**Postgres is the broker.** One database holds the job and the lock. The cost is that claim
throughput depends on Postgres, which the M7 load test measures.

**At-least-once execution.** If a worker dies after the handler's side effect and before the
success commit, the job runs again. Exactly-once needs the side effect to be idempotent, or
to commit in the same database transaction as the status update. M6 counts handler starts.

## Verified

On the cloud VM, at the time of M3: ruff clean, 86 tests passed. A live Compose worker
finished an `echo` job. A second `POST /jobs` with the same `Idempotency-Key` returned 200
and the same job id. The first returned 201.

## Interview questions

**Why `SKIP LOCKED`?** Without it, workers wait on one locked row. With it, each worker takes
a different job.

**What if a worker dies mid-job?** Renewal stops. After the lease expires, another worker
claims the job.

**Does a retry create a new job?** No. The same row moves from `running` to `failed`, `run_at`
moves into the future, and a worker claims it again. After the last attempt the row moves to
`dead`.

**Why is idempotency per tenant?** Two tenants may choose the same key string. The unique
index includes `tenant_id`.
