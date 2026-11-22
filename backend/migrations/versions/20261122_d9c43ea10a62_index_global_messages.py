"""Index account-wide message history and direct conversation lookup.

Revision ID: d9c43ea10a62
Revises: b14988f9832e
"""

from alembic import op

revision = "d9c43ea10a62"
down_revision = "b14988f9832e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Both tables are small: a plain build inside the migration transaction keeps the
    # upgrade all-or-nothing, and the inherited lock timeout fails it fast under load.
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_messages_conversation_time "
        "ON messages (conversation_id, created_at, id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_conversations_direct_key "
        "ON conversations (direct_key) WHERE direct_key IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_conversations_direct_key")
    op.execute("DROP INDEX IF EXISTS ix_messages_conversation_time")
