"""Claim one job for this worker, safely when several workers run at once.

`FOR UPDATE SKIP LOCKED` locks the chosen row and skips rows another worker has already
locked, so two workers never claim the same job. The claim and the status change happen in
one transaction. A job left `running` by a dead worker becomes claimable again once its
lease has expired. Reclaiming does not increment `attempts`: the attempt was already counted
when the job was first claimed.
"""

import datetime as dt

from sqlalchemy import text
from sqlalchemy.orm import Session

from jobqueue.backoff import retry_delay_seconds
from jobqueue.models import Job, utcnow

CLAIM_SQL = text(
    """
    WITH next_job AS (
        SELECT id
        FROM jobs
        WHERE (
            status IN ('queued', 'failed') AND run_at <= now()
        ) OR (
            status = 'running'
            AND lease_expires_at IS NOT NULL
            AND lease_expires_at <= now()
        )
        ORDER BY run_at, created_at
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    UPDATE jobs
    SET
        status = 'running',
        attempts = CASE WHEN jobs.status = 'running' THEN jobs.attempts ELSE jobs.attempts + 1 END,
        started_at = CASE WHEN jobs.status = 'running' THEN jobs.started_at ELSE now() END,
        lease_expires_at = now() + make_interval(secs => :lease_seconds),
        worker_id = :worker_id,
        updated_at = now()
    FROM next_job
    WHERE jobs.id = next_job.id
    RETURNING jobs.id
    """
)

RENEW_SQL = text(
    """
    UPDATE jobs
    SET lease_expires_at = now() + make_interval(secs => :lease_seconds),
        updated_at = now()
    WHERE id = :job_id
      AND worker_id = :worker_id
      AND status = 'running'
    """
)


def claim_job(session: Session, worker_id: str, lease_seconds: float) -> Job | None:
    """Lock and claim one due job, or return None if there is nothing to do."""
    job_id = session.execute(
        CLAIM_SQL, {"worker_id": worker_id, "lease_seconds": lease_seconds}
    ).scalar()
    session.commit()
    if job_id is None:
        return None
    return session.get(Job, job_id)


def renew_lease(session: Session, job_id, worker_id: str, lease_seconds: float) -> bool:
    """Extend the lease if this worker still owns the running job."""
    result = session.execute(
        RENEW_SQL,
        {"job_id": job_id, "worker_id": worker_id, "lease_seconds": lease_seconds},
    )
    session.commit()
    return result.rowcount == 1


def retry_at(attempts: int, now: dt.datetime | None = None) -> dt.datetime:
    now = now or utcnow()
    return now + dt.timedelta(seconds=retry_delay_seconds(attempts))
