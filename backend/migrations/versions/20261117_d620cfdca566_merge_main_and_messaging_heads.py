"""merge main and messaging heads

Revision ID: d620cfdca566
Revises: 55861a50d4e6, c951feaac50b
Create Date: 2026-11-17 10:24:46.944955

"""

from collections.abc import Sequence

revision: str = "d620cfdca566"
down_revision: str | Sequence[str] | None = ("55861a50d4e6", "c951feaac50b")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
