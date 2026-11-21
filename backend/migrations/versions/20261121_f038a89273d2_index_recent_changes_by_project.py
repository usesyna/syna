"""Index recent changes by project.

Revision ID: f038a89273d2
Revises: 668d24a45437
Create Date: 2026-11-21 14:02:08.532162

"""

from collections.abc import Sequence

from alembic import op

revision: str = "f038a89273d2"
down_revision: str | Sequence[str] | None = "668d24a45437"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("memory_items", "pages", "whiteboards")


def upgrade() -> None:
    for table in TABLES:
        op.create_index(
            op.f(f"ix_{table}_project_id_change_seq"), table, ["project_id", "change_seq"]
        )
        # A global sequence scan can cross every newer row in other projects.
        op.drop_index(op.f(f"ix_{table}_change_seq"), table_name=table)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.create_index(op.f(f"ix_{table}_change_seq"), table, ["change_seq"])
        op.drop_index(op.f(f"ix_{table}_project_id_change_seq"), table_name=table)
