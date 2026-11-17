"""Page reviews: the last time someone confirmed a page is still accurate.

Revision ID: fb0df97522c3
Revises: a9314cfc920b
Create Date: 2026-11-17 02:52:33.198343

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "fb0df97522c3"
down_revision: str | Sequence[str] | None = "a9314cfc920b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "page_reviews",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("page_id", sa.Uuid(), nullable=False),
        sa.Column("reviewed_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "reviewed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["pages.id"],
            name=op.f("fk_page_reviews_page_id_pages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_id"],
            ["users.id"],
            name=op.f("fk_page_reviews_reviewed_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_page_reviews")),
        sa.UniqueConstraint("page_id", name=op.f("uq_page_reviews_page_id")),
    )


def downgrade() -> None:
    op.drop_table("page_reviews")
