"""merge sidebar layouts and main heads

Revision ID: 96b0d628d5c2
Revises: 69e09fd117c0, d838e25d95a2
Create Date: 2026-11-17 16:44:19.977860

"""

from collections.abc import Sequence

revision: str = "96b0d628d5c2"
down_revision: str | Sequence[str] | None = ("69e09fd117c0", "d838e25d95a2")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
