"""rewrite mirrors holding assistant answers

Answers of the assistant are no longer mirrored into the memory. Every
conversation that has one and has items in the memory is marked to have its
items written again (the mirror's sweeper picks the mark up); the rebuild
removes them with what was derived from them, as for any rebuild.

Revision ID: 91df871d6274
Revises: 6bad7b2e2643
Create Date: 2026-11-17 17:03:26.636823

"""

from collections.abc import Sequence

from alembic import op

revision: str = "91df871d6274"
down_revision: str | Sequence[str] | None = "6bad7b2e2643"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


MARK = """
UPDATE conversations AS conversation
SET memory_rebuild_requested_at = now()
WHERE conversation.memory_rebuild_requested_at IS NULL
  AND EXISTS (
    SELECT 1 FROM messages AS message
    WHERE message.conversation_id = conversation.id
      AND message.author_kind = 'assistant'
      AND message.deleted_at IS NULL
      AND message.body <> ''
  )
  AND EXISTS (
    SELECT 1 FROM memory_items AS item
    WHERE item.connection_id = conversation.id AND item.source_type = 'messaging'
  )
"""


def upgrade() -> None:
    op.execute(MARK)


def downgrade() -> None:
    pass
