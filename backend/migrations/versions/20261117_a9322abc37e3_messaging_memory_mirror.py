"""messaging: memory mirror

Revision ID: a9322abc37e3
Revises: 6d7f1e86de6e
Create Date: 2026-11-17 03:32:42.441868

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a9322abc37e3"
down_revision: str | Sequence[str] | None = "6d7f1e86de6e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("audience_id", sa.Uuid(), nullable=True))
    op.add_column(
        "conversations",
        sa.Column("memory_rebuild_requested_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_conversations_memory_rebuild",
        "conversations",
        ["memory_rebuild_requested_at"],
        unique=False,
        postgresql_where=sa.text("memory_rebuild_requested_at IS NOT NULL"),
    )
    op.create_foreign_key(
        "fk_conversations_audience",
        "conversations",
        "audiences",
        ["workspace_id", "audience_id"],
        ["workspace_id", "id"],
    )
    op.add_column(
        "messages", sa.Column("memory_sync_requested_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "ix_messages_memory_sync",
        "messages",
        ["conversation_id", "memory_sync_requested_at"],
        unique=False,
        postgresql_where=sa.text("memory_sync_requested_at IS NOT NULL"),
    )

    # Private conversations that exist get their audience: exactly their members.
    bind = op.get_bind()
    private = bind.execute(sa.text("SELECT id FROM conversations WHERE is_private")).scalars()
    for conversation_id in private.all():
        audience_id = bind.execute(
            sa.text(
                "INSERT INTO audiences (workspace_id) "
                "SELECT workspace_id FROM conversations WHERE id = :conversation RETURNING id"
            ),
            {"conversation": conversation_id},
        ).scalar_one()
        ids = {"conversation": conversation_id, "audience": audience_id}
        bind.execute(
            sa.text(
                "INSERT INTO audience_members (workspace_id, audience_id, user_id) "
                "SELECT workspace_id, :audience, user_id FROM conversation_members "
                "WHERE conversation_id = :conversation"
            ),
            ids,
        )
        bind.execute(
            sa.text("UPDATE conversations SET audience_id = :audience WHERE id = :conversation"),
            ids,
        )
    # What was written before is mirrored by the sweeper of the marks.
    op.execute("UPDATE messages SET memory_sync_requested_at = now() WHERE deleted_at IS NULL")


def downgrade() -> None:
    # The audiences stay: memory items may carry them.
    op.drop_index(
        "ix_messages_memory_sync",
        table_name="messages",
        postgresql_where=sa.text("memory_sync_requested_at IS NOT NULL"),
    )
    op.drop_column("messages", "memory_sync_requested_at")
    op.drop_constraint("fk_conversations_audience", "conversations", type_="foreignkey")
    op.drop_index(
        "ix_conversations_memory_rebuild",
        table_name="conversations",
        postgresql_where=sa.text("memory_rebuild_requested_at IS NOT NULL"),
    )
    op.drop_column("conversations", "memory_rebuild_requested_at")
    op.drop_column("conversations", "audience_id")
