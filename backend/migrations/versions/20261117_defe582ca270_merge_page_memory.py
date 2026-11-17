"""merge page memory

Revision ID: defe582ca270
Revises: 5ddb64b86a46, bd3c251f2331
Create Date: 2026-11-17 01:53:54.214986

"""

from collections.abc import Sequence

revision: str = "defe582ca270"
down_revision: str | Sequence[str] | None = ("5ddb64b86a46", "bd3c251f2331")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
