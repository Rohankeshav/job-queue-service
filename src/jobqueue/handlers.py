"""Job handlers. A worker looks up `job.kind` here and calls the function with the payload.

Handlers must return a JSON object, which is stored as the job result. Raising marks the
attempt as failed. An unknown kind raises `UnknownJobKind`, which the worker treats as a
failed attempt too, so a typo does not leave the job stuck in `running`.
"""

import time
from collections.abc import Callable
from typing import Any

Handler = Callable[[dict[str, Any]], dict[str, Any]]


class UnknownJobKind(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(f"unknown job kind {kind!r}")
        self.kind = kind


def echo(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the payload unchanged. Useful for checking the queue end to end."""
    return dict(payload)


def sleep(payload: dict[str, Any]) -> dict[str, Any]:
    """Sleep for `seconds`, then return the payload. Used by the fault-injection test."""
    seconds = float(payload.get("seconds", 0))
    if seconds < 0 or seconds > 30:
        raise ValueError("seconds must be between 0 and 30")
    time.sleep(seconds)
    return {"slept": seconds}


def fail(payload: dict[str, Any]) -> dict[str, Any]:
    """Always raise. Used to exercise retries and the dead-letter state."""
    raise RuntimeError(str(payload.get("error", "job failed")))


HANDLERS: dict[str, Handler] = {
    "echo": echo,
    "sleep": sleep,
    "fail": fail,
}


def run_handler(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    handler = HANDLERS.get(kind)
    if handler is None:
        raise UnknownJobKind(kind)
    result = handler(payload)
    if not isinstance(result, dict):
        raise TypeError(f"handler {kind!r} must return a dict")
    return result
