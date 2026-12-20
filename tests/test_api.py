"""The job API: submit, fetch, list, authentication, and tenant isolation."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from jobqueue.api.app import create_app
from jobqueue.api.create_tenant import create_tenant
from jobqueue.auth import hash_api_key


@pytest.fixture
def client(session_factory):
    app = create_app(session_factory=session_factory)
    with TestClient(app) as test_client:
        yield test_client


def make_tenant(session_factory, name: str) -> tuple[str, dict[str, str]]:
    with session_factory() as session:
        _tenant, key = create_tenant(session, name)
    return key, {"Authorization": f"Bearer {key}"}


def test_submit_fetch_and_list(client, session_factory):
    _key, headers = make_tenant(session_factory, "acme")

    created = client.post(
        "/jobs",
        headers=headers,
        json={"kind": "send_email", "payload": {"to": "a@example.com"}},
    )
    assert created.status_code == 201
    job = created.json()
    assert job["kind"] == "send_email"
    assert job["payload"] == {"to": "a@example.com"}
    assert job["status"] == "queued"
    assert job["attempts"] == 0
    assert job["max_attempts"] == 5
    assert job["result"] is None

    fetched = client.get(f"/jobs/{job['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == job["id"]

    listed = client.get("/jobs", headers=headers)
    assert listed.status_code == 200
    body = listed.json()
    assert body["limit"] == 50 and body["offset"] == 0
    assert [item["id"] for item in body["items"]] == [job["id"]]


def test_list_filters_by_status_and_pages(client, session_factory):
    _key, headers = make_tenant(session_factory, "acme")
    ids = []
    for kind in ("a", "b", "c"):
        response = client.post("/jobs", headers=headers, json={"kind": kind})
        assert response.status_code == 201
        ids.append(response.json()["id"])

    page = client.get("/jobs", headers=headers, params={"limit": 2, "offset": 0})
    assert page.status_code == 200
    assert len(page.json()["items"]) == 2
    rest = client.get("/jobs", headers=headers, params={"limit": 2, "offset": 2})
    assert len(rest.json()["items"]) == 1
    seen = [item["id"] for item in page.json()["items"] + rest.json()["items"]]
    assert sorted(seen) == sorted(ids)

    queued = client.get("/jobs", headers=headers, params={"status": "queued"})
    assert len(queued.json()["items"]) == 3
    succeeded = client.get("/jobs", headers=headers, params={"status": "succeeded"})
    assert succeeded.json()["items"] == []


def test_missing_and_bad_keys_are_rejected(client, session_factory):
    _key, headers = make_tenant(session_factory, "acme")
    job_id = client.post("/jobs", headers=headers, json={"kind": "x"}).json()["id"]

    for bad in ({}, {"Authorization": "Bearer jq_wrong"}, {"Authorization": "Basic abc"}):
        response = client.get(f"/jobs/{job_id}", headers=bad)
        assert response.status_code == 401
        assert response.json()["detail"] == "invalid or missing API key"

    assert client.post("/jobs", json={"kind": "x"}).status_code == 401
    assert client.get("/jobs").status_code == 401


def test_one_tenant_cannot_read_another_tenants_jobs(client, session_factory):
    _key_a, headers_a = make_tenant(session_factory, "tenant-a")
    _key_b, headers_b = make_tenant(session_factory, "tenant-b")

    job_a = client.post("/jobs", headers=headers_a, json={"kind": "secret"}).json()
    client.post("/jobs", headers=headers_b, json={"kind": "other"})

    # Same status and body as a job id that does not exist at all.
    stolen = client.get(f"/jobs/{job_a['id']}", headers=headers_b)
    missing = client.get(f"/jobs/{uuid.uuid4()}", headers=headers_b)
    assert stolen.status_code == 404
    assert missing.status_code == 404
    assert stolen.json() == missing.json()

    listed = client.get("/jobs", headers=headers_b).json()["items"]
    assert [item["kind"] for item in listed] == ["other"]
    assert job_a["id"] not in [item["id"] for item in listed]


def test_api_key_is_stored_only_as_a_hash(client, session_factory):
    key, headers = make_tenant(session_factory, "acme")
    assert client.get("/jobs", headers=headers).status_code == 200

    with session_factory() as session:
        rows = session.execute(text("SELECT key_hash FROM api_keys")).scalars().all()
    assert rows == [hash_api_key(key)]
    assert key not in rows[0]


def test_revoked_key_is_rejected(client, session_factory):
    key, headers = make_tenant(session_factory, "acme")
    assert client.get("/jobs", headers=headers).status_code == 200
    with session_factory() as session:
        session.execute(
            text("UPDATE api_keys SET revoked_at = now() WHERE key_hash = :digest"),
            {"digest": hash_api_key(key)},
        )
        session.commit()
    assert client.get("/jobs", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"kind": ""},
        {"kind": "x", "max_attempts": 0},
        {"kind": "x", "max_attempts": 21},
        {"kind": "x", "payload": "not-an-object"},
        {"kind": "x", "tenant_id": str(uuid.uuid4())},
    ],
)
def test_invalid_submissions_are_rejected(client, session_factory, body):
    _key, headers = make_tenant(session_factory, "acme")
    response = client.post("/jobs", headers=headers, json=body)
    assert response.status_code == 422
    assert client.get("/jobs", headers=headers).json()["items"] == []


def test_unknown_job_is_404(client, session_factory):
    _key, headers = make_tenant(session_factory, "acme")
    response = client.get(f"/jobs/{uuid.uuid4()}", headers=headers)
    assert response.status_code == 404
    assert response.json()["detail"] == "job not found"
