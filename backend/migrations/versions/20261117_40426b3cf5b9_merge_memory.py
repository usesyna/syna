"""merge memory

Revision ID: 40426b3cf5b9
Revises: 845bfd73368d, memory_audiences
Create Date: 2026-11-17 01:27:20.096206

"""

from collections.abc import Sequence

revision: str = "40426b3cf5b9"
down_revision: str | Sequence[str] | None = ("845bfd73368d", "memory_audiences")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
