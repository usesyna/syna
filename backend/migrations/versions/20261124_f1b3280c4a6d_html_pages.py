"""Add the HTML page kind.

Revision ID: f1b3280c4a6d
Revises: 937ea1df1995
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f1b3280c4a6d"
down_revision: str | Sequence[str] | None = "937ea1df1995"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _kind_check(values: str) -> None:
    name = op.f("ck_pages_kind")
    op.drop_constraint(name, "pages", type_="check")
    op.create_check_constraint(name, "pages", f"kind IN ({values})")


def upgrade() -> None:
    _kind_check("'doc', 'database', 'whiteboard', 'row', 'html'")


def downgrade() -> None:
    # The source and revisions keep their Yjs encoding under a separate key.
    op.execute("UPDATE pages SET kind = 'doc' WHERE kind = 'html'")
    _kind_check("'doc', 'database', 'whiteboard', 'row'")
