"""Record who made the latest published change and the level of a page or board edit."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "843fe2c591ab"
down_revision: str | Sequence[str] | None = "7c3e5a91d204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("pages", "whiteboards"):
        op.add_column(table, sa.Column("updated_level_rank", sa.Integer()))
    op.add_column("whiteboards", sa.Column("updated_by_agent", postgresql.JSONB()))
    op.add_column(
        "memory_items",
        sa.Column("updated_by_user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
    )
    op.add_column("memory_items", sa.Column("updated_by_is_agent", sa.Boolean()))
    op.add_column("memory_items", sa.Column("updated_by_client", sa.String(120)))


def downgrade() -> None:
    for column in ("updated_by_client", "updated_by_is_agent", "updated_by_user_id"):
        op.drop_column("memory_items", column)
    op.drop_column("whiteboards", "updated_by_agent")
    for table in ("whiteboards", "pages"):
        op.drop_column(table, "updated_level_rank")
