"""merge memory label origins and main heads

Revision ID: 7d2bfd0e0d87
Revises: 4948eaab7b94, b7d2e4a6c801
Create Date: 2026-11-17 13:20:13.336966

"""

from collections.abc import Sequence

revision: str = "7d2bfd0e0d87"
down_revision: str | Sequence[str] | None = ("4948eaab7b94", "b7d2e4a6c801")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
