"""merge users away and lane heads

Revision ID: 8cf5620ef813
Revises: 46d7e1e9f559, a7d3c2e19b40
Create Date: 2026-11-17 19:59:34.140587

"""

from collections.abc import Sequence

revision: str = "8cf5620ef813"
down_revision: str | Sequence[str] | None = ("46d7e1e9f559", "a7d3c2e19b40")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
