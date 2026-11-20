"""text size of the interface

Revision ID: 9bd7c62e7f68
Revises: 9cdc2a288356
Create Date: 2026-11-20 16:22:40.647472

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9bd7c62e7f68"
down_revision: str | Sequence[str] | None = "9cdc2a288356"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("text_size", sa.Integer(), server_default=sa.text("100"), nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_users_text_size_known"), "users", "text_size IN (90, 100, 110, 125)"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_users_text_size_known"), "users", type_="check")
    op.drop_column("users", "text_size")
