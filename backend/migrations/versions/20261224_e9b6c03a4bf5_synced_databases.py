"""Databases that follow the items of a connection.

Revision ID: e9b6c03a4bf5
Revises: d8a5b92f3ae4
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e9b6c03a4bf5"
down_revision: str | Sequence[str] | None = "d8a5b92f3ae4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "database_sources",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("connector_key", sa.String(length=64), nullable=False),
        sa.Column("item_types", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("problem", sa.String(length=16), nullable=True),
        sa.Column("full", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_database_sources_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["id"],
            ["databases.id"],
            name=op.f("fk_database_sources_id_databases"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_database_sources")),
    )
    op.create_index(
        op.f("ix_database_sources_connection_id"), "database_sources", ["connection_id"]
    )
    op.create_table(
        "database_source_rows",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("database_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("item_seq", sa.BigInteger(), nullable=True),
        sa.Column("withdrawn", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["database_id"],
            ["database_sources.id"],
            name=op.f("fk_database_source_rows_database_id_database_sources"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["id"],
            ["database_rows.id"],
            name=op.f("fk_database_source_rows_id_database_rows"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_database_source_rows")),
        sa.UniqueConstraint(
            "database_id", "item_id", name=op.f("uq_database_source_rows_database_id_item_id")
        ),
    )
    op.create_index(op.f("ix_database_source_rows_item_id"), "database_source_rows", ["item_id"])


def downgrade() -> None:
    # Without its source a column could never be written again.
    op.execute(
        """
        UPDATE databases SET schema_version = schema_version + 1, properties = (
            SELECT jsonb_agg(item - 'synced' ORDER BY place)
            FROM jsonb_array_elements(properties) WITH ORDINALITY AS listed(item, place))
        WHERE id IN (SELECT id FROM database_sources)
        """
    )
    op.drop_table("database_source_rows")
    op.drop_table("database_sources")
