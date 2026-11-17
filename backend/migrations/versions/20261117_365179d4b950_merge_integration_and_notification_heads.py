"""merge integration and notification heads

Revision ID: 365179d4b950
Revises: efc420e2c4a2, a996493ad4bd
Create Date: 2026-11-17 10:06:29.389916

"""

from collections.abc import Sequence

revision: str = "365179d4b950"
down_revision: str | Sequence[str] | None = ("efc420e2c4a2", "a996493ad4bd")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
