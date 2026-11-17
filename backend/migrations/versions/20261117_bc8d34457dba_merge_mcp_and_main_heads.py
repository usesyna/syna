"""merge mcp and main heads

Revision ID: bc8d34457dba
Revises: 30254b466abf, 4c65d9b36602
Create Date: 2026-11-17 03:29:15.200936

"""

from collections.abc import Sequence

revision: str = "bc8d34457dba"
down_revision: str | Sequence[str] | None = ("30254b466abf", "4c65d9b36602")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
