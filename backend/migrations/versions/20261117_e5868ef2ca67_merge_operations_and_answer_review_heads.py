"""merge operations and answer review heads

Revision ID: e5868ef2ca67
Revises: 9a43d7bff75f, 7a38ce85469d
Create Date: 2026-11-17 12:24:12.221908

"""

from collections.abc import Sequence

revision: str = "e5868ef2ca67"
down_revision: str | Sequence[str] | None = ("9a43d7bff75f", "7a38ce85469d")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
