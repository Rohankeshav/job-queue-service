"""Service configuration, read from environment variables (12-factor style).

| Variable       | Default                                                         |
|----------------|-----------------------------------------------------------------|
| DATABASE_URL   | postgresql+psycopg://jobqueue:jobqueue@localhost:5432/jobqueue  |

The default matches the local `docker compose` database, so a fresh checkout works without
any setup. DATABASE_URL uses SQLAlchemy's format: postgresql+psycopg://user:pass@host:port/db.
"""

import os
from dataclasses import dataclass

DEFAULT_DATABASE_URL = "postgresql+psycopg://jobqueue:jobqueue@localhost:5432/jobqueue"


@dataclass(frozen=True)
class Settings:
    database_url: str = DEFAULT_DATABASE_URL

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(database_url=os.environ.get("DATABASE_URL", cls.database_url))
