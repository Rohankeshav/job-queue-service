"""The HTTP API.

    uv run jobqueue-api            # http://127.0.0.1:8000, interactive docs at /docs

Endpoints:
    POST /jobs           submit a job
    GET  /jobs/{id}      fetch one of the caller's jobs
    GET  /jobs           list the caller's jobs, newest first

Every endpoint requires `Authorization: Bearer <api key>`. Create a tenant and its first
key with `uv run jobqueue-create-tenant --name <name>`.

`POST /jobs` accepts an optional `Idempotency-Key` header. A repeat of the same key returns
the original job with status 200 instead of creating another.
"""

import os

from fastapi import FastAPI
from sqlalchemy.orm import Session, sessionmaker

from jobqueue.api.jobs import router as jobs_router
from jobqueue.db import make_engine, make_session_factory
from jobqueue.settings import Settings


def create_app(
    settings: Settings | None = None,
    session_factory: sessionmaker[Session] | None = None,
) -> FastAPI:
    """Build the app. Tests pass a session factory bound to the test database."""
    settings = settings or Settings.from_env()
    app = FastAPI(
        title="jobqueue",
        description="Submit background jobs and read their status. One API key per tenant.",
        version="0.1.0",
    )
    app.state.settings = settings
    app.state.session_factory = session_factory or make_session_factory(
        make_engine(settings.database_url)
    )
    app.include_router(jobs_router)
    return app


def main() -> None:
    import uvicorn

    host = os.environ.get("JOBQUEUE_HOST", "127.0.0.1")
    port = int(os.environ.get("JOBQUEUE_PORT", "8000"))
    uvicorn.run("jobqueue.api.app:create_app", factory=True, host=host, port=port)
