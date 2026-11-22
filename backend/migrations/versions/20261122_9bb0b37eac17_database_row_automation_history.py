"""Add database row automation history, deadlines and rule revisions."""

import sqlalchemy as sa
from alembic import op

revision = "9bb0b37eac17"
down_revision = "0232a25af531"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE automation_rules SET pause_reason = 'Paused after repeated failures.'
        WHERE pause_code = 'repeated_failures' AND pause_reason LIKE '%Last error:%'
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS automation_row_changes (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            row_id uuid NOT NULL REFERENCES database_rows(id) ON DELETE CASCADE,
            rule_id uuid REFERENCES automation_rules(id) ON DELETE SET NULL,
            owner_id uuid REFERENCES users(id) ON DELETE SET NULL,
            source_id uuid REFERENCES pages(id) ON DELETE SET NULL,
            row_version integer NOT NULL,
            page_updated_at timestamptz NOT NULL,
            schema_version integer NOT NULL,
            previous jsonb NOT NULL,
            proposed jsonb NOT NULL,
            created_row boolean NOT NULL DEFAULT false,
            state varchar(16) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_automation_row_changes_row_id
            ON automation_row_changes(row_id)
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS automation_row_deadlines (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            rule_id uuid NOT NULL REFERENCES automation_rules(id) ON DELETE CASCADE,
            row_id uuid NOT NULL REFERENCES database_rows(id) ON DELETE CASCADE,
            occurrence varchar(100) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_automation_row_deadlines_rule_id UNIQUE (rule_id, row_id, occurrence)
        )
    """)

    op.add_column(
        "automation_rules",
        sa.Column(
            "definition_revision", sa.BigInteger(), server_default=sa.text("1"), nullable=False
        ),
    )
    op.add_column(
        "automation_runs", sa.Column("definition_revision", sa.BigInteger(), nullable=True)
    )
    op.add_column("automation_rules", sa.Column("deadline_cursor_id", sa.Uuid()))
    op.add_column("automation_rules", sa.Column("deadline_window_at", sa.DateTime(timezone=True)))
    op.add_column("automation_rules", sa.Column("deadline_checked_at", sa.DateTime(timezone=True)))
    op.create_index(
        "ix_pages_deadline_scan",
        "pages",
        ["project_id", "parent_id", "id"],
        postgresql_where=sa.text("kind = 'row' AND trashed_at IS NULL"),
    )
    op.execute("""
        CREATE FUNCTION bump_automation_definition_revision() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF (NEW.trigger, NEW.conditions, NEW.action, NEW.owner_id, NEW.project_id, NEW.enabled)
                IS DISTINCT FROM
               (OLD.trigger, OLD.conditions, OLD.action, OLD.owner_id, OLD.project_id, OLD.enabled)
            THEN
                NEW.definition_revision := OLD.definition_revision + 1;
                NEW.deadline_cursor_id := NULL;
                NEW.deadline_window_at := NULL;
                NEW.deadline_checked_at := NULL;
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER automation_rule_definition_revision
        BEFORE UPDATE ON automation_rules
        FOR EACH ROW EXECUTE FUNCTION bump_automation_definition_revision()
    """)


def downgrade() -> None:
    # The previous release validates definitions when listing rules and scheduling them.
    op.execute("""
        DELETE FROM automation_rules
        WHERE trigger->>'type' IN ('date_reached', 'button_clicked', 'row_created')
           OR action->>'operation' = 'steps'
           OR (trigger->>'type' = 'property_changed' AND (
               jsonb_typeof(trigger->'to') IS DISTINCT FROM 'string'
               OR trigger->'from_value' <> 'null'::jsonb
               OR trigger->'match_empty_from' = 'true'::jsonb
               OR trigger->'match_empty_to' = 'true'::jsonb
           ))
    """)
    op.execute("""
        UPDATE automation_rules
        SET action = action - 'filter' - 'steps'
        WHERE action->>'type' = 'database_action' AND action ?| ARRAY['filter', 'steps']
    """)
    op.execute("""
        UPDATE automation_rules
        SET trigger = trigger - 'from_value' - 'match_empty_from' - 'match_empty_to'
        WHERE trigger->>'type' = 'property_changed'
          AND trigger ?| ARRAY['from_value', 'match_empty_from', 'match_empty_to']
    """)
    op.execute("""
        UPDATE procrastinate_jobs SET args = args - 'revision'
        WHERE task_name = 'automations.run_rule' AND args ? 'revision'
    """)
    op.execute("""
        UPDATE procrastinate_jobs SET status = 'cancelled'
        WHERE task_name = 'automations.replay_imported_row' AND status = 'todo'
    """)
    op.drop_table("automation_row_deadlines")
    op.drop_table("automation_row_changes")
    op.execute("DROP TRIGGER automation_rule_definition_revision ON automation_rules")
    op.execute("DROP FUNCTION bump_automation_definition_revision()")
    op.drop_index("ix_pages_deadline_scan", table_name="pages")
    op.drop_column("automation_rules", "deadline_checked_at")
    op.drop_column("automation_rules", "deadline_window_at")
    op.drop_column("automation_rules", "deadline_cursor_id")
    op.drop_column("automation_runs", "definition_revision")
    op.drop_column("automation_rules", "definition_revision")
