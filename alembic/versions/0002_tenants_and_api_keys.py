"""Create tenants and api_keys, and link jobs to tenants.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-20

Only the SHA-256 hash of an API key is stored. The foreign key on jobs.tenant_id means a job
cannot be inserted for a tenant that does not exist.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "api_keys",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_api_keys_tenant_id"),
        sa.UniqueConstraint("key_hash", name="uq_api_keys_key_hash"),
    )
    op.create_index("ix_api_keys_tenant_id", "api_keys", ["tenant_id"])
    # M1 allowed any tenant_id. Refuse to add the foreign key if a job points at no tenant,
    # rather than deleting those rows. A fresh database has no jobs, so this does not fire.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM jobs
                WHERE NOT EXISTS (SELECT 1 FROM tenants WHERE tenants.id = jobs.tenant_id)
            ) THEN
                RAISE EXCEPTION
                    'jobs.tenant_id has values with no matching tenant; clean them up first';
            END IF;
        END $$;
        """
    )
    op.create_foreign_key("fk_jobs_tenant_id", "jobs", "tenants", ["tenant_id"], ["id"])


def downgrade() -> None:
    op.drop_constraint("fk_jobs_tenant_id", "jobs", type_="foreignkey")
    op.drop_index("ix_api_keys_tenant_id", table_name="api_keys")
    op.drop_table("api_keys")
    op.drop_table("tenants")
