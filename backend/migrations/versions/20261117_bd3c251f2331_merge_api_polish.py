"""merge api polish

Revision ID: bd3c251f2331
Revises: 3c7fa1110c58, 40426b3cf5b9
Create Date: 2026-11-17 01:49:53.689471

"""

from collections.abc import Sequence

revision: str = "bd3c251f2331"
down_revision: str | Sequence[str] | None = ("3c7fa1110c58", "40426b3cf5b9")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
