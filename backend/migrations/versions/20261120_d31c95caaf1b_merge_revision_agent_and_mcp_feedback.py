"""merge revision agent and mcp feedback

Revision ID: d31c95caaf1b
Revises: 4891c69c496b, f0dd052afb5f
Create Date: 2026-11-20 12:52:16.754027

"""

from collections.abc import Sequence

revision: str = "d31c95caaf1b"
down_revision: str | Sequence[str] | None = ("4891c69c496b", "f0dd052afb5f")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
