"""Preserve row revisions during renumbering.

Revision ID: 0f0448e71723
Revises: c1c97a7badb0
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0f0448e71723"
down_revision: str | Sequence[str] | None = "c1c97a7badb0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DROP TRIGGER stamp_undo_update ON database_rows")
    op.execute("""
        CREATE TRIGGER stamp_undo_update BEFORE UPDATE ON database_rows
        FOR EACH ROW WHEN (OLD.* IS DISTINCT FROM NEW.* AND
            current_setting('syna.renumbering_database_rows', true) IS DISTINCT FROM 'on')
        EXECUTE FUNCTION stamp_undo_change()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER stamp_undo_update ON database_rows")
    op.execute("""
        CREATE TRIGGER stamp_undo_update BEFORE UPDATE ON database_rows
        FOR EACH ROW WHEN (OLD.* IS DISTINCT FROM NEW.*)
        EXECUTE FUNCTION stamp_undo_change()
    """)
