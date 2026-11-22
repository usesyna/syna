"""Index recent project activity.

Revision ID: 0232a25af531
Revises: 73a8da5c18b4
Create Date: 2026-11-22 23:01:57.809508

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0232a25af531"
down_revision: str | Sequence[str] | None = "73a8da5c18b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_index(
        "ix_memory_items_project_activity",
        "memory_items",
        ["project_id", "verified_at", "id"],
        if_not_exists=True,
        postgresql_where=sa.text("verified AND trashed_at IS NULL"),
    )
    op.create_index(
        "ix_pages_project_activity",
        "pages",
        ["project_id", "updated_at", "id"],
        if_not_exists=True,
        postgresql_where=sa.text("trashed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_pages_project_activity", table_name="pages")
    op.drop_index("ix_memory_items_project_activity", table_name="memory_items")
