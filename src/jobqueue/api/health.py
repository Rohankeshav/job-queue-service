"""Liveness and readiness.

`/health` says the process is up. `/ready` also checks Postgres and Redis, so a load
balancer can stop sending traffic when a dependency is down. Neither requires an API key.
"""

from fastapi import APIRouter, Request, Response, status
from redis.exceptions import RedisError
from sqlalchemy import text

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
def ready(request: Request, response: Response) -> dict[str, str]:
    checks = {"database": "ok", "redis": "ok"}
    try:
        with request.app.state.session_factory() as session:
            session.execute(text("SELECT 1"))
    except Exception:
        checks["database"] = "error"
    try:
        request.app.state.redis.ping()
    except RedisError:
        checks["redis"] = "error"
    if "error" in checks.values():
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unavailable", **checks}
    return {"status": "ok", **checks}
