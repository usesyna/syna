"""private page audiences

Revision ID: 959dd1e16fe8
Revises: 30310051e284
Create Date: 2026-11-21 11:48:48.554838

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "959dd1e16fe8"
down_revision: str | Sequence[str] | None = "30310051e284"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("audiences", sa.Column("page_owner_id", sa.Uuid(), nullable=True))
    op.add_column("audiences", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        op.f("ix_audiences_page_owner_id"), "audiences", ["page_owner_id"], unique=False
    )
    op.add_column("pages", sa.Column("audience_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_pages_audience_id"), "pages", ["audience_id"], unique=False)
    op.create_foreign_key(
        "fk_pages_audience",
        "pages",
        "audiences",
        ["workspace_id", "audience_id"],
        ["workspace_id", "id"],
    )


def downgrade() -> None:
    op.execute("LOCK TABLE pages IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pages WHERE audience_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Downgrade would expose private pages';
        END IF;
        END $$"""
    )
    op.drop_constraint("fk_pages_audience", "pages", type_="foreignkey")
    op.drop_index(op.f("ix_pages_audience_id"), table_name="pages")
    op.drop_column("pages", "audience_id")
    op.drop_index(op.f("ix_audiences_page_owner_id"), table_name="audiences")
    op.drop_column("audiences", "closed_at")
    op.drop_column("audiences", "page_owner_id")
