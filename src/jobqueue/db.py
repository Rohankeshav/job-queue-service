"""Database connection setup (SQLAlchemy 2.0).

The schema is created and changed only by Alembic migrations (`alembic/versions/`), never by
the app at startup. Postgres is the only supported database: later milestones rely on
Postgres features such as `SELECT ... FOR UPDATE SKIP LOCKED` and JSONB.
"""

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> Engine:
    # pool_pre_ping: check a pooled connection is alive before using it, so a database
    # restart does not surface as an error on the next query.
    return create_engine(url, pool_pre_ping=True)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)
