"""Repeating a submit with the same Idempotency-Key returns the original job."""

from fastapi.testclient import TestClient

from jobqueue.api.app import create_app
from jobqueue.api.create_tenant import create_tenant


def test_same_key_returns_the_same_job(session_factory):
    with session_factory() as session:
        _tenant, key = create_tenant(session, "acme")
    headers = {"Authorization": f"Bearer {key}", "Idempotency-Key": "order-1"}
    app = create_app(session_factory=session_factory)
    with TestClient(app) as client:
        first = client.post("/jobs", headers=headers, json={"kind": "echo", "payload": {"n": 1}})
        second = client.post("/jobs", headers=headers, json={"kind": "echo", "payload": {"n": 2}})
        assert first.status_code == 201
        assert second.status_code == 200
        assert second.json()["id"] == first.json()["id"]
        assert second.json()["payload"] == {"n": 1}
        listed = client.get("/jobs", headers={"Authorization": f"Bearer {key}"})
        assert len(listed.json()["items"]) == 1


def test_same_key_is_independent_per_tenant(session_factory):
    keys = []
    with session_factory() as session:
        for name in ("a", "b"):
            _tenant, key = create_tenant(session, name)
            keys.append(key)
    app = create_app(session_factory=session_factory)
    with TestClient(app) as client:
        ids = []
        for key in keys:
            response = client.post(
                "/jobs",
                headers={"Authorization": f"Bearer {key}", "Idempotency-Key": "shared"},
                json={"kind": "echo"},
            )
            assert response.status_code == 201
            ids.append(response.json()["id"])
        assert ids[0] != ids[1]


def test_blank_idempotency_key_is_rejected(session_factory):
    with session_factory() as session:
        _tenant, key = create_tenant(session, "acme")
    app = create_app(session_factory=session_factory)
    with TestClient(app) as client:
        response = client.post(
            "/jobs",
            headers={"Authorization": f"Bearer {key}", "Idempotency-Key": "   "},
            json={"kind": "echo"},
        )
        assert response.status_code == 422
