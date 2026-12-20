"""Service configuration, read from environment variables (12-factor style).

| Variable | Default |
|---|---|
| DATABASE_URL | postgresql+psycopg://jobqueue:jobqueue@localhost:5432/jobqueue |
| REDIS_URL | redis://localhost:6379/0 |
| JOBQUEUE_RATE_LIMIT | 120 |
| JOBQUEUE_RATE_WINDOW_SECONDS | 60 |

The database and Redis defaults match local `docker compose`. A rate limit of 0 turns
limiting off.
"""

import os
from dataclasses import dataclass

DEFAULT_DATABASE_URL = "postgresql+psycopg://jobqueue:jobqueue@localhost:5432/jobqueue"
DEFAULT_REDIS_URL = "redis://localhost:6379/0"


@dataclass(frozen=True)
class Settings:
    database_url: str = DEFAULT_DATABASE_URL
    redis_url: str = DEFAULT_REDIS_URL
    rate_limit: int = 120
    rate_window_seconds: int = 60

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("DATABASE_URL", cls.database_url),
            redis_url=os.environ.get("REDIS_URL", cls.redis_url),
            rate_limit=int(os.environ.get("JOBQUEUE_RATE_LIMIT", cls.rate_limit)),
            rate_window_seconds=int(
                os.environ.get("JOBQUEUE_RATE_WINDOW_SECONDS", cls.rate_window_seconds)
            ),
        )
