"""merge conversation api additions and main heads

Revision ID: fc7b143853c4
Revises: 83ca1485b8ea, a6c3e0f8d172
Create Date: 2026-11-17 15:34:11.094630

"""

from collections.abc import Sequence

revision: str = "fc7b143853c4"
down_revision: str | Sequence[str] | None = ("83ca1485b8ea", "a6c3e0f8d172")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
