import random

import pytest

from jobqueue.backoff import retry_delay_seconds


def test_delay_stays_within_the_exponential_ceiling():
    rng = random.Random(0)
    for attempts, ceiling in ((1, 1.0), (2, 2.0), (3, 4.0), (10, 60.0)):
        delay = retry_delay_seconds(attempts, rng=rng)
        assert 0 <= delay <= ceiling


def test_attempts_must_be_positive():
    with pytest.raises(ValueError):
        retry_delay_seconds(0)
