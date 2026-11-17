"""page revision level

Revision ID: 8abcaab3cdce
Revises: 40426b3cf5b9
Create Date: 2026-11-17 01:58:31.068439

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8abcaab3cdce"
down_revision: str | Sequence[str] | None = "40426b3cf5b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("page_revisions", sa.Column("level_rank", sa.Integer(), nullable=True))
    # Revisions kept before their level was recorded take the level of their page,
    # or the highest level the audit log shows the page left after the revision was
    # kept, whichever is higher. An event carries the start time of its transaction:
    # events from a little before the revision count too.
    op.execute(
        """
        UPDATE page_revisions AS r
        SET level_rank = GREATEST(
            p.level_rank,
            (
                SELECT max((e.metadata ->> 'from')::integer)
                FROM audit_events AS e
                WHERE e.action = 'page.change_level'
                  AND e.target_id = r.page_id::text
                  AND e.created_at >= r.created_at - interval '1 hour'
            )
        )
        FROM pages AS p
        WHERE p.id = r.page_id
        """
    )
    op.alter_column("page_revisions", "level_rank", nullable=False)


def downgrade() -> None:
    op.drop_column("page_revisions", "level_rank")
