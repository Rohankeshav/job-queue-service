"""The rate limiter counts per tenant and rejects the request that crosses the limit."""

import os

import pytest
from fastapi.testclient import TestClient
from redis import Redis

from jobqueue.api.app import create_app
from jobqueue.api.create_tenant import create_tenant
from jobqueue.ratelimit import RateLimitExceeded, check_rate_limit
from jobqueue.settings import Settings


@pytest.fixture
def redis_client():
    url = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
    client = Redis.from_url(url, decode_responses=True)
    try:
        client.ping()
    except Exception:
        pytest.skip("Redis is not available")
    client.flushdb()
    yield client
    client.flushdb()
    client.close()


def test_fixed_window_allows_limit_then_rejects(redis_client):
    tenant = "tenant-1"
    for _ in range(2):
        check_rate_limit(redis_client, tenant, limit=2, window_seconds=60, now=1000)
    with pytest.raises(RateLimitExceeded) as raised:
        check_rate_limit(redis_client, tenant, limit=2, window_seconds=60, now=1000)
    assert raised.value.retry_after >= 1


def test_tenants_have_separate_counters(redis_client):
    check_rate_limit(redis_client, "a", limit=1, window_seconds=60, now=1000)
    check_rate_limit(redis_client, "b", limit=1, window_seconds=60, now=1000)


def test_api_returns_429_after_the_limit(session_factory, redis_client):
    with session_factory() as session:
        _tenant, key = create_tenant(session, "limited")
        _other, other_key = create_tenant(session, "other")
    settings = Settings(rate_limit=2, rate_window_seconds=60)
    app = create_app(settings=settings, session_factory=session_factory, redis=redis_client)
    headers = {"Authorization": f"Bearer {key}"}
    with TestClient(app) as client:
        assert client.get("/jobs", headers=headers).status_code == 200
        assert client.get("/jobs", headers=headers).status_code == 200
        blocked = client.get("/jobs", headers=headers)
        assert blocked.status_code == 429
        assert blocked.headers["retry-after"]
        # A different tenant is unaffected.
        other = client.get("/jobs", headers={"Authorization": f"Bearer {other_key}"})
        assert other.status_code == 200


def test_health_and_ready_do_not_need_a_key(session_factory, redis_client):
    app = create_app(session_factory=session_factory, redis=redis_client)
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json()["database"] == "ok"
        assert ready.json()["redis"] == "ok"
