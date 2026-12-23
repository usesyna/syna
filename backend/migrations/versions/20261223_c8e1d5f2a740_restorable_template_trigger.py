"""Let a backup restore the trigger that stamps the changes of a template.

It compared whole rows, which PostgreSQL refuses to create on a table with a generated
column: the trigger was older than ``has_content``, but a restore creates it after.

Revision ID: c8e1d5f2a740
Revises: d5a1f83c6e24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c8e1d5f2a740"
down_revision: str | Sequence[str] | None = "d5a1f83c6e24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FIELDS = (
    "id",
    "database_id",
    "name",
    "title",
    "icon",
    "values",
    "body",
    "position",
    "created_by_id",
    "created_at",
    "updated_at",
)


def _create(fields: Sequence[str]) -> None:
    old = ", ".join(f'OLD."{field}"' for field in fields)
    new = ", ".join(f'NEW."{field}"' for field in fields)
    op.execute("DROP TRIGGER stamp_undo_update ON database_templates")
    op.execute(f"""
        CREATE TRIGGER stamp_undo_update BEFORE UPDATE ON database_templates
        FOR EACH ROW WHEN (({old}) IS DISTINCT FROM ({new}))
        EXECUTE FUNCTION stamp_undo_change()
    """)


def upgrade() -> None:
    _create((*FIELDS, "state"))


def downgrade() -> None:
    # Not the whole row, which cannot be compared here, nor ``state``, which goes next.
    _create(FIELDS)
