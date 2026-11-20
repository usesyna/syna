"""ask agent turns

Revision ID: 996a45f227e1
Revises: 3e054016eaa6
Create Date: 2026-11-20 16:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "996a45f227e1"
down_revision: str | Sequence[str] | None = "3e054016eaa6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_ask_turns_mode"), "ask_turns", type_="check")
    op.create_check_constraint(
        op.f("ck_ask_turns_mode"), "ask_turns", "mode IN ('answer', 'sources_only', 'agent')"
    )
    op.add_column(
        "ask_turns",
        sa.Column(
            "steps",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("ask_turns", "steps")
    op.execute("DELETE FROM ask_turns WHERE mode = 'agent'")
    op.drop_constraint(op.f("ck_ask_turns_mode"), "ask_turns", type_="check")
    op.create_check_constraint(
        op.f("ck_ask_turns_mode"), "ask_turns", "mode IN ('answer', 'sources_only')"
    )
