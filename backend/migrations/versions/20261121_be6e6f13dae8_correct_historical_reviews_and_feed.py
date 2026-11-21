"""correct historical fact reviews and version the changes feed

Revision ID: be6e6f13dae8
Revises: 9767ee78e747
Create Date: 2026-11-21 12:42:52.634371

"""

from collections.abc import Sequence

from alembic import op

revision: str = "be6e6f13dae8"
down_revision: str | Sequence[str] | None = "9767ee78e747"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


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
    op.execute(
        "LOCK TABLE memory_items, memory_fact_evidence, projects IN SHARE ROW EXCLUSIVE MODE"
    )
    op.execute(
        """
        CREATE TABLE fact_review_followup_backfill (
            item_id uuid PRIMARY KEY REFERENCES memory_items (id) ON DELETE CASCADE,
            previous jsonb NOT NULL,
            repaired_at timestamptz NOT NULL
        )
        """
    )
    # The first repair already rebuilt current text authorship. Look separately at what
    # the token could approve then, and revisit rows the first repair reopened.
    op.execute(
        """
        WITH facts AS (
            SELECT fact.id, fact.workspace_id, fact.project_id, fact.source_type,
                   fact.created_by_user_id, fact.created_by_token_id, fact.review_status,
                   fact.verified, fact.verified_by_id, fact.verified_at,
                   fact.evidence_changed, fact.updated_at,
                   fact.review_status = 'approved' OR coalesce(
                       fact.review_status = 'pending' AND fact.updated_at = saved.repaired_at
                       AND saved.previous ->> 'review_status' = 'approved', false
                   ) AS was_approved
            FROM memory_items fact
            LEFT JOIN fact_review_backfill saved ON saved.item_id = fact.id
            WHERE fact.kind = 'fact'
        ), fact_events AS (
            SELECT fact.id AS fact_id, audit.*
            FROM facts fact JOIN audit_events audit
              ON audit.target_id = fact.id::text AND audit.workspace_id = fact.workspace_id
            WHERE audit.target_type = 'memory_item' AND audit.outcome = 'success'
              AND audit.action IN ('memory_item.create', 'memory_item.update',
                  'memory_item.approve', 'memory_item.reject', 'memory_item.verify')
        ), approvals AS (
            SELECT DISTINCT ON (fact_id) *
            FROM fact_events WHERE action = 'memory_item.approve'
            ORDER BY fact_id, created_at DESC, id DESC
        ), approval_text_edits AS (
            SELECT DISTINCT ON (edit.fact_id, field.name)
                   edit.fact_id, edit.actor_token_id, edit.actor_user_id
            FROM fact_events edit JOIN approvals approval ON approval.fact_id = edit.fact_id
            CROSS JOIN (VALUES ('title'), ('body')) field(name)
            WHERE approval.actor_token_id IS NOT NULL
              AND (edit.created_at, edit.id) < (approval.created_at, approval.id)
              AND (CASE edit.action
                       WHEN 'memory_item.update' THEN edit.metadata -> 'changed'
                       WHEN 'memory_item.approve' THEN edit.metadata -> 'edited'
                       WHEN 'memory_item.reject' THEN edit.metadata -> 'edited'
                   END) ? field.name
            ORDER BY edit.fact_id, field.name, edit.created_at DESC, edit.id DESC
        ), unchecked_token_writes AS (
            SELECT fact.id AS fact_id, fact.project_id, fact.workspace_id, ev.created_at
            FROM facts fact JOIN fact_events ev ON ev.fact_id = fact.id
            LEFT JOIN approvals approval ON approval.fact_id = fact.id
            WHERE fact.was_approved AND ev.actor_token_id IS NOT NULL
              AND (approval.id IS NULL
                   OR (ev.created_at, ev.id) > (approval.created_at, approval.id))
              AND (
                  (ev.action = 'memory_item.create' AND fact.source_type = 'manual'
                   AND ev.metadata ->> 'origin' = 'manual')
                  OR (ev.action = 'memory_item.update'
                      AND ev.metadata -> 'changed' ?| ARRAY['title', 'body'])
              )
        ), project_mode_changes AS (
            SELECT workspace_id, target_id, created_at, id,
                   metadata ->> 'from' AS old_mode, metadata ->> 'to' AS new_mode
            FROM audit_events
            WHERE action = 'project.change_fact_review_mode' AND target_type = 'project'
              AND outcome = 'success'
        ), queue_bypasses AS (
            SELECT DISTINCT write.fact_id
            FROM unchecked_token_writes write
            JOIN projects project ON project.id = write.project_id
            LEFT JOIN LATERAL (
                SELECT mode.new_mode FROM project_mode_changes mode
                WHERE mode.workspace_id = write.workspace_id
                  AND mode.target_id = write.project_id::text
                  AND mode.created_at <= write.created_at
                ORDER BY mode.created_at DESC, mode.id DESC LIMIT 1
            ) before ON true
            LEFT JOIN LATERAL (
                SELECT mode.old_mode FROM project_mode_changes mode
                WHERE mode.workspace_id = write.workspace_id
                  AND mode.target_id = write.project_id::text AND mode.created_at > write.created_at
                ORDER BY mode.created_at, mode.id LIMIT 1
            ) after ON before.new_mode IS NULL
            WHERE coalesce(before.new_mode, after.old_mode, project.fact_review_mode) = 'queue'
        ), latest_verifications AS (
            SELECT DISTINCT ON (fact_id) fact_id, created_at, actor_user_id, actor_token_id
            FROM fact_events WHERE action = 'memory_item.verify'
            ORDER BY fact_id, created_at DESC, id DESC
        ), human_verifications AS (
            SELECT fact_id, max(created_at) AS verified_at
            FROM fact_events WHERE action = 'memory_item.verify'
              AND actor_user_id IS NOT NULL AND actor_token_id IS NULL
            GROUP BY fact_id
        ), unknown_hashes AS (
            SELECT link.fact_id, jsonb_object_agg(link.id, link.content_hash) AS hashes
            FROM memory_fact_evidence link
            JOIN latest_verifications recent ON recent.fact_id = link.fact_id
            JOIN memory_items source ON source.id = link.source_id
            LEFT JOIN human_verifications human ON human.fact_id = link.fact_id
            CROSS JOIN LATERAL (
                SELECT greatest(link.created_at, human.verified_at) AS confirmed_at
            ) trusted
            WHERE recent.actor_token_id IS NOT NULL AND recent.created_at >= link.created_at
              -- The old endpoint overwrote each pin. Keep the known hashes where the
              -- source can be shown to have stayed unchanged since the last trusted pin.
              AND (source.updated_at > trusted.confirmed_at
                   OR source.content_hash <> link.content_hash
                   -- Connector updates can omit an item audit event. For audited updates,
                   -- check the event too: the row timestamp can predate a late writer.
                   OR (source.connection_id IS NOT NULL AND source.updated_at <> source.created_at)
                   OR EXISTS (
                       SELECT FROM audit_events edit
                       WHERE edit.workspace_id = source.workspace_id
                         AND edit.target_type = 'memory_item' AND edit.target_id = source.id::text
                         AND edit.action = 'memory_item.update' AND edit.outcome = 'success'
                         AND edit.created_at > trusted.confirmed_at
                         AND edit.metadata -> 'changed'
                             ?| ARRAY['title', 'body', 'url', 'labels', 'content']
                   ))
            GROUP BY link.fact_id
        ), decisions AS (
            SELECT fact.*, unknown.hashes,
                   coalesce(verification.actor_token_id IS NOT NULL AND fact.verified, false)
                       AS clear_verification,
                   CASE
                       WHEN NOT fact.was_approved THEN fact.review_status
                       WHEN unknown.fact_id IS NOT NULL THEN 'pending'
                       WHEN fact.verified AND verification.actor_token_id IS NULL
                            AND verification.actor_user_id IS NOT NULL THEN 'approved'
                       WHEN bypass.fact_id IS NOT NULL OR (
                           approval.actor_token_id IS NOT NULL AND (
                               approval.metadata -> 'edited' ?| ARRAY['title', 'body']
                               OR approval.actor_token_id = fact.created_by_token_id
                               OR (approval.actor_user_id = fact.created_by_user_id AND (
                                   fact.created_by_token_id IS NOT NULL
                                   OR fact.source_type IN ('mcp', 'assistant')
                               ))
                               OR EXISTS (
                                   SELECT FROM approval_text_edits edit
                                   WHERE edit.fact_id = fact.id
                                     AND edit.actor_user_id = approval.actor_user_id
                                     AND edit.actor_token_id IS NOT NULL
                               )
                           )
                       ) THEN 'pending'
                       ELSE 'approved'
                   END AS repaired_status
            FROM facts fact
            LEFT JOIN approvals approval ON approval.fact_id = fact.id
            LEFT JOIN queue_bypasses bypass ON bypass.fact_id = fact.id
            LEFT JOIN latest_verifications verification ON verification.fact_id = fact.id
            LEFT JOIN unknown_hashes unknown ON unknown.fact_id = fact.id
        ), saved AS (
            INSERT INTO fact_review_followup_backfill (item_id, previous, repaired_at)
            SELECT id, jsonb_build_object(
                'review_status', review_status,
                'verified', verified,
                'verified_by_id', verified_by_id,
                'verified_at', verified_at,
                'evidence_changed', evidence_changed,
                'updated_at', updated_at,
                'evidence_hashes', coalesce(hashes, '{}'::jsonb)
            ), statement_timestamp()
            FROM decisions
            WHERE repaired_status <> review_status OR clear_verification OR hashes IS NOT NULL
            RETURNING item_id, repaired_at
        ), flagged_evidence AS (
            -- An empty pin can never match a real SHA-256 hash. Evidence refreshes
            -- keep marking this link as changed until a person verifies it again.
            UPDATE memory_fact_evidence link SET content_hash = ''
            FROM unknown_hashes unknown JOIN saved ON saved.item_id = unknown.fact_id
            WHERE link.fact_id = unknown.fact_id AND unknown.hashes ? link.id::text
        ), repaired AS (
            UPDATE memory_items fact
            SET review_status = decision.repaired_status,
                verified = fact.verified
                    AND NOT (decision.clear_verification OR decision.repaired_status = 'pending'),
                verified_by_id = CASE
                    WHEN NOT (decision.clear_verification OR decision.repaired_status = 'pending')
                    THEN fact.verified_by_id END,
                verified_at = CASE
                    WHEN NOT (decision.clear_verification OR decision.repaired_status = 'pending')
                    THEN fact.verified_at END,
                evidence_changed = fact.evidence_changed OR decision.hashes IS NOT NULL,
                updated_at = saved.repaired_at
            FROM decisions decision JOIN saved ON saved.item_id = decision.id
            WHERE fact.id = decision.id
            RETURNING fact.id, fact.workspace_id, decision.review_status AS previous_status,
                      fact.review_status, decision.hashes IS NOT NULL AS evidence_needs_confirmation
        )
        INSERT INTO audit_events (workspace_id, target_type, target_id, action, outcome, metadata)
        SELECT workspace_id, 'memory_item', id::text, 'memory_item.correct_historical_review',
               'success', jsonb_build_object(
                   'previous_status', previous_status, 'review_status', review_status,
                   'evidence_needs_confirmation', evidence_needs_confirmation
               )
        FROM repaired
        """
    )


def downgrade() -> None:
    op.execute(
        """
        WITH restored AS (
            UPDATE memory_items fact
            SET review_status = saved.previous ->> 'review_status',
                verified = (saved.previous ->> 'verified')::boolean,
                verified_by_id = verifier.id,
                verified_at = (saved.previous ->> 'verified_at')::timestamptz,
                evidence_changed = (saved.previous ->> 'evidence_changed')::boolean,
                updated_at = (saved.previous ->> 'updated_at')::timestamptz
            FROM fact_review_followup_backfill saved
            LEFT JOIN users verifier ON verifier.id = (saved.previous ->> 'verified_by_id')::uuid
            WHERE fact.id = saved.item_id AND fact.updated_at = saved.repaired_at
            RETURNING fact.id, saved.previous -> 'evidence_hashes' AS hashes
        )
        UPDATE memory_fact_evidence link
        SET content_hash = pin.value
        FROM restored CROSS JOIN LATERAL jsonb_each_text(restored.hashes) pin
        WHERE link.fact_id = restored.id AND link.id = pin.key::uuid AND link.content_hash = ''
        """
    )
    op.execute("DROP TABLE fact_review_followup_backfill")
    op.execute("DROP TABLE recent_changes_feed")
