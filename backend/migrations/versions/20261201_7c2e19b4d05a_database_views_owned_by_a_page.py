"""database views owned by a page

A database shown in a page can carry a view of its own: a saved view of the
database that belongs to the page showing it, hidden from the database's own
views and removed with the page.

Revision ID: 7c2e19b4d05a
Revises: 7c2e91d4a6b3
Create Date: 2026-12-01 13:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c2e19b4d05a"
down_revision: str | Sequence[str] | None = "7c2e91d4a6b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "database_views",
        sa.Column(
            "page_id",
            sa.Uuid(),
            sa.ForeignKey("pages.id", name="fk_database_views_page_id_pages", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index("ix_database_views_page_id", "database_views", ["page_id"])


def downgrade() -> None:
    # Without the column, the views of pages would read as the databases' own views: they
    # go with it, and their blocks show the first view of their database. The table stays
    # locked until the column is gone: no view of a page is added after the delete.
    op.execute("LOCK TABLE database_views IN ACCESS EXCLUSIVE MODE")
    op.execute("DELETE FROM database_views WHERE page_id IS NOT NULL")
    op.drop_index("ix_database_views_page_id", table_name="database_views")
    op.drop_column("database_views", "page_id")
