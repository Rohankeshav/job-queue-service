"""Kill a worker, and separately restart Postgres, while jobs are running.

Prints the counts the run actually produced. A job is lost if it is not `succeeded` at the
end. `completed_twice` counts jobs with more than one row in `job_completions`. The primary
key on `job_id` makes a second row impossible; the query still checks.
`succeeded_without_completion` counts jobs marked succeeded with no completion row.

    uv run python scripts/fault_inject.py
"""

import json
import os
import subprocess
import time
import urllib.request

from sqlalchemy import create_engine, text

API = os.environ.get("JOBQUEUE_API", "http://127.0.0.1:8000")
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://jobqueue:jobqueue@localhost:5432/jobqueue"
)
JOBS = 12
SLEEP_SECONDS = 4


def run(command: list[str]) -> None:
    subprocess.run(command, check=True)


def api(method: str, path: str, key: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        API + path,
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def create_key() -> str:
    output = subprocess.check_output(
        ["uv", "run", "jobqueue-create-tenant", "--name", "fault-inject"], text=True
    )
    for line in output.splitlines():
        if line.startswith("api_key:"):
            return line.split()[1]
    raise RuntimeError(output)


def submit(key: str, count: int) -> list[str]:
    ids = []
    for _ in range(count):
        job = api("POST", "/jobs", key, {"kind": "sleep", "payload": {"seconds": SLEEP_SECONDS}})
        ids.append(job["id"])
    return ids


def wait_until_running(engine, job_ids: list[str], timeout: float = 20) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with engine.connect() as connection:
            running = connection.execute(
                text("SELECT count(*) FROM jobs WHERE id = ANY(:ids) AND status = 'running'"),
                {"ids": job_ids},
            ).scalar()
        if running:
            return
        time.sleep(0.2)
    raise RuntimeError("no job started running")


def wait_until_done(engine, job_ids: list[str], timeout: float = 90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with engine.connect() as connection:
            pending = connection.execute(
                text(
                    "SELECT count(*) FROM jobs WHERE id = ANY(:ids) "
                    "AND status NOT IN ('succeeded', 'dead')"
                ),
                {"ids": job_ids},
            ).scalar()
        if pending == 0:
            return
        time.sleep(0.5)
    raise RuntimeError("jobs did not finish")


def counts(engine, job_ids: list[str]) -> dict[str, int]:
    with engine.connect() as connection:
        succeeded = connection.execute(
            text("SELECT count(*) FROM jobs WHERE id = ANY(:ids) AND status = 'succeeded'"),
            {"ids": job_ids},
        ).scalar()
        dead = connection.execute(
            text("SELECT count(*) FROM jobs WHERE id = ANY(:ids) AND status = 'dead'"),
            {"ids": job_ids},
        ).scalar()
        unfinished = connection.execute(
            text(
                "SELECT count(*) FROM jobs WHERE id = ANY(:ids) "
                "AND status NOT IN ('succeeded', 'dead')"
            ),
            {"ids": job_ids},
        ).scalar()
        completions = connection.execute(
            text("SELECT count(*) FROM job_completions WHERE job_id = ANY(:ids)"),
            {"ids": job_ids},
        ).scalar()
        starts = connection.execute(
            text("SELECT count(*) FROM job_handler_starts WHERE job_id = ANY(:ids)"),
            {"ids": job_ids},
        ).scalar()
        rerun = connection.execute(
            text(
                "SELECT count(*) FROM ("
                "  SELECT job_id FROM job_handler_starts WHERE job_id = ANY(:ids) "
                "  GROUP BY job_id HAVING count(*) > 1"
                ") AS repeated"
            ),
            {"ids": job_ids},
        ).scalar()
        completed_twice = connection.execute(
            text(
                "SELECT count(*) FROM ("
                "  SELECT job_id FROM job_completions WHERE job_id = ANY(:ids) "
                "  GROUP BY job_id HAVING count(*) > 1"
                ") AS repeated"
            ),
            {"ids": job_ids},
        ).scalar()
        missing_completion = connection.execute(
            text(
                "SELECT count(*) FROM jobs "
                "LEFT JOIN job_completions ON job_completions.job_id = jobs.id "
                "WHERE jobs.id = ANY(:ids) AND jobs.status = 'succeeded' "
                "AND job_completions.job_id IS NULL"
            ),
            {"ids": job_ids},
        ).scalar()
    return {
        "submitted": len(job_ids),
        "succeeded": succeeded,
        "dead": dead,
        "unfinished": unfinished,
        "completions": completions,
        "handler_starts": starts,
        "jobs_whose_handler_started_more_than_once": rerun,
        "lost": unfinished + dead,
        "completed_twice": completed_twice,
        "succeeded_without_completion": missing_completion,
    }


def scenario_kill_worker(engine, key: str) -> dict[str, int]:
    ids = submit(key, JOBS)
    wait_until_running(engine, ids)
    run(["sudo", "docker", "compose", "kill", "worker"])
    run(["sudo", "docker", "compose", "up", "-d", "worker"])
    wait_until_done(engine, ids)
    return counts(engine, ids)


def scenario_restart_db(engine, key: str) -> dict[str, int]:
    ids = submit(key, JOBS)
    wait_until_running(engine, ids)
    run(["sudo", "docker", "compose", "restart", "db"])
    # The restart drops connections. Wait until Postgres accepts them again.
    deadline = time.time() + 40
    while time.time() < deadline:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            break
        except Exception:
            time.sleep(0.5)
    else:
        raise RuntimeError("database did not come back")
    wait_until_done(engine, ids)
    return counts(engine, ids)


def worker_lease_seconds() -> str:
    return subprocess.check_output(
        ["sudo", "docker", "compose", "exec", "-T", "worker", "printenv", "JOBQUEUE_LEASE_SECONDS"],
        text=True,
    ).strip()


def main() -> None:
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    key = create_key()
    lease_seconds = worker_lease_seconds()
    results = {
        "lease_seconds": int(lease_seconds),
        "jobs_per_scenario": JOBS,
        "sleep_seconds": SLEEP_SECONDS,
        "kill_worker": scenario_kill_worker(engine, key),
        "restart_db": scenario_restart_db(engine, key),
    }
    print(json.dumps(results, indent=2))
    engine.dispose()
    failed = [
        name
        for name in ("kill_worker", "restart_db")
        if results[name]["lost"]
        or results[name]["completed_twice"]
        or results[name]["succeeded_without_completion"]
        or results[name]["succeeded"] != JOBS
    ]
    if failed:
        raise SystemExit(f"fault injection failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
