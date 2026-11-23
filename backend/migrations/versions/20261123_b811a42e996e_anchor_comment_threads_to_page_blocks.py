"""anchor comment threads to page blocks

Revision ID: b811a42e996e
Revises: 0f0448e71723
Create Date: 2026-11-23 13:03:25.187875

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b811a42e996e"
down_revision: str | Sequence[str] | None = "0f0448e71723"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("comment_threads", sa.Column("block_id", sa.String(length=64), nullable=True))
    op.drop_constraint(op.f("ck_comment_threads_anchor_quote"), "comment_threads", type_="check")
    op.create_check_constraint(
        op.f("ck_comment_threads_anchor_target"),
        "comment_threads",
        "anchored = (quote IS NOT NULL OR block_id IS NOT NULL) AND "
        "(quote IS NULL OR block_id IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_comment_threads_anchor_target"), "comment_threads", type_="check")
    op.execute(
        "UPDATE comment_threads SET anchored = false, anchor_version = NULL "
        "WHERE block_id IS NOT NULL"
    )
    op.drop_column("comment_threads", "block_id")
    op.create_check_constraint(
        op.f("ck_comment_threads_anchor_quote"), "comment_threads", "anchored = (quote IS NOT NULL)"
    )
