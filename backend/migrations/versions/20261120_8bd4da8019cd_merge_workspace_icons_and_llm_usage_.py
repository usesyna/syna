"""merge workspace icons and llm usage tool operation

Revision ID: 8bd4da8019cd
Revises: c06674b29c94, d63e5d61cb71
Create Date: 2026-11-20 12:41:09.949777

"""

from collections.abc import Sequence

revision: str = "8bd4da8019cd"
down_revision: str | Sequence[str] | None = ("c06674b29c94", "d63e5d61cb71")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
