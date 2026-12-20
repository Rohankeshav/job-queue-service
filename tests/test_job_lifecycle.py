"""The Job model's state-machine methods, in plain Python (no database needed)."""

import datetime as dt
import uuid

import pytest

from jobqueue.models import DEFAULT_MAX_ATTEMPTS, Job
from jobqueue.states import InvalidTransition, JobStatus

LATER = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)


def new_job(**overrides) -> Job:
    return Job(tenant_id=uuid.uuid4(), kind="send_email", **overrides)


def test_new_job_defaults():
    job = new_job()
    assert job.status == JobStatus.QUEUED
    assert job.attempts == 0
    assert job.max_attempts == DEFAULT_MAX_ATTEMPTS
    assert job.payload == {}
    assert job.result is None and job.last_error is None
    assert job.started_at is None and job.finished_at is None


def test_happy_path():
    job = new_job(payload={"to": "a@example.com"})
    job.start()
    assert job.status == JobStatus.RUNNING
    assert job.attempts == 1
    assert job.started_at is not None

    job.succeed({"message_id": "m-1"})
    assert job.status == JobStatus.SUCCEEDED
    assert job.result == {"message_id": "m-1"}
    assert job.finished_at is not None
    assert job.finished_at >= job.started_at


def test_failure_with_tries_left_schedules_a_retry():
    job = new_job(max_attempts=3)
    job.start()
    job.fail("timeout", retry_at=LATER)
    assert job.status == JobStatus.FAILED
    assert job.run_at == LATER
    assert job.last_error == "timeout"
    assert job.finished_at is None


def test_retry_then_success_clears_the_error():
    job = new_job(max_attempts=3)
    job.start()
    job.fail("timeout", retry_at=LATER)
    job.start()
    assert job.attempts == 2
    job.succeed()
    assert job.status == JobStatus.SUCCEEDED
    assert job.last_error is None


def test_goes_dead_after_max_attempts():
    job = new_job(max_attempts=2)
    job.start()
    job.fail("boom 1", retry_at=LATER)
    job.start()
    job.fail("boom 2", retry_at=LATER)
    assert job.status == JobStatus.DEAD
    assert job.attempts == 2
    assert job.last_error == "boom 2"
    assert job.finished_at is not None


def test_single_attempt_job_goes_straight_to_dead():
    job = new_job(max_attempts=1)
    job.start()
    job.fail("boom", retry_at=LATER)
    assert job.status == JobStatus.DEAD


def test_cannot_finish_a_job_that_was_never_started():
    job = new_job()
    with pytest.raises(InvalidTransition):
        job.succeed()
    with pytest.raises(InvalidTransition):
        job.fail("boom", retry_at=LATER)
    assert job.status == JobStatus.QUEUED
    assert job.last_error is None


@pytest.mark.parametrize("finish", ["succeed", "dead"])
def test_terminal_jobs_cannot_be_restarted(finish):
    job = new_job(max_attempts=1)
    job.start()
    if finish == "succeed":
        job.succeed()
    else:
        job.fail("boom", retry_at=LATER)
    with pytest.raises(InvalidTransition):
        job.start()
    assert job.attempts == 1


def test_cannot_start_a_running_job_twice():
    job = new_job()
    job.start()
    with pytest.raises(InvalidTransition):
        job.start()
    assert job.attempts == 1
