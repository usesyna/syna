"""default rules leave conversations out

Revision ID: 1d8fe48305b9
Revises: d620cfdca566
Create Date: 2026-11-17 10:33:58.024999

"""

from collections.abc import Sequence

from alembic import op

revision: str = "1d8fe48305b9"
down_revision: str | Sequence[str] | None = "d620cfdca566"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


DEFAULTS = "('summarise_long_items', 'extract_facts', 'classify_by_type')"
EXCLUDED = "coalesce(nullif(conditions -> 'exclude_source_types', 'null'::jsonb), '[]'::jsonb)"


def upgrade() -> None:
    # Conversations are mirrored into the memory from now on. The rules shipped by default
    # leave them out, so that chatting never calls the model; nobody chose to include them.
    op.execute(
        f"""
        UPDATE automation_rules
        SET conditions = jsonb_set(
            conditions, '{{exclude_source_types}}', {EXCLUDED} || '["messaging"]'::jsonb
        )
        WHERE default_key IN {DEFAULTS} AND NOT {EXCLUDED} @> '["messaging"]'::jsonb
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        UPDATE automation_rules
        SET conditions = jsonb_set(
            conditions, '{{exclude_source_types}}', {EXCLUDED} - 'messaging'
        )
        WHERE default_key IN {DEFAULTS} AND {EXCLUDED} @> '["messaging"]'::jsonb
        """
    )
