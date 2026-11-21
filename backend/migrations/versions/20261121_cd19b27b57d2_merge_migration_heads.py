"""merge migration heads

Revision ID: cd19b27b57d2
Revises: 757ee3f23a24, d83d86d684c2
Create Date: 2026-11-21 15:24:57.280080

"""

from collections.abc import Sequence

revision: str = "cd19b27b57d2"
down_revision: str | Sequence[str] | None = ("757ee3f23a24", "d83d86d684c2")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
