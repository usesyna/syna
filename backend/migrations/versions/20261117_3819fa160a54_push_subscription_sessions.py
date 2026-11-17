"""push subscriptions belong to the browser session that registered them

Revision ID: 3819fa160a54
Revises: b54792941b4c
Create Date: 2026-11-17 18:00:00.000000

Existing subscriptions have no session: they are removed, and people turn push
on again from their browser.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3819fa160a54"
down_revision: str | Sequence[str] | None = "b54792941b4c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DELETE FROM push_subscriptions")
    op.add_column("push_subscriptions", sa.Column("session_id", sa.Uuid(), nullable=False))
    op.create_index(
        op.f("ix_push_subscriptions_session_id"),
        "push_subscriptions",
        ["session_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_push_subscriptions_session_id_sessions"),
        "push_subscriptions",
        "sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_push_subscriptions_session_id_sessions"), "push_subscriptions", type_="foreignkey"
    )
    op.drop_index(op.f("ix_push_subscriptions_session_id"), table_name="push_subscriptions")
    op.drop_column("push_subscriptions", "session_id")
