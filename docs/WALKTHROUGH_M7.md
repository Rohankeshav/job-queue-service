# M7 walkthrough: load test

**What M7 delivers:** a Locust run that submits `echo` jobs, plus a script that waits for those
jobs to finish and prints sustained completions per second and latency percentiles.

## Files

- `loadtest/locustfile.py`: each Locust user posts `echo` jobs with no wait between requests.
  The API key comes from `JOBQUEUE_API_KEY`.
- `scripts/load_test.py`: creates a tenant, runs Locust headless, samples how many of that
  tenant's jobs have succeeded, waits until none are unfinished, and prints JSON.
- `docker-compose.yml`: the API reads `JOBQUEUE_RATE_LIMIT`. The default stays 120.
- `docs/results/m7-load-test.json`: the output of the run below.
- `pyproject.toml`: Locust is a dev dependency.

## How the numbers are defined

**Submit latency** is Locust's response time for `POST /jobs`. The percentiles are the ones
Locust writes to its stats CSV: p50, p95, and p99, in milliseconds.

**Sustained completions per second** is the increase in succeeded jobs between the first sample
at or after 10 seconds and the last sample at or before 60 seconds, divided by the time between
those samples. The first 10 seconds are left out so startup is not part of the rate.

**End-to-end latency** is `finished_at - created_at` for every succeeded job of that tenant,
in milliseconds. Postgres `percentile_cont` computes p50, p95, and p99.

## Design choices

**Rate limit off for this run.** The default limit is 120 requests per 60 seconds per tenant.
That cap is a product limit. Leaving it on would measure the cap, not the queue. The run set
`JOBQUEUE_RATE_LIMIT=0`, which turns limiting off. The Compose default is unchanged.

**Open loop.** Eight users submit as fast as the API answers. They do not wait for a job to
finish. If the worker is slower than the submit rate, jobs queue up and end-to-end latency
grows. That is what this run showed.

**Same machine for the load generator and the service.** Locust, the API, the worker, Postgres,
and Redis all ran on the cloud VM. The numbers include that contention.

## Verified

Run on the cloud VM: 4 vCPU Intel Xeon, 15 GiB RAM, Python 3.12.3, Docker 29.1.3, Compose
2.40.3, Locust 2.48.0. One API container and one worker. `JOBQUEUE_RATE_LIMIT=0`. Command:
`uv run python scripts/load_test.py`.

| Measure | Value |
|---|---|
| Locust users | 8 |
| Run time | 60 s |
| `POST /jobs` requests | 12558 |
| Failures | 0 |
| Submit rate | 209.83477725021297 requests/s |
| Submit latency p50 / p95 / p99 | 37 / 49 / 63 ms |
| Jobs stored and succeeded | 12558 |
| Dead or unfinished | 0 |
| Sustained completions | 151.00325301849827 jobs/s |
| Time from start until the queue drained | 76.93752312660217 s |
| End-to-end latency p50 / p95 / p99 | 9068.458999999999 / 16711.73445 / 16751.25747 ms |

The worker completed jobs more slowly than Locust submitted them, so the backlog grew during
the 60 seconds and drained afterward. End-to-end latency is mostly that wait. Submit latency
stayed under 63 ms at p99.

An earlier run without a Locust stop timeout stored 11223 jobs while Locust counted 11218
requests. The recorded run waits up to 10 seconds for in-flight requests, and the job count
matched the request count.

## Interview questions

**What does 151 jobs/s measure?** Completions by the single worker after the first 10 seconds
of the run, while eight clients were still submitting.

**Why is end-to-end latency about 9 seconds at p50?** The API accepted jobs faster than one
worker finished them. A job's `finished_at - created_at` includes the time it spent queued.

**Why turn the rate limit off?** With the default 120 requests per minute, the test would hit
429 and the completion rate would be the rate limit divided across the window.

**Would more workers raise the completion rate?** This run used one worker. It does not measure
a multi-worker setup.
