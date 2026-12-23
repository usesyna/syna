"""Conversations of database rows.

Revision ID: a3f7c1d85e24
Revises: 9c4a1e7b3d58
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3f7c1d85e24"
down_revision: str | Sequence[str] | None = "9c4a1e7b3d58"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("page_id", sa.Uuid(), nullable=True))
    op.create_unique_constraint(op.f("uq_conversations_page_id"), "conversations", ["page_id"])
    op.create_foreign_key(
        op.f("fk_conversations_page_id_pages"),
        "conversations",
        "pages",
        ["page_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        op.f("ck_conversations_row_shape"),
        "conversations",
        "page_id IS NULL OR (kind = 'channel' AND NOT is_private AND exclude_from_memory)",
    )


def downgrade() -> None:
    # Without the link to its row a conversation would be open to the whole project.
    op.execute("DELETE FROM conversations WHERE page_id IS NOT NULL")
    op.drop_constraint(op.f("ck_conversations_row_shape"), "conversations", type_="check")
    op.drop_constraint(op.f("fk_conversations_page_id_pages"), "conversations", type_="foreignkey")
    op.drop_constraint(op.f("uq_conversations_page_id"), "conversations", type_="unique")
    op.drop_column("conversations", "page_id")
