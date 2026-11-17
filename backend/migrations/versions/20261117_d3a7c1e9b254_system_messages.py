"""messaging: system messages

Revision ID: d3a7c1e9b254
Revises: b54792941b4c
Create Date: 2026-11-17 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d3a7c1e9b254"
down_revision: str | Sequence[str] | None = "b54792941b4c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WITH_SYSTEM = "author_kind IN ('person', 'bot', 'integration', 'assistant', 'system')"
_WITHOUT_SYSTEM = "author_kind IN ('person', 'bot', 'integration', 'assistant')"


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column("system_event", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.drop_constraint(op.f("ck_messages_author_kind"), "messages", type_="check")
    op.create_check_constraint(op.f("ck_messages_author_kind"), "messages", _WITH_SYSTEM)


def downgrade() -> None:
    op.execute("DELETE FROM messages WHERE author_kind = 'system'")
    op.drop_constraint(op.f("ck_messages_author_kind"), "messages", type_="check")
    op.create_check_constraint(op.f("ck_messages_author_kind"), "messages", _WITHOUT_SYSTEM)
    op.drop_column("messages", "system_event")
