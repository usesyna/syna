"""track page content authors

Revision ID: 6470082d3dcf
Revises: 87f0cb94663c
Create Date: 2026-11-21 12:31:39.164855

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6470082d3dcf"
down_revision: str | Sequence[str] | None = "87f0cb94663c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("page_revisions", sa.Column("content_author_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_page_revisions_content_author_id_users"),
        "page_revisions",
        "users",
        ["content_author_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("pages", sa.Column("content_author_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_pages_content_author_id_users"),
        "pages",
        "users",
        ["content_author_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # These checkpoints explicitly record who performed the change.
    op.execute(
        "UPDATE page_revisions SET content_author_id = created_by_id "
        "WHERE kind = 'restore' OR agent IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_pages_content_author_id_users"), "pages", type_="foreignkey")
    op.drop_column("pages", "content_author_id")
    op.drop_constraint(
        op.f("fk_page_revisions_content_author_id_users"), "page_revisions", type_="foreignkey"
    )
    op.drop_column("page_revisions", "content_author_id")
