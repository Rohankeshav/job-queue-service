"""The `jobs` table and the methods that move a job through its state machine.

Every status change goes through `start`, `succeed` or `fail`, which call
`states.check_transition` first, so the Python side can never write an illegal move. The
database enforces what it can on its own as well (CHECK constraints below), so a buggy
script or a manual UPDATE cannot store an unknown status or a negative attempt count either.
"""

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from jobqueue.db import Base
from jobqueue.states import CLAIMABLE_STATUSES, JobStatus, check_transition

DEFAULT_MAX_ATTEMPTS = 5


def _sql_list(values) -> str:
    """('a', 'b') -> "'a', 'b'" for use inside a SQL IN (...)."""
    return ", ".join(f"'{v}'" for v in sorted(values))


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class Tenant(Base):
    """A customer of the service. Every job and every API key belongs to exactly one tenant."""

    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ApiKey(Base):
    """One API key. Only the SHA-256 hash is stored; the key itself is shown once, at creation."""

    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", name="fk_api_keys_tenant_id")
    )
    key_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Set to revoke the key. A revoked key authenticates as no one.
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("key_hash", name="uq_api_keys_key_hash"),
        Index("ix_api_keys_tenant_id", "tenant_id"),
    )


class JobHandlerStart(Base):
    """One row each time a worker starts a handler. Used by the fault-injection test."""

    __tablename__ = "job_handler_starts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jobs.id"))
    started_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (Index("ix_job_handler_starts_job_id", "job_id"),)


class JobCompletion(Base):
    """Written in the same transaction that marks a job succeeded. job_id is the primary key,
    so a second completion of the same job cannot be stored."""

    __tablename__ = "job_completions"

    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id"), primary_key=True
    )
    worker_id: Mapped[str] = mapped_column(String(100))
    completed_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    # Which tenant owns the job. Every read and write filters on this column.
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", name="fk_jobs_tenant_id")
    )
    # What to run, e.g. "send_email". Workers look up a handler by this name.
    kind: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(String(16), server_default=JobStatus.QUEUED.value)
    # Attempts started so far, including the one running now.
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, server_default=str(DEFAULT_MAX_ATTEMPTS))
    # Earliest time a worker may pick the job up. Set in the future to schedule a retry.
    run_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # Optional client key. A second submit with the same key returns the first job.
    idempotency_key: Mapped[str | None] = mapped_column(String(255))
    # While the job is running, the worker must renew this before it passes. If the worker
    # dies, the lease expires and another worker may claim the job again.
    lease_expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(100))

    __table_args__ = (
        CheckConstraint(f"status IN ({_sql_list(JobStatus)})", name="ck_jobs_status"),
        CheckConstraint("max_attempts >= 1", name="ck_jobs_max_attempts_positive"),
        CheckConstraint(
            "attempts >= 0 AND attempts <= max_attempts", name="ck_jobs_attempts_in_range"
        ),
        # Listing a tenant's jobs, newest first (M2).
        Index("ix_jobs_tenant_id_created_at", "tenant_id", "created_at"),
        # Workers looking for the next job to run (M3). Partial: finished jobs pile up over
        # time but never appear in this index, so it stays small.
        Index(
            "ix_jobs_claimable_run_at",
            "run_at",
            postgresql_where=text(f"status IN ({_sql_list(CLAIMABLE_STATUSES)})"),
        ),
        # One job per tenant per idempotency key. Null keys are excluded, so jobs submitted
        # without a key are not forced to be unique.
        Index(
            "uq_jobs_tenant_idempotency_key",
            "tenant_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_jobs_expired_lease",
            "lease_expires_at",
            postgresql_where=text("status = 'running'"),
        ),
    )

    def __init__(self, **kwargs: Any) -> None:
        # Column server defaults only exist after the INSERT. Setting the same values here
        # means a new Job is valid in Python straight away, before it is ever saved.
        kwargs.setdefault("status", JobStatus.QUEUED.value)
        kwargs.setdefault("attempts", 0)
        kwargs.setdefault("max_attempts", DEFAULT_MAX_ATTEMPTS)
        kwargs.setdefault("payload", {})
        super().__init__(**kwargs)

    def _move_to(self, target: JobStatus) -> None:
        check_transition(JobStatus(self.status), target)
        self.status = target.value

    def start(self) -> None:
        """A worker has claimed the job and is about to run it."""
        self._move_to(JobStatus.RUNNING)
        self.attempts += 1
        self.started_at = utcnow()

    def succeed(self, result: dict[str, Any] | None = None) -> None:
        self._move_to(JobStatus.SUCCEEDED)
        self.result = result
        self.last_error = None
        self.finished_at = utcnow()

    def fail(self, error: str, retry_at: dt.datetime) -> None:
        """Record a failed attempt: schedule a retry at `retry_at`, or go dead if none are left.

        The caller picks `retry_at` (M3 computes it with exponential backoff and jitter);
        it is ignored when the job goes dead.
        """
        if self.attempts >= self.max_attempts:
            self._move_to(JobStatus.DEAD)
            self.finished_at = utcnow()
        else:
            self._move_to(JobStatus.FAILED)
            self.run_at = retry_at
        self.last_error = error
