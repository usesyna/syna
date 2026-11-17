"""merge messaging fixes and notification heads

Revision ID: efc420e2c4a2
Revises: c951feaac50b, 2bcbd9fa6a34
Create Date: 2026-11-17 10:00:59.208486

"""

from collections.abc import Sequence

revision: str = "efc420e2c4a2"
down_revision: str | Sequence[str] | None = ("c951feaac50b", "2bcbd9fa6a34")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
