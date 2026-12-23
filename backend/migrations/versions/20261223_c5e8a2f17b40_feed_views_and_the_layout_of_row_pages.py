"""Feed views, and how the pages of the rows of a database are laid out.

Revision ID: c5e8a2f17b40
Revises: b81d4e6f9c02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5e8a2f17b40"
down_revision: str | Sequence[str] | None = "b81d4e6f9c02"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LAYOUTS = "'table', 'board', 'list', 'calendar', 'gallery', 'timeline', 'chart', 'form'"


def _layouts(names: str) -> None:
    op.drop_constraint(op.f("ck_database_views_layout"), "database_views", type_="check")
    op.create_check_constraint(
        op.f("ck_database_views_layout"), "database_views", f"layout IN ({names})"
    )


def upgrade() -> None:
    _layouts(f"{_LAYOUTS}, 'feed'")
    op.add_column(
        "databases",
        sa.Column("page_layout", sa.String(length=16), server_default="stacked", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_databases_page_layout"),
        "databases",
        "page_layout IN ('stacked', 'panel', 'tabs')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_databases_page_layout"), "databases", type_="check")
    op.drop_column("databases", "page_layout")
    op.execute("UPDATE database_views SET layout = 'list' WHERE layout = 'feed'")
    _layouts(_LAYOUTS)
