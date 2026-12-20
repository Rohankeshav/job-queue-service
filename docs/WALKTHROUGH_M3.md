# M3 walkthrough: workers, retries, leases, idempotency

**What M3 delivers:** a worker process that claims jobs, runs them, retries failures with
exponential backoff and full jitter, and moves a job to `dead` when attempts run out. Two
workers never run the same job at the same time. A job left behind by a dead worker becomes
claimable again when its lease expires. Submitting twice with the same `Idempotency-Key`
returns the original job.

## Files

- `src/jobqueue/backoff.py`: full-jitter delay, `uniform(0, min(cap, base * 2^(attempts-1)))`.
- `src/jobqueue/handlers.py`: `echo`, `sleep`, and `fail`. Unknown kinds raise.
- `src/jobqueue/claim.py`: one SQL statement that selects a due job with
  `FOR UPDATE SKIP LOCKED` and marks it `running` with a lease.
- `src/jobqueue/worker.py`: the loop, a lease heartbeat, and a finish step that writes only
  if this worker still owns the lease.
- `alembic/versions/0003_workers_and_idempotency.py`: `idempotency_key`, `lease_expires_at`,
  `worker_id`, and the indexes those columns need.
- `POST /jobs` accepts `Idempotency-Key`. A repeat returns 200 and the original job.
- Compose gains a one-shot `migrate` service and a `worker` service.

## Design choices

**Postgres row locks, not a separate broker.** The claim is one transaction. `SKIP LOCKED`
lets other workers pass over a row that is already locked, so they do not wait on each other.

**Lease, not an infinite `running` state.** A worker renews `lease_expires_at` while the
handler runs. If the process dies, renewal stops, the lease expires, and another worker
claims the job. Reclaiming does not increment `attempts`, because the attempt was counted on
the first claim.

**Finish only if still the owner.** If the lease expired and someone else took the job, the
original worker's result is discarded. That is what stops a slow worker from completing a job
a second worker has already finished.

**Idempotency is per tenant.** The unique index is `(tenant_id, idempotency_key)` and ignores
null keys. Two tenants may use the same key string. A race between two identical submits hits
the unique index; the loser returns the row the winner inserted.

**At-least-once execution.** If a worker dies after the handler's side effect and before the
success commit, the job runs again. Exactly-once needs the side effect to be idempotent, or
to live in the same database transaction as the status update. M6 measures this with a
handler that records each run.

## Verified

On the cloud VM (4 vCPU, Postgres 16 in Compose):

- ruff clean.
- `pytest` with `TEST_DATABASE_URL`: 86 passed.
- A live Compose worker picked up an `echo` job and it became `succeeded` with the payload
  as the result. A second `POST /jobs` with the same `Idempotency-Key` returned 200 and the
  same job id. The first returned 201.

## Interview questions

**Why `SKIP LOCKED`?** Without it, every worker waits on the same locked row. With it, each
worker takes a different job.

**What if a worker dies mid-job?** The lease stops being renewed. After it expires, another
worker claims the job. The client sees the job stay `running` until then, and then finish.

**Does a retry create a new job?** No. The same row moves `running` to `failed`, `run_at` is
set in the future, and a worker claims it again later. After the last attempt it moves to
`dead`.
