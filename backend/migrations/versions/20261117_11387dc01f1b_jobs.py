"""jobs: the procrastinate queue schema and job errors

Revision ID: 11387dc01f1b
Revises: 0002
Create Date: 2026-11-17 00:51:25.458579

The queue schema is the one shipped with Procrastinate 3.11, copied next to the
migrations so that this revision never changes. Upgrading Procrastinate to a
new minor version needs a revision that applies the files of its
``procrastinate/sql/migrations`` directory added since.
"""

from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "11387dc01f1b"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = Path(__file__).resolve().parents[1] / "sql" / "procrastinate_3.11.0.sql"


def _run_script(script: str) -> None:
    # A driver cursor without parameters runs the script as is (dollar quotes, percent signs).
    op.get_bind().connection.dbapi_connection.cursor().execute(script)


def upgrade() -> None:
    _run_script(SCHEMA.read_text())
    op.create_table(
        "job_errors",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("job_id", sa.BigInteger(), nullable=False),
        sa.Column("task_name", sa.String(length=128), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_errors")),
    )
    op.create_index(op.f("ix_job_errors_created_at"), "job_errors", ["created_at"], unique=False)
    op.create_index(op.f("ix_job_errors_job_id"), "job_errors", ["job_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_job_errors_job_id"), table_name="job_errors")
    op.drop_index(op.f("ix_job_errors_created_at"), table_name="job_errors")
    op.drop_table("job_errors")
    _run_script(
        """
        DO $$
        DECLARE item record;
        BEGIN
            FOR item IN SELECT tablename FROM pg_tables
                WHERE schemaname = current_schema() AND tablename LIKE 'procrastinate%' LOOP
                EXECUTE format('DROP TABLE IF EXISTS %I CASCADE', item.tablename);
            END LOOP;
            FOR item IN SELECT p.oid::regprocedure AS signature FROM pg_proc p
                JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = current_schema() AND p.proname LIKE 'procrastinate%' LOOP
                EXECUTE format('DROP FUNCTION IF EXISTS %s CASCADE', item.signature);
            END LOOP;
            FOR item IN SELECT t.typname FROM pg_type t
                JOIN pg_namespace n ON n.oid = t.typnamespace
                WHERE n.nspname = current_schema() AND t.typname LIKE 'procrastinate%'
                    AND t.typtype IN ('e', 'c') LOOP
                EXECUTE format('DROP TYPE IF EXISTS %I CASCADE', item.typname);
            END LOOP;
        END
        $$
        """
    )
