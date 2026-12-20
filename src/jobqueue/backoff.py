"""How long to wait before retrying a failed job.

Full jitter: the delay is a random value between 0 and the exponential cap. Spreading retries
out stops a burst of failures from all retrying at the same instant.
"""

import random

BASE_SECONDS = 1.0
CAP_SECONDS = 60.0


def retry_delay_seconds(
    attempts: int,
    *,
    base: float = BASE_SECONDS,
    cap: float = CAP_SECONDS,
    rng: random.Random | None = None,
) -> float:
    """Seconds to wait after `attempts` have been started. `attempts` is at least 1."""
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    ceiling = min(cap, base * (2 ** (attempts - 1)))
    source = rng if rng is not None else random
    return source.uniform(0, ceiling)
