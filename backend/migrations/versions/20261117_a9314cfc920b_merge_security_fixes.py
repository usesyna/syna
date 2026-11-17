"""merge security fixes

Revision ID: a9314cfc920b
Revises: 75746bb6db0f, 8abcaab3cdce
Create Date: 2026-11-17 02:24:42.660144

"""

from collections.abc import Sequence

revision: str = "a9314cfc920b"
down_revision: str | Sequence[str] | None = ("75746bb6db0f", "8abcaab3cdce")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
