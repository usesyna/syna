"""messaging: single token option for conversations

Revision ID: f522f9d50a80
Revises: 1bb4ea22427c
Create Date: 2026-11-17 02:52:08.152281

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f522f9d50a80"
down_revision: str | Sequence[str] | None = "1bb4ea22427c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The option exists once, as include_conversations: a token that had the
    # other one keeps what it reached.
    op.execute("UPDATE personal_access_tokens SET include_conversations = true WHERE conversations")
    op.drop_column("personal_access_tokens", "conversations")


def downgrade() -> None:
    op.add_column(
        "personal_access_tokens",
        sa.Column("conversations", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.execute("UPDATE personal_access_tokens SET conversations = true WHERE include_conversations")
