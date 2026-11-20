"""merge llm tool operation and conversation show in all workspaces

Revision ID: ccccac739c03
Revises: 8bd4da8019cd, f45250f9b1f3
Create Date: 2026-11-20 12:46:49.037921

"""

from collections.abc import Sequence

revision: str = "ccccac739c03"
down_revision: str | Sequence[str] | None = ("8bd4da8019cd", "f45250f9b1f3")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
