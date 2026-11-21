"""Correct historical fact reviews and version the changes feed.

Downgrade leaves reopened facts pending and their verification cleared. Returning
facts to review is safe, and evidence hashes are preserved in both directions.

Revision ID: be6e6f13dae8
Revises: 9767ee78e747
Create Date: 2026-11-21 12:42:52.634371

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "be6e6f13dae8"
down_revision: str | Sequence[str] | None = "9767ee78e747"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("memory_items", "pages", "whiteboards")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE recent_changes_feed (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            generation text NOT NULL DEFAULT replace(gen_random_uuid()::text, '-', '')
        )
        """
    )
    op.execute("INSERT INTO recent_changes_feed DEFAULT VALUES")
    # The previous revision can have queued stamps in the same migration transaction.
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
                    created_change_seq = CASE WHEN $3 THEN $1 ELSE created_change_seq END
                 WHERE id = $4', TG_TABLE_SCHEMA, TG_TABLE_NAME
            ) USING position, published_at, TG_OP = 'INSERT', NEW.id;
            RETURN NULL;
        END
        $$
        """
    )
    for table in TABLES:
        op.add_column(table, sa.Column("change_at", sa.DateTime(timezone=True), nullable=True))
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

    # Include approvals or verifications cleared by the preceding provenance repair
    # when the fact has stayed as that revision left it.
    op.execute(
        """
        WITH reopened AS (
            UPDATE memory_items fact
            SET review_status = 'pending', verified = false, verified_by_id = NULL,
                verified_at = NULL, evidence_changed = true, evidence_needs_confirmation = true,
                updated_at = statement_timestamp()
            WHERE fact.kind = 'fact'
              AND (
                  fact.review_status = 'approved' OR fact.verified OR EXISTS (
                      SELECT 1 FROM fact_review_backfill saved
                      WHERE saved.item_id = fact.id AND saved.repaired_at = fact.updated_at
                        AND (saved.previous ->> 'review_status' = 'approved'
                             OR saved.previous ->> 'verified' = 'true')
                  )
              )
              AND EXISTS (
                  SELECT 1 FROM audit_events audit
                  WHERE audit.workspace_id = fact.workspace_id AND audit.target_id = fact.id::text
                    AND audit.target_type = 'memory_item' AND audit.outcome = 'success'
                    AND audit.actor_token_id IS NOT NULL
                    AND (
                        audit.action IN ('memory_item.create', 'memory_item.update',
                                         'memory_item.approve', 'memory_item.verify')
                        OR (audit.action = 'memory_item.reject'
                            AND audit.metadata -> 'edited' ?| ARRAY['title', 'body'])
                    )
              )
            RETURNING fact.id, fact.workspace_id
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
        op.drop_column(table, "change_at")
    op.execute("DROP FUNCTION publish_recent_change()")
    op.drop_column("memory_items", "evidence_needs_confirmation")
    op.execute("DROP TABLE recent_changes_feed")
