"""The JSON shapes the API accepts and returns. FastAPI uses them for validation and /docs."""

import datetime as dt
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from jobqueue.models import DEFAULT_MAX_ATTEMPTS, Job
from jobqueue.states import JobStatus

# A ceiling so one client cannot ask the service to retry a job forever.
MAX_ATTEMPTS_LIMIT = 20
MAX_PAGE_SIZE = 100


class JobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=100, description="Which handler runs the job")
    payload: dict[str, Any] = Field(default_factory=dict)
    max_attempts: int = Field(default=DEFAULT_MAX_ATTEMPTS, ge=1, le=MAX_ATTEMPTS_LIMIT)


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    status: JobStatus
    attempts: int
    max_attempts: int
    run_at: dt.datetime
    result: dict[str, Any] | None
    last_error: str | None
    created_at: dt.datetime
    updated_at: dt.datetime
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    idempotency_key: str | None

    @classmethod
    def from_job(cls, job: Job) -> "JobOut":
        return cls.model_validate(job)


class JobList(BaseModel):
    items: list[JobOut]
    limit: int
    offset: int
