"""Shared fixtures for the tests that need a real Postgres database.

They use TEST_DATABASE_URL, a database the tests are allowed to wipe (never your
development database). Without it, those tests are skipped and the reason is printed.
`docker compose up -d` creates a suitable `jobqueue_test` database; see README.md.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from jobqueue.db import make_engine, make_session_factory

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set; skipping tests that need Postgres")
    return url


@pytest.fixture
def alembic_config(database_url) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


@pytest.fixture
def migrated_engine(database_url, alembic_config) -> Iterator[Engine]:
    """A database at the latest migration, wiped back to empty after the test."""
    command.downgrade(alembic_config, "base")  # in case an earlier run was interrupted
    command.upgrade(alembic_config, "head")
    engine = make_engine(database_url)
    try:
        yield engine
    finally:
        engine.dispose()
        command.downgrade(alembic_config, "base")


@pytest.fixture
def session_factory(migrated_engine) -> sessionmaker[Session]:
    return make_session_factory(migrated_engine)
