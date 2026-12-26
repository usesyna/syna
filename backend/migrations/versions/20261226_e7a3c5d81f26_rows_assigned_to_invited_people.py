"""Who accepted an invitation, and how many things were waiting for them.

Revision ID: e7a3c5d81f26
Revises: c6f2d9a57b48
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7a3c5d81f26"
down_revision: str | Sequence[str] | None = "c6f2d9a57b48"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column("invites", sa.Column("accepted_by_id", sa.Uuid(), nullable=True))
    op.add_column(
        "invites", sa.Column("assigned_count", sa.Integer(), server_default="0", nullable=False)
    )
    op.create_foreign_key(
        op.f("fk_invites_accepted_by_id_users"),
        "invites",
        "users",
        ["accepted_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_invites_accepted_by_id"), "invites", ["accepted_by_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_invites_accepted_by_id"), table_name="invites")
    op.drop_constraint(op.f("fk_invites_accepted_by_id_users"), "invites", type_="foreignkey")
    op.drop_column("invites", "assigned_count")
    op.drop_column("invites", "accepted_by_id")
