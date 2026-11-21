"""clear unverified page revision attribution

Revision ID: 3d64fe820fc0
Revises: 6470082d3dcf
Create Date: 2026-11-21 13:00:16.024512

"""

from collections.abc import Sequence

from alembic import op

revision: str = "3d64fe820fc0"
down_revision: str | Sequence[str] | None = "6470082d3dcf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The old backfill gave agent-tagged checkpoints the saver as content author.
    # The stored rows cannot prove which ones contain only the agent's write.
    op.execute(
        "UPDATE page_revisions SET content_author_id = NULL "
        "WHERE agent IS NOT NULL AND content_author_id IS NOT NULL"
    )


def downgrade() -> None:
    # The discarded attribution cannot be reconstructed from the checkpoint.
    pass
