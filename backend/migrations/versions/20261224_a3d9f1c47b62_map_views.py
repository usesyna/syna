"""Map views of databases.

Revision ID: a3d9f1c47b62
Revises: f7c2a94b1e58
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a3d9f1c47b62"
down_revision: str | Sequence[str] | None = "f7c2a94b1e58"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LAYOUTS = "'table', 'board', 'list', 'calendar', 'gallery', 'timeline', 'chart', 'form', 'feed'"


def _layouts(names: str) -> None:
    op.drop_constraint(op.f("ck_database_views_layout"), "database_views", type_="check")
    op.create_check_constraint(
        op.f("ck_database_views_layout"), "database_views", f"layout IN ({names})"
    )


def upgrade() -> None:
    _layouts(f"{_LAYOUTS}, 'map'")


def downgrade() -> None:
    op.execute("UPDATE database_views SET layout = 'list' WHERE layout = 'map'")
    # A place reads as the text it is stored as.
    op.execute(
        "UPDATE databases SET properties = (SELECT jsonb_agg(CASE WHEN item->>'type' = 'place' "
        "THEN jsonb_set(item, '{type}', '\"text\"') ELSE item END ORDER BY at) "
        "FROM jsonb_array_elements(properties) WITH ORDINALITY AS list(item, at)) "
        'WHERE properties @> \'[{"type": "place"}]\''
    )
    _layouts(_LAYOUTS)
