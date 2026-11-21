"""Preserve the inputs of derived channel messages.

Revision ID: b85f571b1a78
Revises: fad6561e1dc0
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b85f571b1a78"
down_revision: str | Sequence[str] | None = "fad6561e1dc0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Only a mirror and living blocks already in place when the question was asked
    # can establish its historical inputs. Unknown generations use the existing
    # null representation. Plain inputs are already recorded.
    op.execute("""
        WITH roots AS (
            SELECT r.id AS request_id, m.id, d.ids,
                p.id IS NOT NULL AND p.updated_at <= r.created_at
                AND m.updated_at <= r.created_at AND m.source_updated_at = p.updated_at
                AND NOT EXISTS (
                    SELECT FROM automation_page_blocks b WHERE b.page_id=p.id AND
                        (b.created_at > r.created_at OR b.generated_at > r.created_at OR
                         (b.generated_at IS NOT NULL AND cardinality(b.input_ids)=0))
                )
                AND NOT EXISTS (
                    SELECT FROM jsonb_path_query(p.content_json,
                        '$.** ? (@.type == "livingBlock")') block
                    WHERE NOT EXISTS (
                        SELECT FROM automation_page_blocks b WHERE b.page_id=p.id
                          AND b.rule_id::text=block#>>'{attrs,ruleId}'
                          AND b.content_hash=block#>>'{attrs,contentHash}'
                    )
                )
                AND NOT EXISTS (
                    SELECT FROM unnest(d.ids) AS ids(input_id)
                    LEFT JOIN memory_items src ON src.id=ids.input_id
                    WHERE src.id IS NULL OR src.kind IN ('page','fact')
                ) AS known
            FROM assistant_requests r
            JOIN memory_items m ON m.id=ANY(r.item_ids)
            LEFT JOIN pages p ON m.kind='page' AND m.source_type='page'
                             AND p.id::text=m.external_id
            CROSS JOIN LATERAL (
                SELECT ARRAY(SELECT input_id FROM memory_inputs_of(m.id)) AS ids
            ) d
            WHERE r.outcome='answered'
              AND (m.kind='fact' OR (m.kind='page' AND m.source_type='page'))
        ), updates AS (
            SELECT request_id, bool_and(known IS TRUE) AS known
            FROM roots GROUP BY request_id
        )
        UPDATE assistant_requests r SET item_ids=CASE WHEN u.known THEN ARRAY(
            SELECT unnest(r.item_ids)
            UNION SELECT unnest(roots.ids) FROM roots WHERE roots.request_id=r.id
        ) END
        FROM updates u WHERE u.request_id=r.id
    """)
    # Old automation posts were either a single reference or a digest with a bold
    # heading. A digest's citations alone cannot prove everything that was read.
    op.execute("""
        UPDATE messages SET integration=integration || jsonb_build_object('input_ids', NULL)
        WHERE author_kind='integration' AND integration->>'source' LIKE 'automation:%'
          AND body LIKE '**%' AND NOT (integration ? 'input_ids')
    """)
    op.execute("""
        UPDATE realtime_events e SET recipients=e.recipients ||
            jsonb_build_object('kind', 'derived_message', 'id', m.id)
        FROM messages m WHERE e.subject='message:' || m.id::text
          AND (m.author_kind='assistant' OR m.integration ? 'input_ids')
    """)


def downgrade() -> None:
    # An older stream cannot check these events' sources. Clients reload them over HTTP.
    op.execute("DELETE FROM realtime_events WHERE recipients->>'kind'='derived_message'")
