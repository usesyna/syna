"""Remember the idempotency keys of MCP writes, to answer a retry with the first result.

Revision ID: d8e68ce4ff2d
Revises: e65ee18b7d27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d8e68ce4ff2d"
down_revision: str | Sequence[str] | None = "e65ee18b7d27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mcp_idempotency_keys",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("token_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("tool", sa.String(length=120), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["token_id"],
            ["personal_access_tokens.id"],
            name=op.f("fk_mcp_idempotency_keys_token_id_personal_access_tokens"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_idempotency_keys")),
        sa.UniqueConstraint("token_id", "key", name=op.f("uq_mcp_idempotency_keys_token_id_key")),
    )


def downgrade() -> None:
    op.drop_table("mcp_idempotency_keys")
