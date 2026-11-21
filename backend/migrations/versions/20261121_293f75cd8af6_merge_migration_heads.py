"""merge migration heads

Revision ID: 293f75cd8af6
Revises: 2c47ac0d5b43, 4da178fc5270, b85f571b1a78, cd19b27b57d2
Create Date: 2026-11-21 16:54:24.902913

"""

from collections.abc import Sequence

revision: str = "293f75cd8af6"
down_revision: str | Sequence[str] | None = (
    "2c47ac0d5b43",
    "4da178fc5270",
    "b85f571b1a78",
    "cd19b27b57d2",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
