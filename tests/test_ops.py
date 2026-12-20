"""Health failure paths, log formatting, and handler validation."""

import logging

from fastapi.testclient import TestClient
from redis.exceptions import RedisError

from jobqueue.api.app import create_app
from jobqueue.handlers import sleep
from jobqueue.log import JsonFormatter


class BrokenRedis:
    def ping(self):
        raise RedisError("down")

    def incr(self, key):
        raise RedisError("down")

    def expire(self, key, seconds):
        raise RedisError("down")


def test_ready_is_503_when_redis_is_down(session_factory):
    app = create_app(session_factory=session_factory, redis=BrokenRedis())
    with TestClient(app) as client:
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json()["redis"] == "error"
        assert response.json()["database"] == "ok"


def test_json_formatter_includes_extra_fields():
    record = logging.LogRecord("jobqueue", logging.INFO, __file__, 1, "request", (), None)
    record.fields = {"path": "/health", "status": 200}
    line = JsonFormatter().format(record)
    assert '"path": "/health"' in line
    assert '"status": 200' in line
    assert '"message": "request"' in line


def test_sleep_rejects_out_of_range_seconds():
    import pytest

    with pytest.raises(ValueError):
        sleep({"seconds": 31})
