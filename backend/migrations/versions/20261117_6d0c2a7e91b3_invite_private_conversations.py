"""guest invitations remember which of their channels were private when made

Revision ID: 6d0c2a7e91b3
Revises: 3819fa160a54
Create Date: 2026-11-17 18:10:00.000000

Pending invitations get an empty list: on acceptance they skip every channel that is
private by then.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "6d0c2a7e91b3"
down_revision: str | Sequence[str] | None = "3819fa160a54"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "invites",
        sa.Column(
            "private_conversation_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("invites", "private_conversation_ids")
