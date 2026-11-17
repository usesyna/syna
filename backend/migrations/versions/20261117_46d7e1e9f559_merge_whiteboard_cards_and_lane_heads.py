"""merge whiteboard cards and lane heads

Revision ID: 46d7e1e9f559
Revises: 8c66c0f66f69, 6c1f0a9e2b74
Create Date: 2026-11-17 18:17:34.702397

"""

from collections.abc import Sequence

revision: str = "46d7e1e9f559"
down_revision: str | Sequence[str] | None = ("8c66c0f66f69", "6c1f0a9e2b74")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
