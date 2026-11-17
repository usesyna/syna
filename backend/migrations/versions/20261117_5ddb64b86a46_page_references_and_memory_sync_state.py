"""page references and memory sync state

Revision ID: 5ddb64b86a46
Revises: 40426b3cf5b9
Create Date: 2026-11-17 01:40:51.833779

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5ddb64b86a46"
down_revision: str | Sequence[str] | None = "40426b3cf5b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "page_references",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("page_id", sa.Uuid(), nullable=False),
        sa.Column(
            "target_type",
            sa.Enum(
                "memory_item",
                "page",
                name="target_type",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["pages.id"],
            name=op.f("fk_page_references_page_id_pages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_page_references")),
        sa.UniqueConstraint(
            "page_id",
            "target_type",
            "target_id",
            name=op.f("uq_page_references_page_id_target_type_target_id"),
        ),
    )
    op.create_index(
        op.f("ix_page_references_target_type_target_id"),
        "page_references",
        ["target_type", "target_id"],
        unique=False,
    )
    op.add_column(
        "pages", sa.Column("memory_sync_requested_at", sa.DateTime(timezone=True), nullable=True)
    )
    # Existing pages have no mirror yet: flagged, they are mirrored by the sweeper.
    op.execute("UPDATE pages SET memory_sync_requested_at = now()")
    op.create_index(
        op.f("ix_pages_memory_sync_requested_at"),
        "pages",
        ["memory_sync_requested_at"],
        unique=False,
        postgresql_where=sa.text("memory_sync_requested_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_pages_memory_sync_requested_at"),
        table_name="pages",
        postgresql_where=sa.text("memory_sync_requested_at IS NOT NULL"),
    )
    op.drop_column("pages", "memory_sync_requested_at")
    op.drop_index(op.f("ix_page_references_target_type_target_id"), table_name="page_references")
    op.drop_table("page_references")
