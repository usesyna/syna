"""The pull requests that name a row of a database.

Revision ID: d4b8f1a6c359
Revises: f5c7d2e91a40
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4b8f1a6c359"
down_revision: str | Sequence[str] | None = "f5c7d2e91a40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_table(
        "row_pull_requests",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("row_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("by_branch", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("named", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("state", sa.String(length=8), nullable=True),
        sa.Column(
            "moved",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["row_id"],
            ["database_rows.id"],
            name=op.f("fk_row_pull_requests_row_id_database_rows"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["memory_items.id"],
            name=op.f("fk_row_pull_requests_item_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_row_pull_requests")),
        sa.UniqueConstraint("row_id", "item_id", name=op.f("uq_row_pull_requests_row_id_item_id")),
    )
    op.create_index(op.f("ix_row_pull_requests_item_id"), "row_pull_requests", ["item_id"])


def downgrade() -> None:
    # Code before this revision does not know the property.
    op.execute(
        """
        UPDATE databases SET schema_version = schema_version + 1, properties = (
            SELECT coalesce(jsonb_agg(item ORDER BY place), '[]'::jsonb)
            FROM jsonb_array_elements(properties) WITH ORDINALITY AS listed(item, place)
            WHERE item->>'type' <> 'pull_requests')
        WHERE properties @> '[{"type": "pull_requests"}]'
        """
    )
    op.drop_table("row_pull_requests")
