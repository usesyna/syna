"""merge conversations across workspaces and page revision agent

Revision ID: f0dd052afb5f
Revises: ccccac739c03, d0a76d5ca684
Create Date: 2026-11-20 12:48:40.080431

"""

from collections.abc import Sequence

revision: str = "f0dd052afb5f"
down_revision: str | Sequence[str] | None = ("ccccac739c03", "d0a76d5ca684")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
