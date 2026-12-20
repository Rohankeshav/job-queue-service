"""The Alembic migrations create exactly the schema the models describe, and undo cleanly."""

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from alembic import command
from jobqueue.db import Base


def test_upgrade_matches_models(migrated_engine):
    with migrated_engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    assert differences == []


def test_upgrade_creates_constraints_and_indexes(migrated_engine):
    inspector = inspect(migrated_engine)
    checks = {c["name"] for c in inspector.get_check_constraints("jobs")}
    assert checks == {
        "ck_jobs_status",
        "ck_jobs_max_attempts_positive",
        "ck_jobs_attempts_in_range",
    }
    indexes = {i["name"]: i for i in inspector.get_indexes("jobs")}
    assert set(indexes) == {
        "ix_jobs_tenant_id_created_at",
        "ix_jobs_claimable_run_at",
        "uq_jobs_tenant_idempotency_key",
        "ix_jobs_expired_lease",
    }
    claimable_where = indexes["ix_jobs_claimable_run_at"]["dialect_options"]["postgresql_where"]
    assert "failed" in claimable_where and "queued" in claimable_where


def test_downgrade_removes_everything_and_upgrade_works_again(migrated_engine, alembic_config):
    command.downgrade(alembic_config, "base")
    assert inspect(migrated_engine).get_table_names() == ["alembic_version"]
    command.upgrade(alembic_config, "head")
    assert "jobs" in inspect(migrated_engine).get_table_names()
