"""ask unanswered restrictions

Revision ID: 7a38ce85469d
Revises: 1d8fe48305b9
Create Date: 2026-11-17 11:09:25.210967

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7a38ce85469d"
down_revision: str | Sequence[str] | None = "1d8fe48305b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Answers voted down before their restrictions were kept. Nothing points from a turn to
# its entry: the turns are found again by scope and question, normalised as the code
# does. An entry gets the restrictions of those turns only when all of them are found
# with every item they relied on; otherwise it is left to the workspace owners and the
# admins whose clearance reaches the highest level of the workspace.
BACKFILL = r"""
UPDATE ask_unanswered AS u
SET admins_only = true,
    level_rank = coalesce(
        (SELECT max(l.rank) FROM confidentiality_levels AS l WHERE l.workspace_id = u.workspace_id),
        0
    )
WHERE u.kind = 'answered_badly';

WITH turns AS (
    SELECT u.id AS entry_id,
           t.id AS turn_id,
           coalesce(t.level_rank, 0) AS turn_rank,
           t.item_ids || ARRAY(
               SELECT (source ->> 'item_id')::uuid FROM jsonb_array_elements(t.sources) AS source
           ) AS items
    FROM ask_unanswered AS u
    JOIN ask_conversations AS c
      ON c.workspace_id = u.workspace_id AND c.project_id IS NOT DISTINCT FROM u.project_id
    JOIN ask_turns AS t ON t.conversation_id = c.id
    WHERE u.kind = 'answered_badly'
      AND t.feedback = 'down'
      AND t.outcome = 'answered'
      AND left(
          btrim(regexp_replace(lower(unaccent(t.question)), '(\W|_)+', ' ', 'g')), 500
      ) = u.normalized
),
dependencies AS (
    SELECT turns.entry_id, turns.turn_id, turns.turn_rank, m.id IS NULL AS missing,
           m.project_id, m.level_rank, m.audience_id
    FROM turns
    CROSS JOIN LATERAL unnest(turns.items) AS dependency(item_id)
    LEFT JOIN memory_items AS m ON m.id = dependency.item_id
),
derived AS (
    SELECT entry_id,
           count(DISTINCT turn_id) AS turns,
           bool_or(missing) AS missing,
           greatest(max(turn_rank), max(coalesce(level_rank, 0))) AS level_rank,
           coalesce(
               array_agg(DISTINCT project_id) FILTER (WHERE project_id IS NOT NULL), '{}'
           ) AS project_ids,
           coalesce(
               array_agg(DISTINCT audience_id) FILTER (WHERE audience_id IS NOT NULL), '{}'
           ) AS audience_ids
    FROM dependencies
    GROUP BY entry_id
)
UPDATE ask_unanswered AS u
SET level_rank = d.level_rank,
    project_ids = d.project_ids,
    audience_ids = d.audience_ids,
    admins_only = false
FROM derived AS d
WHERE d.entry_id = u.id AND NOT d.missing AND d.turns >= u.count;
"""


def upgrade() -> None:
    op.add_column(
        "ask_unanswered",
        sa.Column("level_rank", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    for name in ("project_ids", "audience_ids"):
        op.add_column(
            "ask_unanswered",
            sa.Column(
                name,
                postgresql.ARRAY(sa.Uuid()),
                server_default=sa.text("'{}'::uuid[]"),
                nullable=False,
            ),
        )
    op.add_column(
        "ask_unanswered",
        sa.Column("admins_only", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.execute(BACKFILL)


def downgrade() -> None:
    for name in ("admins_only", "audience_ids", "project_ids", "level_rank"):
        op.drop_column("ask_unanswered", name)
