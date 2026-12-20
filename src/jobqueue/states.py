"""The job state machine: which statuses exist and which moves between them are legal.

    queued ──claim──> running ──ok──────────────> succeeded
                       │  ^
          error, tries │  │ claim again once
             left      v  │ run_at has passed
                      failed

    running ──error, no tries left──> dead

- queued:    waiting for its first attempt.
- running:   a worker has claimed it and is executing it.
- succeeded: finished without error. Terminal.
- failed:    the last attempt raised an error and a retry is scheduled for `run_at`.
- dead:      every allowed attempt failed (the dead-letter state). Terminal; a person looks
             at it.

This module is pure Python with no database code, so the rules can be unit-tested on their
own and reused by both the ORM model and, later, the workers.
"""

from enum import StrEnum


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DEAD = "dead"


TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.QUEUED: frozenset({JobStatus.RUNNING}),
    JobStatus.RUNNING: frozenset({JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.DEAD}),
    JobStatus.FAILED: frozenset({JobStatus.RUNNING}),
    JobStatus.SUCCEEDED: frozenset(),
    JobStatus.DEAD: frozenset(),
}

TERMINAL_STATUSES = frozenset(s for s, targets in TRANSITIONS.items() if not targets)
# Statuses a worker may pick up (once `run_at` has passed).
CLAIMABLE_STATUSES = frozenset({JobStatus.QUEUED, JobStatus.FAILED})


class InvalidTransition(Exception):
    def __init__(self, current: JobStatus, target: JobStatus) -> None:
        super().__init__(f"cannot move a job from {current.value!r} to {target.value!r}")
        self.current = current
        self.target = target


def can_transition(current: JobStatus, target: JobStatus) -> bool:
    return target in TRANSITIONS[current]


def check_transition(current: JobStatus, target: JobStatus) -> None:
    if not can_transition(current, target):
        raise InvalidTransition(current, target)
