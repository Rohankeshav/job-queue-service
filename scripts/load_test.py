"""Run the Locust submit load, then measure how fast workers finished those jobs.

Prints JSON. Latency percentiles are in milliseconds.

    uv run python scripts/load_test.py
"""

import csv
import json
import os
import subprocess
import time

from sqlalchemy import create_engine, text

API = os.environ.get("JOBQUEUE_API", "http://127.0.0.1:8000")
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://jobqueue:jobqueue@localhost:5432/jobqueue"
)
USERS = 8
SPAWN_RATE = 8
DURATION_SECONDS = 60
WARMUP_SECONDS = 10
CSV_PREFIX = "/tmp/jobqueue-load"


def create_key() -> tuple[str, str]:
    output = subprocess.check_output(
        ["uv", "run", "jobqueue-create-tenant", "--name", "load-test"], text=True
    )
    tenant_id = None
    api_key = None
    for line in output.splitlines():
        if line.startswith("tenant_id:"):
            tenant_id = line.split()[1]
        if line.startswith("api_key:"):
            api_key = line.split()[1]
    if tenant_id is None or api_key is None:
        raise RuntimeError(output)
    return tenant_id, api_key


def locust_percentiles() -> dict[str, float]:
    with open(f"{CSV_PREFIX}_stats.csv", newline="") as handle:
        rows = list(csv.DictReader(handle))
    row = next(item for item in rows if item["Name"] == "POST /jobs")
    return {
        "requests": int(row["Request Count"]),
        "failures": int(row["Failure Count"]),
        "requests_per_second": float(row["Requests/s"]),
        "p50_ms": float(row["50%"]),
        "p95_ms": float(row["95%"]),
        "p99_ms": float(row["99%"]),
    }


def percentile(connection, tenant_id: str, fraction: float) -> float:
    value = connection.execute(
        text(
            """
            SELECT percentile_cont(:fraction) WITHIN GROUP (
                ORDER BY extract(epoch FROM (finished_at - created_at)) * 1000
            )
            FROM jobs
            WHERE tenant_id = :tenant_id AND status = 'succeeded'
            """
        ),
        {"fraction": fraction, "tenant_id": tenant_id},
    ).scalar()
    return float(value)


def counts(connection, tenant_id: str) -> dict[str, int]:
    row = connection.execute(
        text(
            """
            SELECT
                count(*) AS submitted,
                count(*) FILTER (WHERE status = 'succeeded') AS succeeded,
                count(*) FILTER (WHERE status = 'dead') AS dead,
                count(*) FILTER (WHERE status NOT IN ('succeeded', 'dead')) AS unfinished
            FROM jobs
            WHERE tenant_id = :tenant_id
            """
        ),
        {"tenant_id": tenant_id},
    ).one()
    return {
        "submitted": row.submitted,
        "succeeded": row.succeeded,
        "dead": row.dead,
        "unfinished": row.unfinished,
    }


def main() -> None:
    tenant_id, api_key = create_key()
    env = os.environ.copy()
    env["JOBQUEUE_API_KEY"] = api_key
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)

    started = time.time()
    locust = subprocess.Popen(
        [
            "uv",
            "run",
            "locust",
            "-f",
            "loadtest/locustfile.py",
            "--headless",
            "-u",
            str(USERS),
            "-r",
            str(SPAWN_RATE),
            "-t",
            f"{DURATION_SECONDS}s",
            # Let in-flight POSTs finish so Locust's request count can match the jobs stored.
            "--stop-timeout",
            "10",
            "--host",
            API,
            "--csv",
            CSV_PREFIX,
            "--only-summary",
        ],
        env=env,
    )
    samples = []
    while locust.poll() is None:
        time.sleep(1)
        with engine.connect() as connection:
            samples.append((time.time() - started, counts(connection, tenant_id)["succeeded"]))
    if locust.returncode != 0:
        raise SystemExit(f"locust exited {locust.returncode}")

    deadline = time.time() + 180
    while time.time() < deadline:
        with engine.connect() as connection:
            current = counts(connection, tenant_id)
        if current["unfinished"] == 0 and current["submitted"] > 0:
            break
        time.sleep(0.5)
    else:
        raise SystemExit("jobs did not finish")
    finished = time.time()

    # Sustained completion rate uses samples after warmup and before Locust stopped.
    window = [sample for sample in samples if WARMUP_SECONDS <= sample[0] <= DURATION_SECONDS]
    if len(window) < 2:
        raise SystemExit("not enough completion samples")
    sustained = (window[-1][1] - window[0][1]) / (window[-1][0] - window[0][0])

    with engine.connect() as connection:
        final = counts(connection, tenant_id)
        end_to_end = {
            "p50_ms": percentile(connection, tenant_id, 0.50),
            "p95_ms": percentile(connection, tenant_id, 0.95),
            "p99_ms": percentile(connection, tenant_id, 0.99),
        }
    engine.dispose()
    submit = locust_percentiles()

    print(
        json.dumps(
            {
                "users": USERS,
                "duration_seconds": DURATION_SECONDS,
                "warmup_seconds": WARMUP_SECONDS,
                "wall_seconds": finished - started,
                "submit": submit,
                "jobs": final,
                "jobs_minus_locust_requests": final["submitted"] - submit["requests"],
                "sustained_completions_per_second": sustained,
                "end_to_end_ms": end_to_end,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
