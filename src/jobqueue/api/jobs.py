"""Submit, fetch and list jobs. Every query is limited to the authenticated tenant."""

import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from jobqueue.api.deps import SessionDep, TenantDep
from jobqueue.api.schemas import MAX_PAGE_SIZE, JobCreate, JobList, JobOut
from jobqueue.models import Job
from jobqueue.states import JobStatus

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.post("", response_model=JobOut, status_code=status.HTTP_201_CREATED)
def submit_job(body: JobCreate, session: SessionDep, tenant: TenantDep) -> JobOut:
    job = Job(
        tenant_id=tenant.id,
        kind=body.kind,
        payload=body.payload,
        max_attempts=body.max_attempts,
    )
    session.add(job)
    session.commit()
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
