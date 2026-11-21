"""preserve deferred items and legacy fact provenance

Revision ID: fad6561e1dc0
Revises: 53845049b3b1
Create Date: 2026-11-21 14:15:03.756051

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "fad6561e1dc0"
down_revision: str | Sequence[str] | None = "53845049b3b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "automation_deferred_items",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("rule_id", sa.Uuid(), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["memory_items.id"],
            name=op.f("fk_automation_deferred_items_item_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"],
            ["automation_rules.id"],
            name=op.f("fk_automation_deferred_items_rule_id_automation_rules"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_deferred_items")),
        sa.UniqueConstraint(
            "rule_id", "item_id", name=op.f("uq_automation_deferred_items_rule_id_item_id")
        ),
    )
    op.add_column(
        "memory_item_inputs",
        sa.Column("unknown", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )

    # Evidence captures a mirror's hash at creation (or verification). Only use its
    # bindings if the original generation still exists and predates the fact.
    # Plain source items have no upstream edges. Facts cannot be evidence.
    op.execute("""
        WITH evidence AS (
            SELECT f.id, e.source_id, f.evidence_lost, snapshot.id IS NOT NULL AS frozen,
                CASE WHEN m.source_type = 'page' AND m.kind = 'page' THEN
                    e.created_at <= f.created_at AND p.updated_at <= f.created_at
                    AND m.updated_at <= f.created_at
                    AND m.source_updated_at = p.updated_at AND m.content_hash = e.content_hash
                    AND NOT EXISTS (
                        SELECT FROM automation_page_blocks b WHERE b.page_id=p.id AND
                          (b.created_at > f.created_at OR b.generated_at > f.created_at OR
                           (b.generated_at IS NOT NULL AND cardinality(b.input_ids)=0))
                    )
                    AND NOT EXISTS (
                        SELECT FROM jsonb_path_query(p.content_json,
                            '$.** ? (@.type == "livingBlock")') block
                        WHERE NOT EXISTS (
                            SELECT FROM automation_page_blocks b
                            WHERE b.page_id=p.id AND b.rule_id::text=block#>>'{attrs,ruleId}'
                              AND b.content_hash=block#>>'{attrs,contentHash}'
                        )
                    )
                    AND NOT EXISTS (
                        SELECT FROM memory_inputs_of(m.id) d LEFT JOIN memory_items src
                          ON src.id=d.input_id
                        WHERE src.id IS NULL OR src.kind IN ('page','fact')
                    )
                ELSE true END AS known
            FROM memory_items f LEFT JOIN memory_fact_evidence e ON e.fact_id=f.id
            LEFT JOIN memory_items m ON m.id=e.source_id
            LEFT JOIN pages p ON p.id=CASE WHEN m.kind='page' AND m.source_type='page'
                                           THEN m.external_id::uuid END
            LEFT JOIN memory_item_inputs snapshot ON snapshot.id=f.id
            WHERE f.kind='fact' AND (e.id IS NOT NULL OR f.evidence_lost)
        ), facts AS (
            SELECT id, bool_or(evidence_lost OR (NOT frozen AND known IS NOT TRUE)) AS unknown
            FROM evidence GROUP BY id
        ), edges AS (
            SELECT id, source_id AS input_id FROM evidence
            UNION SELECT s.id, unnest(s.input_ids) FROM memory_item_inputs s
                JOIN facts f ON f.id=s.id
            UNION SELECT e.id, d.input_id FROM evidence e
                CROSS JOIN LATERAL memory_inputs_of(e.source_id) d
                WHERE NOT e.frozen AND e.known
        )
        INSERT INTO memory_item_inputs(id,input_ids,unknown)
        SELECT f.id, COALESCE(array_agg(edges.input_id) FILTER (WHERE edges.input_id IS NOT NULL),
                              '{}'::uuid[]), f.unknown
        FROM facts f LEFT JOIN edges ON edges.id=f.id GROUP BY f.id,f.unknown
        ON CONFLICT (id) DO UPDATE SET input_ids=excluded.input_ids, unknown=excluded.unknown
    """)
    # A missing project already withholds an input in every reader of this view,
    # including readers of content derived from the fact in turn.
    op.execute("""
        CREATE OR REPLACE VIEW memory_input_dependencies AS
        SELECT item.id AS item_id, deps.input_id,
               CASE WHEN s.unknown THEN NULL ELSE deps.project_id END AS project_id
        FROM memory_items item CROSS JOIN LATERAL memory_inputs_of(item.id) deps
        LEFT JOIN memory_item_inputs s ON s.id=deps.input_id
        WHERE item.kind IN ('page','fact')
        UNION ALL SELECT id, id, NULL::uuid FROM memory_item_inputs WHERE unknown
    """)
    op.execute("""
        UPDATE pages p SET verification_notified_at=NULL
        WHERE verification_notified_at IS NOT NULL AND NOT EXISTS (
            SELECT FROM notifications n WHERE n.source_type='page' AND n.source_id=p.id
              AND n.kind='page_verification_expired' AND n.user_id=p.owner_id
        )
    """)


def downgrade() -> None:
    # Older versions withhold missing inputs. Preserve the quarantine in that
    # representation when rolling back to a reader without the explicit flag.
    op.execute(
        "UPDATE memory_item_inputs SET input_ids=array_append(input_ids, gen_random_uuid()) "
        "WHERE unknown"
    )
    op.execute("""
        CREATE OR REPLACE VIEW memory_input_dependencies AS
        SELECT item.id AS item_id, deps.* FROM memory_items item
        CROSS JOIN LATERAL memory_inputs_of(item.id) deps WHERE item.kind IN ('page','fact')
    """)
    op.drop_column("memory_item_inputs", "unknown")
    op.drop_table("automation_deferred_items")
