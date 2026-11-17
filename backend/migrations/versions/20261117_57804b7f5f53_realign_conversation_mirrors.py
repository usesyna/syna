"""realign conversation mirrors

The memory items that mirror a conversation could have their level changed on
their own. Items of a channel below its level are raised back to it at once,
with the facts derived from them; every other difference from the conversation
has its items written again by the mirror job (the sweeper picks the mark up).

Revision ID: 57804b7f5f53
Revises: c951feaac50b
Create Date: 2026-11-17 10:07:06.500478

"""

from collections.abc import Sequence

from alembic import op

revision: str = "57804b7f5f53"
down_revision: str | Sequence[str] | None = "c951feaac50b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RAISE_ITEMS = """
UPDATE memory_items AS item
SET level_rank = conversation.level_rank
FROM conversations AS conversation
WHERE item.connection_id = conversation.id
  AND item.source_type = 'messaging'
  AND conversation.kind = 'channel'
  AND item.level_rank < conversation.level_rank
"""

RAISE_FACTS = """
UPDATE memory_items AS fact
SET level_rank = evidence.top
FROM (
    SELECT evidence_row.fact_id, max(source.level_rank) AS top
    FROM memory_fact_evidence AS evidence_row
    JOIN memory_items AS source ON source.id = evidence_row.source_id
    WHERE source.source_type = 'messaging'
    GROUP BY evidence_row.fact_id
) AS evidence
WHERE fact.id = evidence.fact_id AND fact.level_rank < evidence.top
"""

MARK_DRIFTED = """
UPDATE conversations AS conversation
SET memory_rebuild_requested_at = now()
WHERE conversation.memory_rebuild_requested_at IS NULL
  AND EXISTS (
    SELECT 1 FROM memory_items AS item
    WHERE item.connection_id = conversation.id
      AND item.source_type = 'messaging'
      AND (
        item.audience_id IS DISTINCT FROM
            CASE WHEN conversation.is_private THEN conversation.audience_id END
        OR (
            conversation.kind = 'channel'
            AND (
                item.level_rank <> conversation.level_rank
                OR item.project_id <> conversation.project_id
            )
        )
      )
  )
"""


def upgrade() -> None:
    op.execute(RAISE_ITEMS)
    op.execute(RAISE_FACTS)
    op.execute(MARK_DRIFTED)


def downgrade() -> None:
    pass
