"""Databases whose rows are read only by the people they are assigned to.

Revision ID: f7c2a94b1e58
Revises: d5a1f83c6e24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f7c2a94b1e58"
down_revision: str | Sequence[str] | None = "d5a1f83c6e24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "databases",
        sa.Column("restricted_by", postgresql.JSONB(none_as_null=True), nullable=True),
    )
    op.add_column("audiences", sa.Column("row_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_audiences_row_id"), "audiences", ["row_id"], unique=True)
    op.add_column("attachments", sa.Column("audience_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_attachments_audience",
        "attachments",
        "audiences",
        ["workspace_id", "audience_id"],
        ["workspace_id", "id"],
    )
    op.create_index(op.f("ix_attachments_audience_id"), "attachments", ["audience_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT 1 FROM databases WHERE restricted_by IS NOT NULL LIMIT 1")):
        raise RuntimeError("Open the rows of every restricted database before going back")
    op.drop_index(op.f("ix_attachments_audience_id"), table_name="attachments")
    op.drop_constraint("fk_attachments_audience", "attachments", type_="foreignkey")
    op.drop_column("attachments", "audience_id")
    op.drop_index(op.f("ix_audiences_row_id"), table_name="audiences")
    op.drop_column("audiences", "row_id")
    op.drop_column("databases", "restricted_by")
