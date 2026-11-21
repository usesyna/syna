"""preserve historical inputs and project batch progress

Revision ID: 53845049b3b1
Revises: e47cf5cdfbd7
Create Date: 2026-11-21 13:56:09.409469

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "53845049b3b1"
down_revision: str | Sequence[str] | None = "e47cf5cdfbd7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _freeze_turn_inputs() -> None:
    # Follow-ups can carry an earlier answer's inputs. Use the earliest use of a
    # root in this conversation when checking whether its generation survived.
    op.execute("""
        CREATE TEMP TABLE legacy_turn_inputs ON COMMIT DROP AS
        WITH roots AS (
            SELECT t.id AS turn_id, t.conversation_id, t.created_at, root.id,
                NOT EXISTS (SELECT FROM jsonb_array_elements(t.sources) s
                    WHERE s->>'item_id'=root.id::text AND s ? 'input_ids') AS missing
            FROM ask_turns t CROSS JOIN LATERAL (
                SELECT unnest(t.item_ids) AS id
                UNION SELECT (s->>'item_id')::uuid FROM jsonb_array_elements(t.sources) s
            ) root
        ), uses AS (
            SELECT roots.*, min(created_at) OVER (PARTITION BY conversation_id,id) AS first_use,
                -- A newer citation can coexist with inherited, older answer text.
                bool_or(missing) OVER (
                    PARTITION BY conversation_id,id ORDER BY created_at
                    RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                ) AS needs_history
            FROM roots
        )
        SELECT u.turn_id, u.id, deps.ids,
            CASE WHEN m.kind = 'fact' THEN
                m.updated_at <= cited.read_after AND cardinality(deps.ids) > 0
                AND NOT EXISTS (
                    SELECT FROM memory_fact_evidence e JOIN memory_items src ON src.id=e.source_id
                    WHERE e.fact_id=m.id
                      AND (e.created_at > cited.read_after OR e.content_hash <> src.content_hash)
                )
            ELSE
                p.id IS NOT NULL AND (p.version=0 OR p.updated_at <= cited.read_after)
                AND p.updated_at <= u.first_use
                AND (m.id IS NULL OR
                     (m.source_updated_at = p.updated_at
                      AND (p.version=0 OR m.updated_at <= cited.read_after)))
                AND NOT EXISTS (
                    SELECT FROM automation_page_blocks b WHERE b.page_id=p.id
                    AND (cited.read_after IS NULL OR b.created_at > cited.read_after
                         OR b.generated_at > cited.read_after
                         OR (b.generated_at IS NOT NULL AND cardinality(b.input_ids)=0))
                )
            END AND NOT EXISTS (
                -- A nested generation may have changed before the outer block was written.
                SELECT FROM memory_items src
                WHERE src.id=ANY(deps.ids) AND src.kind IN ('page','fact')
            ) AS known
        FROM uses u
        LEFT JOIN memory_items m ON m.id=u.id
        LEFT JOIN pages p ON p.id=CASE
            WHEN m.kind='page' AND m.source_type='page' THEN m.external_id::uuid ELSE u.id END
        -- Saving follows retrieval and can race a refresh. A surviving cited
        -- chunk existed before retrieval. The save timestamp alone cannot prove that.
        LEFT JOIN LATERAL (
            SELECT min(c.created_at) AS read_after
            FROM ask_turns first_turn CROSS JOIN jsonb_array_elements(first_turn.sources) s
            JOIN memory_chunks c ON c.id=(s->>'chunk_id')::uuid AND c.item_id=u.id
            WHERE first_turn.conversation_id=u.conversation_id AND first_turn.created_at=u.first_use
              AND s->>'item_id'=u.id::text AND c.created_at <= u.first_use
        ) cited ON true
        CROSS JOIN LATERAL (
            SELECT ARRAY(
                SELECT input_id FROM memory_inputs_of(m.id)
                UNION SELECT input_id FROM block_input_dependencies WHERE page_id=p.id
            ) AS ids
        ) deps
        WHERE (p.id IS NOT NULL OR m.kind='fact' OR (m.kind='page' AND m.source_type='page'))
          AND u.needs_history
    """)
    op.execute("CREATE INDEX ON legacy_turn_inputs (turn_id, id)")
    op.execute("""
        UPDATE ask_turns t SET
            item_ids=ARRAY(
                SELECT unnest(t.item_ids)
                UNION SELECT unnest(d.ids) FROM legacy_turn_inputs d
                WHERE d.turn_id=t.id AND d.known
            ),
            unknown_input_ids=ARRAY(
                SELECT d.id FROM legacy_turn_inputs d WHERE d.turn_id=t.id AND d.known IS NOT TRUE
            ),
            sources=COALESCE((
                SELECT jsonb_agg(CASE WHEN d.known AND cardinality(d.ids)>0
                    THEN s || jsonb_build_object('input_ids',ARRAY(
                        SELECT unnest(d.ids)
                        UNION SELECT value::uuid FROM jsonb_array_elements_text(s->'input_ids')
                    )) ELSE s END ORDER BY pos)
                FROM jsonb_array_elements(t.sources) WITH ORDINALITY AS src(s,pos)
                LEFT JOIN legacy_turn_inputs d ON d.turn_id=t.id AND d.id=(s->>'item_id')::uuid
            ), '[]'::jsonb)
        WHERE EXISTS (SELECT FROM legacy_turn_inputs d WHERE d.turn_id=t.id)
    """)


def upgrade() -> None:
    op.create_table(
        "automation_batch_cursors",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("rule_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("cursor_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cursor_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_automation_batch_cursors_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"],
            ["automation_rules.id"],
            name=op.f("fk_automation_batch_cursors_rule_id_automation_rules"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_batch_cursors")),
        sa.UniqueConstraint(
            "rule_id", "project_id", name=op.f("uq_automation_batch_cursors_rule_id_project_id")
        ),
    )
    op.add_column(
        "ask_turns",
        sa.Column(
            "unknown_input_ids",
            postgresql.ARRAY(sa.Uuid()),
            server_default=sa.text("'{}'::uuid[]"),
            nullable=False,
        ),
    )
    _freeze_turn_inputs()
    # Old releases marked superseded verification notices as read. Only the
    # most recent delivery to the current owner can belong to the current expiry.
    op.execute("""
        DELETE FROM notifications n WHERE n.kind='page_verification_expired' AND n.id NOT IN (
            SELECT DISTINCT ON (p.id) current.id
            FROM pages p JOIN notifications current ON current.source_id=p.id
            WHERE current.kind='page_verification_expired' AND current.user_id=p.owner_id
              AND p.verification_notified_at IS NOT NULL AND current.created_at >= p.verified_at
            ORDER BY p.id, current.created_at DESC, current.id DESC
        )
    """)
    # A pre-upgrade global checkpoint may already have passed an inactive project.
    op.execute("""
        INSERT INTO automation_batch_cursors(rule_id,project_id,cursor_at,cursor_id)
        SELECT r.id, p.id, r.created_at - interval '7 days', '00000000-0000-0000-0000-000000000000'
        FROM automation_rules r JOIN projects p ON p.workspace_id=r.workspace_id
        WHERE r.project_id IS NULL AND r.batch_cursor_at IS NOT NULL AND p.trashed_at IS NOT NULL
    """)


def downgrade() -> None:
    # The older reader cannot enforce unknown provenance. Keep its output safe.
    op.execute("""
        UPDATE ask_turns t SET answer=NULL, query=NULL, provenance=NULL,
            sources=COALESCE((SELECT jsonb_agg(s ORDER BY pos)
                FROM jsonb_array_elements(t.sources) WITH ORDINALITY AS src(s,pos)
                WHERE (s->>'item_id')::uuid <> ALL(t.unknown_input_ids)), '[]'::jsonb),
            steps=COALESCE((SELECT jsonb_agg(s - 'summary' ORDER BY pos)
                FROM jsonb_array_elements(t.steps) WITH ORDINALITY AS step(s,pos)), '[]'::jsonb)
        WHERE cardinality(unknown_input_ids)>0
    """)
    op.drop_column("ask_turns", "unknown_input_ids")
    op.drop_table("automation_batch_cursors")
