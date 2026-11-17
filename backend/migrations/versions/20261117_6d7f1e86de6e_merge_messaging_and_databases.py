"""merge messaging and databases

Revision ID: 6d7f1e86de6e
Revises: 0cb950d83a6a, bbf86b3fe830
Create Date: 2026-11-17 03:20:36.713522

"""

from collections.abc import Sequence

revision: str = "6d7f1e86de6e"
down_revision: str | Sequence[str] | None = ("0cb950d83a6a", "bbf86b3fe830")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
