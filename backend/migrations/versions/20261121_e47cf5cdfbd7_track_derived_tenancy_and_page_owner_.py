"""track derived tenancy and page owner assignments

Revision ID: e47cf5cdfbd7
Revises: ee6734709538
Create Date: 2026-11-21 13:25:24.106766

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e47cf5cdfbd7"
down_revision: str | Sequence[str] | None = "ee6734709538"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_item_inputs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("input_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["id"],
            ["memory_items.id"],
            name=op.f("fk_memory_item_inputs_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_item_inputs")),
    )
    op.add_column("pages", sa.Column("owner_assignment_id", sa.Uuid(), nullable=True))
    # Walk a single item's upstream edges. UNION terminates cycles between mirrors.
    op.execute("""
        CREATE FUNCTION memory_inputs_of(root uuid)
        RETURNS TABLE(input_id uuid, project_id uuid) LANGUAGE sql STABLE STRICT ROWS 8 AS $$
            WITH RECURSIVE inputs(id) AS (
                VALUES (root)
                UNION
                SELECT edge.id FROM inputs
                CROSS JOIN LATERAL (
                    SELECT unnest(snapshot.input_ids) FROM memory_item_inputs snapshot
                    WHERE snapshot.id = inputs.id
                    UNION ALL
                    SELECT unnest(block.input_ids)
                    FROM memory_items mirror JOIN automation_page_blocks block
                      ON block.page_id::text = mirror.external_id
                    WHERE mirror.id = inputs.id AND mirror.kind = 'page'
                    UNION ALL
                    SELECT evidence.source_id FROM memory_fact_evidence evidence
                    WHERE evidence.fact_id = inputs.id
                ) edge(id)
            )
            SELECT inputs.id, source.project_id FROM inputs
            LEFT JOIN memory_items source ON source.id = inputs.id
            WHERE inputs.id <> root
        $$
    """)
    op.execute("""
        CREATE VIEW memory_input_dependencies AS
        SELECT item.id AS item_id, deps.* FROM memory_items item
        CROSS JOIN LATERAL memory_inputs_of(item.id) deps
        WHERE item.kind IN ('page', 'fact')
    """)
    op.execute("""
        CREATE VIEW block_input_dependencies AS
        WITH direct AS (
            SELECT page_id, rule_id, unnest(input_ids) AS input_id FROM automation_page_blocks
        )
        SELECT direct.*, source.project_id FROM direct
        LEFT JOIN memory_items source ON source.id = direct.input_id
        UNION
        SELECT direct.page_id, direct.rule_id, deps.input_id, deps.project_id
        FROM direct JOIN memory_input_dependencies deps ON deps.item_id = direct.input_id
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE workspaces, projects IN SHARE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT FROM block_input_dependencies deps
                JOIN pages page ON page.id = deps.page_id
                JOIN projects source ON source.id = deps.project_id
                JOIN projects destination ON destination.id = page.project_id
                WHERE source.trashed_at IS NOT NULL AND destination.trashed_at IS NULL
            ) THEN
                RAISE EXCEPTION 'Restore or purge dependent project trash before downgrading';
            END IF;
        END $$
    """)
    op.execute("DROP VIEW block_input_dependencies")
    op.execute("DROP VIEW memory_input_dependencies")
    op.execute("DROP FUNCTION memory_inputs_of(uuid)")
    op.drop_column("pages", "owner_assignment_id")
    op.drop_table("memory_item_inputs")
