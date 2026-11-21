"""Repair historical token fact reviews and publish feed timestamps.

Downgrade keeps repaired facts pending and preserves their evidence pins.

Revision ID: 64caded51bf3
Revises: be6e6f13dae8
Create Date: 2026-11-21 13:10:13.850612

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "64caded51bf3"
down_revision: str | Sequence[str] | None = "be6e6f13dae8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("memory_items", "pages", "whiteboards")


def upgrade() -> None:
    # The preceding revisions can have queued stamps in the migration transaction.
    op.execute("SET CONSTRAINTS stamp_recent_change IMMEDIATE")
    op.add_column(
        "memory_items",
        sa.Column(
            "evidence_needs_confirmation",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.execute(
        """
        CREATE FUNCTION publish_recent_change() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            position bigint;
            published_at timestamptz;
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtextextended('syna.recent_changes', 0));
            position := nextval('recent_changes_seq');
            published_at := clock_timestamp();
            EXECUTE format(
                'UPDATE %I.%I SET change_seq = $1, change_at = $2,
                    created_change_seq = CASE WHEN $3 THEN $1 ELSE created_change_seq END,
                    created_change_at = CASE WHEN $3 THEN $2 ELSE created_change_at END
                 WHERE id = $4', TG_TABLE_SCHEMA, TG_TABLE_NAME
            ) USING position, published_at, TG_OP = 'INSERT', NEW.id;
            RETURN NULL;
        END
        $$
        """
    )
    for table in TABLES:
        op.add_column(table, sa.Column("change_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(
            table, sa.Column("created_change_at", sa.DateTime(timezone=True), nullable=True)
        )
        op.execute(f"DROP TRIGGER stamp_recent_change ON {table}")
        op.execute(
            f"""
            CREATE CONSTRAINT TRIGGER stamp_recent_change
            AFTER INSERT ON {table}
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            EXECUTE FUNCTION publish_recent_change()
            """
        )
        op.execute(
            f"""
            CREATE CONSTRAINT TRIGGER stamp_recent_change_update
            AFTER UPDATE OF updated_at ON {table}
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            WHEN (OLD.updated_at IS DISTINCT FROM NEW.updated_at)
            EXECUTE FUNCTION publish_recent_change()
            """
        )
    # Existing cursors were sorted by the row timestamps.
    op.execute("UPDATE recent_changes_feed SET generation = DEFAULT")
    op.execute(
        """
        WITH reopened AS (
            UPDATE memory_items fact
            SET review_status = 'pending', verified = false, verified_by_id = NULL,
                verified_at = NULL, evidence_changed = true, evidence_needs_confirmation = true,
                updated_at = statement_timestamp()
            WHERE fact.kind = 'fact'
              AND EXISTS (
                  SELECT 1 FROM audit_events audit
                  WHERE audit.workspace_id = fact.workspace_id AND audit.target_id = fact.id::text
                    AND audit.target_type = 'memory_item' AND audit.outcome = 'success'
                    AND audit.actor_token_id IS NOT NULL
                    AND audit.action IN ('memory_item.create', 'memory_item.update',
                                         'memory_item.approve', 'memory_item.reject',
                                         'memory_item.verify')
              )
            RETURNING fact.id, fact.workspace_id
        ), restored_pins AS (
            -- The earlier repair saved each pin it blanked. A browser verification
            -- may already have replaced the blank pin with a new confirmation.
            UPDATE memory_fact_evidence link SET content_hash = pin.value
            FROM reopened fact
            JOIN fact_review_followup_backfill saved ON saved.item_id = fact.id
            CROSS JOIN LATERAL jsonb_each_text(saved.previous -> 'evidence_hashes') pin
            WHERE link.fact_id = fact.id AND link.id = pin.key::uuid AND link.content_hash = ''
        )
        INSERT INTO audit_events (workspace_id, target_type, target_id, action, outcome, metadata)
        SELECT workspace_id, 'memory_item', id::text, 'memory_item.correct_historical_review',
               'success', jsonb_build_object(
                   'review_status', 'pending', 'evidence_needs_confirmation', true
               )
        FROM reopened
        """
    )


def downgrade() -> None:
    op.execute("SET CONSTRAINTS stamp_recent_change, stamp_recent_change_update IMMEDIATE")
    for table in reversed(TABLES):
        op.execute(f"DROP TRIGGER stamp_recent_change_update ON {table}")
        op.execute(f"DROP TRIGGER stamp_recent_change ON {table}")
        op.execute(
            f"""
            CREATE CONSTRAINT TRIGGER stamp_recent_change
            AFTER INSERT OR UPDATE OF updated_at ON {table}
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            EXECUTE FUNCTION stamp_recent_change()
            """
        )
        op.drop_column(table, "created_change_at")
        op.drop_column(table, "change_at")
    op.execute("DROP FUNCTION publish_recent_change()")
    op.drop_column("memory_items", "evidence_needs_confirmation")
    op.execute("UPDATE recent_changes_feed SET generation = DEFAULT")
