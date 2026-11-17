"""messaging: direct conversations at the default level

Revision ID: 67bd4f9edd5d
Revises: d87af382ef06
Create Date: 2026-11-17 04:15:59.558786

"""

from collections.abc import Sequence

from alembic import op

revision: str = "67bd4f9edd5d"
down_revision: str | Sequence[str] | None = "d87af382ef06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What direct conversations have in the memory was stored at the lowest level of
    # the workspace: the mirror writes it again at the default level of its project
    # (the sweeper of ``syna.messaging`` takes the marked conversations).
    op.execute(
        "UPDATE conversations SET memory_rebuild_requested_at = now() "
        "WHERE kind <> 'channel' AND last_seq > 0"
    )


def downgrade() -> None:
    pass
