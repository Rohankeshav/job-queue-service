# M6 walkthrough: fault injection

**What M6 delivers:** a script that kills the worker, and separately restarts Postgres, while
jobs are running, then prints the counts that run produced. The committed run lost no job and
completed no job twice. One job's handler started twice after the worker was killed.

## Files

- `alembic/versions/0004_fault_injection_tables.py`: `job_handler_starts` and `job_completions`.
- `src/jobqueue/models.py`: the two tables. `job_completions.job_id` is the primary key, so a
  second completion row for the same job cannot be stored.
- `src/jobqueue/worker.py`: records a handler start before the handler runs, and writes the
  completion row in the same transaction that marks the job succeeded. The worker loop catches
  errors and keeps polling, so a database restart does not stop the process.
- `docker-compose.yml`: the worker reads `JOBQUEUE_LEASE_SECONDS` (default 30).
- `scripts/fault_inject.py`: submits the jobs, injects each fault, and prints the counts.
- `docs/results/m6-fault-injection.json`: the counts from the run below.

## What the script does

Each scenario submits 12 `sleep` jobs of 4 seconds. When at least one job is `running`, the
script either sends `SIGKILL` to the worker and starts it again, or restarts the Postgres
container and waits until the database accepts connections. It then waits until every job is
`succeeded` or `dead`.

A job is lost if it is not `succeeded` at the end. `completed_twice` counts jobs with more than
one completion row. `handler_starts` counts how many times a worker began a handler. A start is
recorded before the handler runs, so a kill during the sleep leaves a start with no completion,
and the next claim records another start.

## Design choices

**At-least-once handler execution, exactly-once completion.** The lease means a job whose worker
dies becomes claimable again, so the handler can run again. That is the recovery path. The
completion row and the status update commit together, and the primary key rejects a second
completion. The finish step also writes only if this worker still owns the lease.

**Count what happened.** The script does not assert that every handler ran once. It prints the
start count and the number of jobs whose handler started more than once, because that number
can be greater than zero after a kill.

**The worker survives a dropped connection.** Postgres restart closes open connections. The
loop logs the error and polls again. `pool_pre_ping` replaces the dead connection on the next
checkout.

## Verified

Run on the cloud VM: 4 vCPU Intel Xeon, 15 GiB RAM, one Compose worker, lease 30 seconds,
Postgres 16 and Redis 7. Command: `uv run python scripts/fault_inject.py`.

| Scenario | Submitted | Succeeded | Lost | Completed twice | Handler starts | Jobs whose handler started more than once |
|---|---:|---:|---:|---:|---:|---:|
| Kill the worker | 12 | 12 | 0 | 0 | 13 | 1 |
| Restart Postgres | 12 | 12 | 0 | 0 | 12 | 0 |

Both scenarios also had 12 completion rows and 0 succeeded jobs without a completion row. A
previous run of the same script, before the completion check was written as a query, produced
the same counts.

Local checks after the change: ruff clean, 93 tests passed, coverage 88% (520 statements, 56
missed, branch coverage on).

## Interview questions

**Did every handler run exactly once?** No. After the worker was killed, 12 jobs produced 13
handler starts, and one job's handler started twice. The job was still completed once.

**Why can the handler start twice?** The worker was killed while the job was `running`. The
lease stopped being renewed. After it expired, the replacement worker claimed the job and
started the handler again.

**What stops two completions?** The finish step requires this worker to still own the lease,
the completion row uses `job_id` as the primary key, and both writes happen in one transaction.

**What does the database restart show?** All 12 jobs succeeded, each handler started once, and
no job was completed twice. The worker kept running after the connections dropped.
