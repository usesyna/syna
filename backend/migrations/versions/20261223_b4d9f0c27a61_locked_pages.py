"""Locked pages.

Revision ID: b4d9f0c27a61
Revises: e7b3c91d4f26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4d9f0c27a61"
down_revision: str | Sequence[str] | None = "e7b3c91d4f26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("pages", sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("pages", sa.Column("locked_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_pages_locked_by_id_users"),
        "pages",
        "users",
        ["locked_by_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_pages_locked_by_id_users"), "pages", type_="foreignkey")
    op.drop_column("pages", "locked_by_id")
    op.drop_column("pages", "locked_at")
