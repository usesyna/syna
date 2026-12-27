"""When a person deleted their account, and the workspaces it still signs in.

Revision ID: 2a9d4e7c1b38
Revises: f1b6c8d2a470
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "2a9d4e7c1b38"
down_revision: str | Sequence[str] | None = "f1b6c8d2a470"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column("users", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("deleted_from", ARRAY(sa.Uuid()), nullable=True))


def downgrade() -> None:
    # The accounts stay deactivated, without anything of the person.
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.drop_column("users", "deleted_from")
    op.drop_column("users", "deleted_at")
