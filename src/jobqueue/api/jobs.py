"""Submit, fetch and list jobs. Every query is limited to the authenticated tenant."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from jobqueue.api.deps import SessionDep, TenantDep
from jobqueue.api.schemas import MAX_PAGE_SIZE, JobCreate, JobList, JobOut
from jobqueue.models import Job
from jobqueue.states import JobStatus

router = APIRouter(prefix="/jobs", tags=["jobs"])


def _job_for_key(session, tenant_id, idempotency_key: str) -> Job | None:
    return session.scalar(
        select(Job).where(Job.tenant_id == tenant_id, Job.idempotency_key == idempotency_key)
    )


@router.post("", response_model=JobOut, status_code=status.HTTP_201_CREATED)
def submit_job(
    body: JobCreate,
    session: SessionDep,
    tenant: TenantDep,
    response: Response,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JobOut:
    if idempotency_key is not None:
        idempotency_key = idempotency_key.strip()
        if not idempotency_key or len(idempotency_key) > 255:
            raise HTTPException(
                status_code=422,
                detail="Idempotency-Key must be 1 to 255 characters",
            )
        existing = _job_for_key(session, tenant.id, idempotency_key)
        if existing is not None:
            response.status_code = status.HTTP_200_OK
            return JobOut.from_job(existing)

    job = Job(
        tenant_id=tenant.id,
        kind=body.kind,
        payload=body.payload,
        max_attempts=body.max_attempts,
        idempotency_key=idempotency_key,
    )
    session.add(job)
    try:
        session.commit()
    except IntegrityError:
        # Two requests with the same key raced. The unique index kept one row; return it.
        session.rollback()
        existing = _job_for_key(session, tenant.id, idempotency_key) if idempotency_key else None
        if existing is None:
            raise
        response.status_code = status.HTTP_200_OK
        return JobOut.from_job(existing)
    session.refresh(job)
    return JobOut.from_job(job)


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: uuid.UUID, session: SessionDep, tenant: TenantDep) -> JobOut:
    # The tenant filter is part of the lookup. Another tenant's job is indistinguishable
    # from a job that does not exist, so the response does not reveal that it exists.
    job = session.scalar(select(Job).where(Job.id == job_id, Job.tenant_id == tenant.id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="job not found")
    return JobOut.from_job(job)


@router.get("", response_model=JobList)
def list_jobs(
    session: SessionDep,
    tenant: TenantDep,
    job_status: Annotated[JobStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JobList:
    query = select(Job).where(Job.tenant_id == tenant.id)
    if job_status is not None:
        query = query.where(Job.status == job_status.value)
    query = query.order_by(Job.created_at.desc(), Job.id.desc()).limit(limit).offset(offset)
    jobs = session.scalars(query).all()
    return JobList(items=[JobOut.from_job(job) for job in jobs], limit=limit, offset=offset)
