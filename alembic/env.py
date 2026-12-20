"""Alembic runs this to apply migrations. It reads the same DATABASE_URL as the app."""

from logging.config import fileConfig

from alembic import context
from jobqueue import models  # noqa: F401  (registers the tables on Base.metadata)
from jobqueue.db import Base, make_engine
from jobqueue.settings import Settings

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# What `alembic revision --autogenerate` compares the database against.
target_metadata = Base.metadata


def database_url() -> str:
    # Tests set sqlalchemy.url to point at the test database; otherwise use DATABASE_URL.
    return config.get_main_option("sqlalchemy.url") or Settings.from_env().database_url


def run_migrations_offline() -> None:
    """`alembic upgrade head --sql`: print the SQL instead of running it."""
    context.configure(url=database_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(database_url())
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
