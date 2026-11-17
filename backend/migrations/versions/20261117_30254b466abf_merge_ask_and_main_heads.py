"""merge ask and main heads

Revision ID: 30254b466abf
Revises: 99319c30ca9e, bbf86b3fe830
Create Date: 2026-11-17 03:28:03.483771

"""

from collections.abc import Sequence

revision: str = "30254b466abf"
down_revision: str | Sequence[str] | None = ("99319c30ca9e", "bbf86b3fe830")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
