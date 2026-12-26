"""Which text of an item its summary was written from.

Revision ID: d7f1b4c9a326
Revises: c5a8e2d7f913
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7f1b4c9a326"
down_revision: str | Sequence[str] | None = "c5a8e2d7f913"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column("memory_items", sa.Column("summary_of", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.drop_column("memory_items", "summary_of")
