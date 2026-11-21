"""page writing answers

Revision ID: 91b69c521623
Revises: 8a31245e5ded
Create Date: 2026-11-21 12:57:53.076811

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "91b69c521623"
down_revision: str | Sequence[str] | None = "8a31245e5ded"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "page_writing_answers",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("page_id", sa.Uuid(), nullable=False),
        sa.Column("level_rank", sa.Integer(), nullable=False),
        sa.Column("source_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["page_id"],
            ["pages.id"],
            name=op.f("fk_page_writing_answers_page_id_pages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_page_writing_answers")),
    )
    op.create_index(
        op.f("ix_page_writing_answers_page_id"), "page_writing_answers", ["page_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_page_writing_answers_page_id"), table_name="page_writing_answers")
    op.drop_table("page_writing_answers")
