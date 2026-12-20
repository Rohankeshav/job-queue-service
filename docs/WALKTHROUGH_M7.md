# M7 walkthrough: load test

This document explains every file added or changed in M7, the alternatives, and the questions
that usually follow.

**What M7 delivers:** a Locust run that submits `echo` jobs, and a script that prints
sustained completions per second and latency percentiles.

## File by file

### `loadtest/locustfile.py`
Each user posts `{"kind":"echo","payload":{}}` with no wait between requests. The API key
comes from `JOBQUEUE_API_KEY`. k6 would be the other tool named in the project brief. Locust
is Python, which matches the rest of the service, and it is what the earlier portfolio
project used.

### `scripts/load_test.py`
Creates a tenant, runs Locust headless with 8 users for 60 seconds, samples succeeded jobs
once a second, and waits until that tenant has no unfinished jobs. It then reads Locust's
stats CSV and asks Postgres for end-to-end percentiles. The recorded run passes
`--stop-timeout 10` so in-flight requests finish before Locust exits.

### `docker-compose.yml`
The API reads `JOBQUEUE_RATE_LIMIT`. The default stays 120. The load test sets the limit to 0
for that run only.

### `pyproject.toml` and `uv.lock`
Locust is a dev dependency. The lockfile pins it and the packages it needs.

### `docs/results/m7-load-test.json`
The JSON printed by the recorded run.

## How the numbers are defined

**Submit latency** is Locust's response time for `POST /jobs`: p50, p95, and p99 in
milliseconds.

**Sustained completions per second** is the increase in succeeded jobs between the first
sample at or after 10 seconds and the last sample at or before 60 seconds, divided by the
time between those samples.

**End-to-end latency** is `finished_at - created_at` for every succeeded job of that tenant.
Postgres `percentile_cont` computes the percentiles.

## Design choices

**Rate limit off for this run.** The default cap is 120 requests per 60 seconds. Leaving it
on would measure the cap. The Compose default is unchanged.

**Open loop.** The users do not wait for a job to finish. If the worker is slower than the
submit rate, jobs queue and end-to-end latency grows.

**Same machine.** Locust and the service ran on the same VM, so the numbers include that
contention. A separate load generator would be the alternative, and this environment did not
have one.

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

An earlier run without the stop timeout stored 11223 jobs while Locust counted 11218
requests. The recorded run's job count matched the request count.

## Interview questions

**What does 151.00325301849827 jobs/s measure?** Completions by the single worker after the
first 10 seconds, while eight clients were still submitting.

**Why is end-to-end p50 9068.458999999999 ms?** The API accepted jobs faster than one worker
finished them. The timestamp difference includes queue wait.

**Why turn the rate limit off?** With the default limit, the test would receive 429 responses
and would measure the cap.

**Would more workers raise the completion rate?** This run used one worker. It does not
measure a multi-worker setup.
