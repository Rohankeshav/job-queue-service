"""Request dependencies: a database session, and the tenant the API key belongs to."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from jobqueue.auth import tenant_for_key
from jobqueue.models import Tenant
from jobqueue.ratelimit import RateLimitExceeded, check_rate_limit

# auto_error=False: a missing header is handled below, with the same 401 as a bad key,
# so the response does not say which part of the credentials was wrong.
_bearer = HTTPBearer(auto_error=False)


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


def get_current_tenant(
    request: Request,
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Tenant:
    tenant = None
    if credentials is not None and credentials.scheme.lower() == "bearer":
        tenant = tenant_for_key(session, credentials.credentials)
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid or missing API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    settings = request.app.state.settings
    try:
        check_rate_limit(
            request.app.state.redis,
            tenant.id,
            limit=settings.rate_limit,
            window_seconds=settings.rate_window_seconds,
        )
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="rate limit exceeded",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except RedisError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="rate limiter unavailable",
        ) from exc
    return tenant


TenantDep = Annotated[Tenant, Depends(get_current_tenant)]
