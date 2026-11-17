"""merge review fixes and main heads

Revision ID: 4bf2f9d014b5
Revises: c3e8a5b71d24, fc7b143853c4
Create Date: 2026-11-17 16:38:06.083551

"""

from collections.abc import Sequence

revision: str = "4bf2f9d014b5"
down_revision: str | Sequence[str] | None = ("c3e8a5b71d24", "fc7b143853c4")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
