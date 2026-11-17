"""rebuild row mirrors

Revision ID: 78915f9e409b
Revises: bbf86b3fe830
Create Date: 2026-11-17 12:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "78915f9e409b"
down_revision: str | Sequence[str] | None = "bbf86b3fe830"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The mirror of a row no longer holds what it reads from other rows and files
    # (relation titles, rollups, formulas over them). Mark every row so that the
    # sweeper of the page mirrors writes them again without it.
    op.execute(
        """
        UPDATE pages SET memory_sync_requested_at = now()
        WHERE kind = 'row' AND memory_sync_requested_at IS NULL
        """
    )


def downgrade() -> None:
    pass
