"""Workers claim jobs once, retry with a delay, stop at dead, and recover an expired lease."""

import datetime as dt
import threading
import uuid

from sqlalchemy import text

from jobqueue.api.create_tenant import create_tenant
from jobqueue.claim import claim_job
from jobqueue.models import Job, utcnow
from jobqueue.states import JobStatus
from jobqueue.worker import Worker


def _tenant_id(session_factory) -> uuid.UUID:
    with session_factory() as session:
        tenant, _key = create_tenant(session, "worker-tenant")
        return tenant.id


def _add_job(session_factory, tenant_id, **kwargs) -> uuid.UUID:
    with session_factory() as session:
        job = Job(tenant_id=tenant_id, **kwargs)
        session.add(job)
        session.commit()
        return job.id


def _get(session_factory, job_id) -> Job:
    with session_factory() as session:
        job = session.get(Job, job_id)
        session.expunge(job)
        return job


def test_echo_job_succeeds(session_factory):
    tenant_id = _tenant_id(session_factory)
    job_id = _add_job(session_factory, tenant_id, kind="echo", payload={"n": 1})
    worker = Worker(session_factory, worker_id="w1", lease_seconds=5)
    assert worker.run_once() is True
    job = _get(session_factory, job_id)
    assert job.status == JobStatus.SUCCEEDED
    assert job.result == {"n": 1}
    assert job.attempts == 1
    assert job.worker_id is None
    assert job.lease_expires_at is None


def test_failed_job_is_retried_later_then_dies(session_factory):
    tenant_id = _tenant_id(session_factory)
    job_id = _add_job(
        session_factory, tenant_id, kind="fail", payload={"error": "nope"}, max_attempts=2
    )
    worker = Worker(session_factory, worker_id="w1", lease_seconds=5)

    assert worker.run_once() is True
    job = _get(session_factory, job_id)
    assert job.status == JobStatus.FAILED
    assert job.attempts == 1
    assert job.run_at > utcnow()
    assert "nope" in job.last_error

    # Not due yet, so the worker leaves it alone.
    assert worker.run_once() is False

    with session_factory() as session:
        session.execute(
            text("UPDATE jobs SET run_at = now() - interval '1 second' WHERE id = :id"),
            {"id": job_id},
        )
        session.commit()

    assert worker.run_once() is True
    job = _get(session_factory, job_id)
    assert job.status == JobStatus.DEAD
    assert job.attempts == 2
    assert job.finished_at is not None


def test_unknown_kind_fails_the_attempt(session_factory):
    tenant_id = _tenant_id(session_factory)
    job_id = _add_job(session_factory, tenant_id, kind="missing", max_attempts=1)
    Worker(session_factory, worker_id="w1", lease_seconds=5).run_once()
    job = _get(session_factory, job_id)
    assert job.status == JobStatus.DEAD
    assert "unknown job kind" in job.last_error


def test_two_workers_never_claim_the_same_job(session_factory):
    tenant_id = _tenant_id(session_factory)
    job_ids = [
        _add_job(session_factory, tenant_id, kind="echo", payload={"i": i}) for i in range(20)
    ]

    def drain(worker_id: str) -> None:
        worker = Worker(session_factory, worker_id=worker_id, lease_seconds=10)
        while worker.run_once():
            pass

    threads = [threading.Thread(target=drain, args=(f"w{i}",)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    with session_factory() as session:
        jobs = [session.get(Job, job_id) for job_id in job_ids]
        assert all(job.status == JobStatus.SUCCEEDED for job in jobs)
        assert all(job.attempts == 1 for job in jobs)
        assert {job.result["i"] for job in jobs} == set(range(20))


def test_expired_lease_can_be_reclaimed_without_a_second_attempt(session_factory):
    tenant_id = _tenant_id(session_factory)
    job_id = _add_job(session_factory, tenant_id, kind="echo", payload={"ok": True})
    with session_factory() as session:
        claimed = claim_job(session, "dead-worker", lease_seconds=30)
        assert claimed is not None and claimed.id == job_id
        session.execute(
            text("UPDATE jobs SET lease_expires_at = now() - interval '1 second' WHERE id = :id"),
            {"id": job_id},
        )
        session.commit()

    worker = Worker(session_factory, worker_id="live-worker", lease_seconds=5)
    assert worker.run_once() is True
    job = _get(session_factory, job_id)
    assert job.status == JobStatus.SUCCEEDED
    assert job.attempts == 1
    assert job.result == {"ok": True}


def test_worker_does_not_finish_a_job_it_no_longer_owns(session_factory):
    tenant_id = _tenant_id(session_factory)
    job_id = _add_job(session_factory, tenant_id, kind="echo", payload={"ok": True})
    with session_factory() as session:
        claim_job(session, "original", lease_seconds=30)

    worker = Worker(session_factory, worker_id="original", lease_seconds=5)
    with session_factory() as session:
        session.execute(
            text("UPDATE jobs SET worker_id = 'someone-else' WHERE id = :id"),
            {"id": job_id},
        )
        session.commit()

    worker._finish(job_id, {"ok": True}, None)
    job = _get(session_factory, job_id)
    assert job.status == JobStatus.RUNNING
    assert job.worker_id == "someone-else"
    assert job.result is None


def test_job_is_not_claimed_before_run_at(session_factory):
    tenant_id = _tenant_id(session_factory)
    future = utcnow() + dt.timedelta(hours=1)
    _add_job(session_factory, tenant_id, kind="echo", run_at=future)
    with session_factory() as session:
        assert claim_job(session, "w1", lease_seconds=5) is None
