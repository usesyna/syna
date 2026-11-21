"""Index account-wide message history and direct conversation lookup.

Revision ID: d9c43ea10a62
Revises: 293f75cd8af6
"""

from alembic import op

revision = "d9c43ea10a62"
down_revision = "b14988f9832e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_messages_conversation_time "
            "ON messages (conversation_id, created_at, id)"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_conversations_direct_key "
            "ON conversations (direct_key) WHERE direct_key IS NOT NULL"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_conversations_direct_key")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_messages_conversation_time")
