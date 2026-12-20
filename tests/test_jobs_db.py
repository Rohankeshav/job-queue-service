"""The jobs table in real Postgres: defaults, a full round trip, and the CHECK constraints."""

import datetime as dt
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from jobqueue.models import Job
from jobqueue.states import JobStatus

LATER = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)


def test_insert_fills_server_defaults(session_factory, tenant):
    with session_factory() as session:
        job = Job(tenant_id=tenant.id, kind="send_email")
        session.add(job)
        session.commit()
        assert isinstance(job.id, uuid.UUID)
        assert job.status == JobStatus.QUEUED
        assert job.created_at is not None
        assert job.run_at is not None


def test_raw_insert_gets_the_same_defaults(session_factory, tenant):
    """Rows written without the ORM (e.g. by a script) still get valid defaults."""
    with session_factory() as session:
        row = session.execute(
            text(
                "INSERT INTO jobs (tenant_id, kind) VALUES (:tenant, 'x') "
                "RETURNING id, status, attempts, max_attempts, payload"
            ),
            {"tenant": tenant.id},
        ).one()
        session.commit()
    assert row.status == "queued"
    assert (row.attempts, row.max_attempts) == (0, 5)
    assert row.payload == {}


def test_lifecycle_round_trips_through_the_database(session_factory, tenant):
    with session_factory() as session:
        job = Job(tenant_id=tenant.id, kind="resize_image", payload={"w": 100}, max_attempts=2)
        session.add(job)
        session.commit()
        job_id = job.id

    with session_factory() as session:
        job = session.get(Job, job_id)
        job.start()
        job.fail("disk full", retry_at=LATER)
        session.commit()

    with session_factory() as session:
        job = session.get(Job, job_id)
        assert job.status == JobStatus.FAILED
        assert job.run_at == LATER
        job.start()
        job.succeed({"path": "/out.png"})
        session.commit()

    with session_factory() as session:
        job = session.get(Job, job_id)
        assert job.status == JobStatus.SUCCEEDED
        assert job.attempts == 2
        assert job.tenant_id == tenant.id
        assert job.payload == {"w": 100}
        assert job.result == {"path": "/out.png"}
        assert job.last_error is None
        assert job.updated_at >= job.created_at


@pytest.mark.parametrize(
    "column_sql",
    [*(f"status = '{s.value}'" for s in JobStatus), "max_attempts = 1, attempts = 1"],
)
def test_check_constraints_accept_valid_edge_values(session_factory, tenant, column_sql):
    """Catches a constraint drifting stricter than the model (Alembic's compare does not)."""
    with session_factory() as session:
        job = Job(tenant_id=tenant.id, kind="x")
        session.add(job)
        session.commit()
        session.execute(text(f"UPDATE jobs SET {column_sql} WHERE id = :id"), {"id": job.id})
        session.commit()


@pytest.mark.parametrize(
    ("column_sql", "constraint"),
    [
        ("status = 'paused'", "ck_jobs_status"),
        ("max_attempts = 0", "ck_jobs_max_attempts_positive"),
        ("attempts = -1", "ck_jobs_attempts_in_range"),
        ("attempts = max_attempts + 1", "ck_jobs_attempts_in_range"),
    ],
)
def test_check_constraints_reject_bad_rows(session_factory, tenant, column_sql, constraint):
    with session_factory() as session:
        job = Job(tenant_id=tenant.id, kind="x")
        session.add(job)
        session.commit()
        with pytest.raises(IntegrityError, match=constraint):
            session.execute(text(f"UPDATE jobs SET {column_sql} WHERE id = :id"), {"id": job.id})


def test_job_requires_an_existing_tenant(session_factory):
    with session_factory() as session:
        session.add(Job(tenant_id=uuid.uuid4(), kind="x"))
        with pytest.raises(IntegrityError, match="fk_jobs_tenant_id"):
            session.commit()
