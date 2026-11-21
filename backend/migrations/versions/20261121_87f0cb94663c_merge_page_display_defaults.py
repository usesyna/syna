"""merge page display defaults

Revision ID: 87f0cb94663c
Revises: bc8c7b583247, d97619aac783
Create Date: 2026-11-21 12:11:04.178709

"""

from collections.abc import Sequence

revision: str = "87f0cb94663c"
down_revision: str | Sequence[str] | None = ("bc8c7b583247", "d97619aac783")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
