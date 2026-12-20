# Interview prep

A one-page summary for resumes and interviews. The longer questions are at the end of each
`WALKTHROUGH_Mx.md`. Every number below comes from a committed result in this repository.

## Resume bullets

Pick 3 or 4.

- Built a multi-tenant job queue in Python with FastAPI, Postgres, and Redis. Workers claim
  jobs with `FOR UPDATE SKIP LOCKED`, retry with exponential backoff and full jitter, and
  store API keys only as SHA-256 hashes.
- Killed the worker during a run of 12 jobs: 12 succeeded, 0 lost, 0 completed twice. The
  handler started 13 times, and 1 job's handler started more than once.
- Restarted Postgres during a separate run of 12 jobs: 12 succeeded, 0 lost, 0 completed
  twice, and each handler started once.
- Load-tested with 8 Locust users for 60 seconds on a 4 vCPU VM that also ran the service:
  12558 submissions, 0 failures, submit latency p50 / p95 / p99 of 37 / 49 / 63 ms, and
  151.00325301849827 completions per second. End-to-end latency p50 / p95 / p99 was
  9068.458999999999 / 16711.73445 / 16751.25747 ms.
- Ran 93 tests in GitHub Actions against Postgres 16 and Redis 7. Local coverage of the
  `jobqueue` package was 88% (520 statements, 56 missed, branch coverage on).

## The 60-second story

"I built a job queue where the job row in Postgres is the queue. A client submits a job with
an API key. The server stores only the hash of that key, and every read is limited to that
tenant.

A worker claims one job with `FOR UPDATE SKIP LOCKED` and renews a lease while the handler
runs. If the worker dies, the lease expires and another worker picks the job up. A failed
job waits with exponential backoff and full jitter, and moves to `dead` when attempts run
out.

I checked that with a fault test. After I killed the worker, all 12 jobs succeeded and none
was completed twice. One handler started twice, which is the at-least-once recovery path.
Restarting Postgres also left 12 jobs succeeded and 0 completed twice.

The load test used 8 Locust users on the same 4 vCPU machine as the service. Submits stayed
at 63 ms at p99. The single worker completed 151.00325301849827 jobs per second, slower than
the submit rate, so end-to-end p50 was 9068.458999999999 ms. That wait is queue time."

## Questions to be ready for

| Question | Short answer | Details |
|---|---|---|
| How do two workers avoid the same job? | One claim transaction uses `FOR UPDATE SKIP LOCKED`. | M3 |
| What if a worker dies? | The lease expires and another worker claims the job. In the kill run, 12 of 12 jobs succeeded. | M3, M6 |
| Can a job run twice? | The handler can start twice. The kill run had 13 starts for 12 jobs. Completion is stored once. | M6 |
| How is a duplicate submit handled? | `Idempotency-Key` is unique per tenant. A repeat returns the original job. | M3 |
| How are API keys stored? | Only SHA-256. The key is shown once, at creation. | M2 |
| Can one tenant read another's job? | The query filters on the tenant from the key. The response is 404. | M2 |
| Why Redis for rate limits? | `INCR` is atomic across API processes, and the counter expires. Default is 120 requests per 60 seconds. | M4 |
| What did the load test show? | Submit p99 was 63 ms. One worker completed 151.00325301849827 jobs/s, and end-to-end p99 was 16751.25747 ms. | M7 |
| Why turn the rate limit off for the load test? | The default cap would have been the limit the test measured. | M7 |
| What would you do next? | Measure more than one worker, and make a handler's side effect idempotent if it must not run twice. | M6, M7 |

## Honest limitations

- The fault run and the load test each used one worker.
- After the worker kill, one job's handler started twice. The service does not promise that a
  handler runs only once.
- The load test shared a 4 vCPU VM with the service, and it turned the per-tenant rate limit
  off.
- End-to-end latency in that run includes queue wait. It is not the handler's own runtime.
- Coverage is a report. The suite leaves process entry points and the lease heartbeat mostly
  untested: 88%, 520 statements, 56 missed.
