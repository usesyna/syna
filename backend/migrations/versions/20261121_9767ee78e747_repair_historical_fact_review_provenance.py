"""repair historical fact review provenance

Revision ID: 9767ee78e747
Revises: 3f71d526a58c
Create Date: 2026-11-21 12:23:32.367137

"""

from collections.abc import Sequence

from alembic import op

revision: str = "9767ee78e747"
down_revision: str | Sequence[str] | None = "3f71d526a58c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("LOCK TABLE memory_items IN SHARE ROW EXCLUSIVE MODE")
    op.execute(
        """
        CREATE TABLE fact_review_backfill (
            item_id uuid PRIMARY KEY REFERENCES memory_items (id) ON DELETE CASCADE,
            previous jsonb NOT NULL,
            repaired_at timestamptz NOT NULL
        )
        """
    )
    op.execute(
        """
        WITH facts AS (
            SELECT id, workspace_id, project_id, origin, source_type, created_by_user_id,
                   created_by_token_id, fact_text_authors, review_status, verified,
                   verified_by_id, verified_at, updated_at
            FROM memory_items WHERE kind = 'fact'
        ), fact_events AS (
            SELECT fact.id AS fact_id, audit.*
            FROM facts fact JOIN audit_events audit
              ON audit.target_id = fact.id::text AND audit.workspace_id = fact.workspace_id
            WHERE audit.target_type = 'memory_item' AND audit.outcome = 'success'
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
                   ))) FILTER (WHERE edit.actor_user_id IS NOT NULL) AS by_field,
                   max(edit.created_at) FILTER (
                       WHERE edit.actor_token_id IS NOT NULL
                         AND NOT fact.fact_text_authors ? edit.name
                   ) AS legacy_token_edit_at
            FROM latest_edits edit JOIN facts fact ON fact.id = edit.fact_id
            GROUP BY edit.fact_id
        ), creation AS (
            SELECT DISTINCT ON (fact_id) fact_id, actor_token_id
            FROM fact_events WHERE action = 'memory_item.create'
            ORDER BY fact_id, created_at, id
        ), approval AS (
            SELECT DISTINCT ON (fact_id) fact_id, actor_user_id, actor_token_id, metadata,
                   created_at
            FROM fact_events WHERE action = 'memory_item.approve'
            ORDER BY fact_id, created_at DESC, id DESC
        ), verification AS (
            SELECT DISTINCT ON (fact_id) fact_id, actor_user_id, actor_token_id, action, created_at
            FROM fact_events WHERE action IN ('memory_item.verify', 'memory_item.unverify')
            ORDER BY fact_id, created_at DESC, id DESC
        ), provenance AS (
            SELECT fact.id, fact.origin, fact.review_status, project.fact_review_mode,
                   fact.created_by_user_id, fact.source_type, authors.legacy_token_edit_at,
                   coalesce(
                       fact.created_by_token_id,
                       CASE WHEN fact.origin = 'manual' AND fact.source_type = 'manual'
                            THEN creation.actor_token_id END
                   ) AS creator_token,
                   coalesce(authors.by_field, '{}'::jsonb) || fact.fact_text_authors
                       AS text_authors,
                   fact.verified AND verification.action = 'memory_item.verify'
                       AND verification.created_at >= fact.verified_at
                       AND verification.actor_token_id IS NOT NULL AS token_verified,
                   fact.verified AND verification.action = 'memory_item.verify'
                       AND verification.created_at >= fact.verified_at
                       AND verification.actor_user_id IS NOT NULL
                       AND verification.actor_token_id IS NULL AS human_verified
            FROM facts fact JOIN projects project ON project.id = fact.project_id
            LEFT JOIN authors ON authors.fact_id = fact.id
            LEFT JOIN creation ON creation.fact_id = fact.id
            LEFT JOIN verification ON verification.fact_id = fact.id
        ), eligibility AS (
            SELECT provenance.*, approval.created_at AS approved_at,
                   approval.actor_token_id IS NOT NULL AND (
                       coalesce(approval.metadata -> 'edited' ?| ARRAY['title', 'body'], false)
                       OR coalesce(approval.actor_token_id = provenance.creator_token, false)
                       OR coalesce(
                           approval.actor_user_id = provenance.created_by_user_id AND (
                               provenance.creator_token IS NOT NULL
                               OR provenance.source_type IN ('mcp', 'assistant')
                           ), false
                       )
                       OR EXISTS (
                           SELECT FROM latest_edits edit
                           WHERE edit.fact_id = provenance.id
                             AND edit.actor_token_id IS NOT NULL
                             AND edit.actor_user_id = approval.actor_user_id
                             AND edit.created_at <= approval.created_at
                       )
                   ) AS invalid_approval
            FROM provenance LEFT JOIN approval ON approval.fact_id = provenance.id
        ), fixes AS (
            SELECT id, creator_token, text_authors,
                   CASE WHEN origin = 'manual' AND creator_token IS NOT NULL THEN 'auto'
                        ELSE origin END AS origin,
                   coalesce(token_verified, false) AS token_verified,
                   review_status = 'approved' AND NOT coalesce(human_verified, false) AND (
                       invalid_approval OR (
                           fact_review_mode = 'queue'
                           AND (legacy_token_edit_at IS NOT NULL
                                OR (origin = 'manual' AND creator_token IS NOT NULL))
                           AND (approved_at IS NULL
                                OR coalesce(approved_at <= legacy_token_edit_at, false))
                       )
                   ) AS reopen
            FROM eligibility
        ), saved AS (
            INSERT INTO fact_review_backfill (item_id, previous, repaired_at)
            SELECT fact.id, jsonb_build_object(
                'origin', fact.origin,
                'created_by_token_id', fact.created_by_token_id,
                'fact_text_authors', fact.fact_text_authors,
                'review_status', fact.review_status,
                'verified', fact.verified,
                'verified_by_id', fact.verified_by_id,
                'verified_at', fact.verified_at,
                'updated_at', fact.updated_at
            ), statement_timestamp()
            FROM facts fact JOIN fixes ON fixes.id = fact.id
            WHERE fixes.origin IS DISTINCT FROM fact.origin
               OR fixes.creator_token IS DISTINCT FROM fact.created_by_token_id
               OR fixes.text_authors IS DISTINCT FROM fact.fact_text_authors
               OR fixes.token_verified OR fixes.reopen
            RETURNING item_id, repaired_at
        ), repaired AS (
            UPDATE memory_items fact
            SET origin = fixes.origin, created_by_token_id = fixes.creator_token,
                fact_text_authors = fixes.text_authors,
                review_status = CASE WHEN fixes.reopen THEN 'pending' ELSE fact.review_status END,
                verified = fact.verified AND NOT (fixes.reopen OR fixes.token_verified),
                verified_by_id = CASE WHEN NOT (fixes.reopen OR fixes.token_verified)
                                      THEN fact.verified_by_id END,
                verified_at = CASE WHEN NOT (fixes.reopen OR fixes.token_verified)
                                   THEN fact.verified_at END,
                updated_at = saved.repaired_at
            FROM fixes JOIN saved ON saved.item_id = fixes.id
            WHERE fact.id = fixes.id
            RETURNING fact.id, fact.workspace_id, fixes.reopen, fixes.token_verified
        )
        INSERT INTO audit_events (workspace_id, target_type, target_id, action, outcome, metadata)
        SELECT workspace_id, 'memory_item', id::text, 'memory_item.repair_review', 'success',
               jsonb_build_object('review_reopened', reopen, 'token_verified', token_verified)
        FROM repaired
        """
    )


def downgrade() -> None:
    # Restore the old fields only for rows untouched since the repair.
    op.execute(
        """
        UPDATE memory_items fact
        SET origin = saved.previous ->> 'origin',
            created_by_token_id = (saved.previous ->> 'created_by_token_id')::uuid,
            fact_text_authors = saved.previous -> 'fact_text_authors',
            review_status = saved.previous ->> 'review_status',
            verified = (saved.previous ->> 'verified')::boolean,
            verified_by_id = verifier.id,
            verified_at = (saved.previous ->> 'verified_at')::timestamptz,
            updated_at = (saved.previous ->> 'updated_at')::timestamptz
        FROM fact_review_backfill saved
        LEFT JOIN users verifier ON verifier.id = (saved.previous ->> 'verified_by_id')::uuid
        WHERE fact.id = saved.item_id AND fact.updated_at = saved.repaired_at
        """
    )
    op.execute("DROP TABLE fact_review_backfill")
