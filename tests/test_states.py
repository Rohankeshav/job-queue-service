import itertools

import pytest

from jobqueue.states import (
    CLAIMABLE_STATUSES,
    TERMINAL_STATUSES,
    TRANSITIONS,
    InvalidTransition,
    JobStatus,
    can_transition,
    check_transition,
)

# The whole state machine written out once more, by hand, as the expected answer.
ALLOWED = {
    (JobStatus.QUEUED, JobStatus.RUNNING),
    (JobStatus.RUNNING, JobStatus.SUCCEEDED),
    (JobStatus.RUNNING, JobStatus.FAILED),
    (JobStatus.RUNNING, JobStatus.DEAD),
    (JobStatus.FAILED, JobStatus.RUNNING),
}
ALL_PAIRS = list(itertools.product(JobStatus, repeat=2))


def test_status_values_are_the_five_from_the_spec():
    assert [s.value for s in JobStatus] == ["queued", "running", "succeeded", "failed", "dead"]


def test_every_status_has_an_entry_in_the_transition_table():
    assert set(TRANSITIONS) == set(JobStatus)


@pytest.mark.parametrize(("current", "target"), ALL_PAIRS, ids=lambda s: s.value)
def test_transition_table_matches_the_spec(current, target):
    expected = (current, target) in ALLOWED
    assert can_transition(current, target) is expected
    if expected:
        check_transition(current, target)
    else:
        with pytest.raises(InvalidTransition) as raised:
            check_transition(current, target)
        assert raised.value.current is current
        assert raised.value.target is target
        assert current.value in str(raised.value) and target.value in str(raised.value)


def test_terminal_statuses_are_succeeded_and_dead():
    assert {JobStatus.SUCCEEDED, JobStatus.DEAD} == TERMINAL_STATUSES


def test_claimable_statuses_are_queued_and_failed():
    assert {JobStatus.QUEUED, JobStatus.FAILED} == CLAIMABLE_STATUSES


def test_no_status_can_move_to_itself():
    for status in JobStatus:
        assert not can_transition(status, status)


def test_every_status_is_reachable_from_queued():
    seen, frontier = {JobStatus.QUEUED}, [JobStatus.QUEUED]
    while frontier:
        for target in TRANSITIONS[frontier.pop()]:
            if target not in seen:
                seen.add(target)
                frontier.append(target)
    assert seen == set(JobStatus)
