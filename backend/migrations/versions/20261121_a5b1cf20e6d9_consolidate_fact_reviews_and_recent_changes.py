"""Consolidate fact review repair and recent changes publication.

Revision ID: a5b1cf20e6d9
Revises: 1a8e679fd821

Downgrade refuses while facts require evidence confirmation or retain review
decisions recorded since the repair. Without a cutoff, existing decisions and
approvals or verifications are protected because their age is unknown.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a5b1cf20e6d9"
down_revision: str | Sequence[str] | None = "1a8e679fd821"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("memory_items", "pages", "whiteboards")


def upgrade() -> None:
    op.execute("LOCK TABLE memory_items, pages, whiteboards IN ACCESS EXCLUSIVE MODE")
    op.execute("CREATE SEQUENCE IF NOT EXISTS recent_changes_seq AS bigint")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS recent_changes_feed (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            generation text NOT NULL DEFAULT replace(gen_random_uuid()::text, '-', '')
        )
        """
    )
    op.execute(
        """
        INSERT INTO recent_changes_feed (singleton) VALUES (true)
        ON CONFLICT (singleton) DO UPDATE SET generation = EXCLUDED.generation
        """
    )
    op.execute(
        """
        ALTER TABLE memory_items ADD COLUMN IF NOT EXISTS
            evidence_needs_confirmation boolean NOT NULL DEFAULT false
        """
    )
    # A writer takes the publication lock when its first deferred trigger fires.
    # Its remaining triggers reuse that time. Each row still receives a position.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION publish_recent_change() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            position bigint;
            published_at timestamptz;
        BEGIN
            published_at := nullif(current_setting('syna.recent_changes_published_at', true), '');
            IF published_at IS NULL THEN
                PERFORM pg_advisory_xact_lock(hashtextextended('syna.recent_changes', 0));
                published_at := clock_timestamp();
                PERFORM set_config('syna.recent_changes_published_at', published_at::text, true);
            END IF;
            position := nextval('recent_changes_seq');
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
        op.execute(f"DROP TRIGGER IF EXISTS stamp_recent_change ON {table}")
        op.execute(f"DROP TRIGGER IF EXISTS stamp_recent_change_update ON {table}")
        op.execute(
            f"""
            ALTER TABLE {table}
                ADD COLUMN IF NOT EXISTS change_seq bigint,
                ADD COLUMN IF NOT EXISTS created_change_seq bigint,
                ADD COLUMN IF NOT EXISTS change_at timestamptz,
                ADD COLUMN IF NOT EXISTS created_change_at timestamptz
            """
        )
        op.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_change_seq ON {table} (change_seq)")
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
        # An earlier schema recorded the latest publication time only.
        op.execute(
            f"""
            UPDATE {table} SET created_change_at = change_at
            WHERE created_change_at IS NULL AND change_at IS NOT NULL
              AND created_change_seq = change_seq
            """
        )
    op.execute("DROP FUNCTION IF EXISTS stamp_recent_change()")
    # A superseded repair blanked uncertain pins and saved the old values.
    # Restore any pins it still owns before dropping the legacy recovery tables.
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('fact_review_followup_backfill') IS NOT NULL THEN
                UPDATE memory_fact_evidence link SET content_hash = pin.value
                FROM fact_review_followup_backfill saved
                CROSS JOIN LATERAL jsonb_each_text(saved.previous -> 'evidence_hashes') pin
                WHERE link.fact_id = saved.item_id AND link.id = pin.key::uuid
                  AND link.content_hash = '';
            END IF;
        END
        $$
        """
    )
    op.execute("DROP TABLE IF EXISTS fact_review_followup_backfill")
    op.execute("DROP TABLE IF EXISTS fact_review_backfill")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS fact_review_repair (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            cutoff timestamptz NOT NULL
        )
        """
    )
    # The cutoff is recorded atomically with the repair. Replaying the migration
    # must preserve later reviews, including reviews of facts repaired here.
    op.execute(
        """
        WITH first_run AS (
            INSERT INTO fact_review_repair (singleton, cutoff) VALUES (true, clock_timestamp())
            ON CONFLICT (singleton) DO NOTHING
            RETURNING cutoff
        ), facts AS (
            SELECT id, workspace_id, origin, source_type, created_by_token_id, fact_text_authors,
                   first_run.cutoff
            FROM memory_items CROSS JOIN first_run WHERE kind = 'fact'
        ), fact_events AS (
            SELECT fact.id AS fact_id, audit.id, audit.action, audit.actor_user_id,
                   audit.actor_token_id, audit.created_at, audit.metadata
            FROM facts fact JOIN audit_events audit
              ON audit.target_id = fact.id::text AND audit.workspace_id = fact.workspace_id
            WHERE audit.target_type = 'memory_item' AND audit.outcome = 'success'
              AND audit.created_at < fact.cutoff
              AND audit.action IN (
                  'memory_item.create', 'memory_item.update', 'memory_item.approve',
                  'memory_item.reject', 'memory_item.verify', 'memory_item.unverify'
              )
        ), latest_edits AS (
            SELECT DISTINCT ON (ev.fact_id, field.name)
                ev.fact_id, field.name, ev.created_at, ev.actor_user_id, ev.actor_token_id
            FROM fact_events ev CROSS JOIN (VALUES ('title'), ('body')) field(name)
            WHERE (
                CASE ev.action
                    WHEN 'memory_item.update' THEN ev.metadata -> 'changed'
                    WHEN 'memory_item.approve' THEN ev.metadata -> 'edited'
                    WHEN 'memory_item.reject' THEN ev.metadata -> 'edited'
                END
            ) ? field.name
            ORDER BY ev.fact_id, field.name, ev.created_at DESC, ev.id DESC
        ), authors AS (
            SELECT edit.fact_id,
                   jsonb_object_agg(edit.name, jsonb_strip_nulls(jsonb_build_object(
                       'user_id', edit.actor_user_id, 'token_id', edit.actor_token_id
                   ))) FILTER (WHERE edit.actor_user_id IS NOT NULL) AS by_field
            FROM latest_edits edit
            GROUP BY edit.fact_id
        ), creation AS (
            SELECT DISTINCT ON (fact_id) fact_id, actor_token_id
            FROM fact_events WHERE action = 'memory_item.create'
            ORDER BY fact_id, created_at, id
        ), repairs AS (
            SELECT fact.id,
                   coalesce(fact.created_by_token_id,
                       CASE WHEN fact.origin = 'manual' AND fact.source_type = 'manual'
                            THEN creation.actor_token_id END) AS creator_token,
                   coalesce(authors.by_field, '{}'::jsonb) || fact.fact_text_authors AS text_authors
            FROM facts fact
            LEFT JOIN authors ON authors.fact_id = fact.id
            LEFT JOIN creation ON creation.fact_id = fact.id
        ), repaired AS (
            UPDATE memory_items fact
            SET origin = CASE WHEN fact.origin = 'manual' AND repairs.creator_token IS NOT NULL
                              THEN 'auto' ELSE fact.origin END,
                created_by_token_id = repairs.creator_token,
                fact_text_authors = repairs.text_authors,
                review_status = 'pending', verified = false, verified_by_id = NULL,
                verified_at = NULL, evidence_changed = true, evidence_needs_confirmation = true,
                updated_at = statement_timestamp()
            FROM repairs
            WHERE fact.id = repairs.id
              AND EXISTS (
                  SELECT 1 FROM fact_events ev WHERE ev.fact_id = fact.id
                    AND ev.actor_token_id IS NOT NULL
              )
              AND (fact.created_by_token_id IS DISTINCT FROM repairs.creator_token
                   OR fact.fact_text_authors IS DISTINCT FROM repairs.text_authors
                   OR (fact.origin = 'manual' AND repairs.creator_token IS NOT NULL)
                   OR fact.review_status IS DISTINCT FROM 'pending'
                   OR fact.verified OR fact.verified_by_id IS NOT NULL
                   OR fact.verified_at IS NOT NULL
                   OR NOT fact.evidence_changed OR NOT fact.evidence_needs_confirmation)
            RETURNING fact.id, fact.workspace_id
        )
        INSERT INTO audit_events (workspace_id, target_type, target_id, action, outcome, metadata)
        SELECT workspace_id, 'memory_item', id::text, 'memory_item.correct_historical_review',
               'success', jsonb_build_object(
                   'review_status', 'pending', 'evidence_needs_confirmation', true
               )
        FROM repaired
        """
    )
    op.execute(
        """
        UPDATE memory_items SET evidence_changed = true, updated_at = statement_timestamp()
        WHERE kind = 'fact' AND evidence_needs_confirmation AND NOT evidence_changed
        """
    )


