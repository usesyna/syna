"""living block state

Revision ID: c3e8a5b71d24
Revises: 9d4a7f1e2b60
Create Date: 2026-11-17 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3e8a5b71d24"
down_revision: str | Sequence[str] | None = "9d4a7f1e2b60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# ``living.content_hash([], "empty")``: what a block that found nothing holds.
EMPTY_HASH = "de766ebc19c2770eb8ff6cd7bc949139d6f750ec341fe52deeb953ba644831c3"


def upgrade() -> None:
    # The server's record of each block's state, which documents no longer decide.
    op.add_column(
        "automation_page_blocks",
        sa.Column("state", sa.String(16), server_default=sa.text("'preparing'"), nullable=False),
    )
    # Existing blocks: from the last run of their rule and what they hold.
    op.execute(
        f"""
        UPDATE automation_page_blocks AS block SET state = CASE
            WHEN (
                SELECT run.status FROM automation_runs AS run
                WHERE run.rule_id = block.rule_id
                ORDER BY run.created_at DESC LIMIT 1
            ) = 'failed' AND block.content_hash IS NOT NULL THEN 'failed'
            WHEN block.content_hash IS NULL THEN 'pending'
            WHEN block.content_hash = '{EMPTY_HASH}' THEN 'empty'
            ELSE 'ready'
        END
        """
    )


def downgrade() -> None:
    op.drop_column("automation_page_blocks", "state")
