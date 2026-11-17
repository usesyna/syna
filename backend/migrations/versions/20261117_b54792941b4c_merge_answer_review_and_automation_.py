"""merge answer review and automation review heads

Revision ID: b54792941b4c
Revises: e5868ef2ca67, f19a4d6b0c52
Create Date: 2026-11-17 12:29:32.360787

"""

from collections.abc import Sequence

revision: str = "b54792941b4c"
down_revision: str | Sequence[str] | None = ("e5868ef2ca67", "f19a4d6b0c52")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
