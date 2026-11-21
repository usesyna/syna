"""database chart view layout

Revision ID: bb184b383575
Revises: 30dfe237b756
Create Date: 2026-11-21 12:34:11.338579

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "bb184b383575"
down_revision: str | Sequence[str] | None = "30dfe237b756"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_TABLE = "database_views"
_CONSTRAINT = "layout"
_PREVIOUS = ("table", "board", "list", "calendar", "gallery", "timeline")


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, sa.column("layout").in_((*_PREVIOUS, "chart")))


def downgrade() -> None:
    op.execute("UPDATE database_views SET layout = 'table' WHERE layout = 'chart'")
    op.execute("UPDATE database_views SET config = config - 'chart' WHERE config ? 'chart'")
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, sa.column("layout").in_(_PREVIOUS))