def downgrade() -> None:
    op.execute("LOCK TABLE memory_items, pages, whiteboards IN ACCESS EXCLUSIVE MODE")
    op.execute(
        """
        DO $$
        DECLARE
            repair_cutoff timestamptz;
        BEGIN
            IF to_regclass('fact_review_repair') IS NOT NULL THEN
                SELECT cutoff INTO repair_cutoff FROM fact_review_repair;
            END IF;
            IF EXISTS (
                SELECT 1 FROM memory_items WHERE kind = 'fact' AND (
                    evidence_needs_confirmation OR (
                        repair_cutoff IS NULL
                        AND (review_status IN ('approved', 'rejected') OR verified)
                    )
                )
            ) OR EXISTS (
                SELECT 1 FROM memory_items fact JOIN audit_events audit
                  ON audit.workspace_id = fact.workspace_id AND audit.target_id = fact.id::text
                WHERE fact.kind = 'fact' AND audit.target_type = 'memory_item'
                  AND audit.outcome = 'success'
                  AND audit.created_at >= coalesce(repair_cutoff, '-infinity'::timestamptz)
                  AND audit.action IN (
                      'memory_item.approve', 'memory_item.reject',
                      'memory_item.verify', 'memory_item.unverify'
                  )
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade a5b1cf20e6d9 while protected fact reviews exist';
            END IF;
        END
        $$
        """
    )
    op.execute("SET CONSTRAINTS stamp_recent_change, stamp_recent_change_update IMMEDIATE")
    for table in reversed(TABLES):
        op.execute(f"DROP TRIGGER stamp_recent_change_update ON {table}")
        op.execute(f"DROP TRIGGER stamp_recent_change ON {table}")
        op.execute(f"DROP INDEX ix_{table}_change_seq")
        op.execute(
            f"""
            ALTER TABLE {table}
                DROP COLUMN created_change_at, DROP COLUMN change_at,
                DROP COLUMN created_change_seq, DROP COLUMN change_seq
            """
        )
    op.execute("DROP FUNCTION publish_recent_change()")
    op.execute("DROP SEQUENCE recent_changes_seq")
    op.execute("DROP TABLE recent_changes_feed")
    op.execute("ALTER TABLE memory_items DROP COLUMN evidence_needs_confirmation")
    op.execute("DROP TABLE IF EXISTS fact_review_repair")
