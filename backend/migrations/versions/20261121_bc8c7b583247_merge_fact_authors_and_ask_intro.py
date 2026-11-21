"""merge fact authors and ask intro

Revision ID: bc8c7b583247
Revises: 1a8e679fd821, 2fd986128d1c
Create Date: 2026-11-21 11:57:09.888418

"""

from collections.abc import Sequence

revision: str = "bc8c7b583247"
down_revision: str | Sequence[str] | None = ("1a8e679fd821", "2fd986128d1c")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
