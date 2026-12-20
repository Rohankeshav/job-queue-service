# M6 walkthrough: fault injection

This document explains every file added or changed in M6, the alternatives, and the questions
that usually follow.

**What M6 delivers:** a script that kills the worker, and separately restarts Postgres, while
jobs are running, then prints the counts that run produced.

## File by file

### `alembic/versions/0004_fault_injection_tables.py`
Creates `job_handler_starts` and `job_completions`. `job_completions.job_id` is the primary
key. Downgrade drops both tables.

### `src/jobqueue/models.py`
`JobHandlerStart` stores one row each time a worker is about to run a handler.
`JobCompletion` stores the worker that completed the job. A second completion of the same job
cannot be inserted.

### `src/jobqueue/worker.py`
Before the handler runs, the worker inserts a `job_handler_starts` row. On success, it adds
the completion row in the same transaction that marks the job succeeded. The loop catches
errors and keeps polling, so a database restart does not end the process. The finish step
still writes only if this worker owns the lease.

An alternative count would be a log line. A table can be queried after the run, including
after the process that wrote the log has been killed.

### `docker-compose.yml`
The worker reads `JOBQUEUE_LEASE_SECONDS`. The default is 30.

### `scripts/fault_inject.py`
Each scenario submits 12 `sleep` jobs of 4 seconds. When one job is `running`, the script
either kills the worker container and starts it again, or restarts Postgres and waits until
the database accepts connections. It then waits until every job is `succeeded` or `dead` and
prints the counts. It exits nonzero if a job is lost, completed twice, or marked succeeded
without a completion row.

### `docs/results/m6-fault-injection.json`
The counts from the recorded run.

## Design choices

**Count handler starts and completions separately.** A kill during the sleep leaves a start
with no completion. The next claim records another start. The completion primary key is what
makes a second completion row impossible. The script still queries for duplicate completion
rows.

**The worker survives a dropped connection.** Postgres restart closes open connections.
`pool_pre_ping` replaces a dead connection on the next checkout. Without the catch in the
loop, one dropped connection would stop the worker.

## Verified

Run on the cloud VM: 4 vCPU Intel Xeon, 15 GiB RAM, one Compose worker, lease 30 seconds.
Command: `uv run python scripts/fault_inject.py`.

| Scenario | Submitted | Succeeded | Lost | Completed twice | Handler starts | Jobs whose handler started more than once |
|---|---:|---:|---:|---:|---:|---:|
| Kill the worker | 12 | 12 | 0 | 0 | 13 | 1 |
| Restart Postgres | 12 | 12 | 0 | 0 | 12 | 0 |

Both scenarios had 12 completion rows and 0 succeeded jobs without a completion row. A local
test run after the change: ruff clean, 93 passed.

## Interview questions

**Did every handler run exactly once?** No. After the worker was killed, 12 jobs produced 13
handler starts, and one job's handler started twice. Each job was completed once.

**Why can the handler start twice?** The worker was killed while the job was `running`. The
lease stopped being renewed. After it expired, the replacement worker claimed the job and
started the handler again.

**What stops two completions?** The finish step requires this worker to still own the lease,
the completion row uses `job_id` as the primary key, and both writes happen in one
transaction.

**What does the database restart show?** All 12 jobs succeeded, each handler started once,
and no job was completed twice.
