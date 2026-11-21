"""move database preset rules to automations

Revision ID: dd473e739dcf
Revises: a66bb5fed2b0
Create Date: 2026-11-21 13:31:25.341096

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "dd473e739dcf"
down_revision: str | Sequence[str] | None = "a66bb5fed2b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        INSERT INTO automation_rules
            (id, workspace_id, project_id, owner_id, name, enabled, trigger, action,
             created_at, updated_at)
        SELECT d.id, p.workspace_id, p.project_id, d.created_by_id, d.name, false,
            CASE d.trigger->>'type'
                WHEN 'date_reached' THEN '{"type":"schedule","every":"daily","time":"08:00"}'::jsonb
                WHEN 'schedule' THEN d.trigger || '{"time":"08:00"}'::jsonb
                ELSE d.trigger END,
            CASE d.action->>'type' WHEN 'digest' THEN
                jsonb_build_object('type','digest','title',d.name,'rows',
                    jsonb_build_object('database_id',d.database_id,'filters',d.filters))
                ELSE d.action || jsonb_strip_nulls(jsonb_build_object(
                    'type','database_action','operation',d.action->>'type',
                    'database_id',d.database_id,'filters',d.filters,
                    'date_property',CASE WHEN d.trigger->>'type'='date_reached'
                                         THEN d.trigger->>'property' END,
                    'offset_days',d.trigger->'offset_days')) END,
            d.created_at, d.updated_at
        FROM database_automations d JOIN pages p ON p.id = d.database_id
    """)
    op.drop_index(op.f("ix_database_automations_database_id"), table_name="database_automations")
    op.drop_table("database_automations")


def downgrade() -> None:
    op.create_table(
        "database_automations",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("database_id", sa.UUID(), autoincrement=False, nullable=False),
        sa.Column("name", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "enabled",
            sa.BOOLEAN(),
            server_default=sa.text("false"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "trigger", postgresql.JSONB(astext_type=sa.Text()), autoincrement=False, nullable=False
        ),
        sa.Column(
            "filters", postgresql.JSONB(astext_type=sa.Text()), autoincrement=False, nullable=False
        ),
        sa.Column(
            "action", postgresql.JSONB(astext_type=sa.Text()), autoincrement=False, nullable=False
        ),
        sa.Column("created_by_id", sa.UUID(), autoincrement=False, nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_database_automations_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["database_id"],
            ["databases.id"],
            name=op.f("fk_database_automations_database_id_databases"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_database_automations")),
    )
    op.create_index(
        op.f("ix_database_automations_database_id"),
        "database_automations",
        ["database_id"],
        unique=False,
    )
    op.execute("""
        INSERT INTO database_automations
            (id,database_id,name,enabled,trigger,filters,action,created_by_id,created_at,updated_at)
        SELECT r.id, d.id, r.name, false,
            CASE WHEN r.action->>'date_property' IS NOT NULL THEN jsonb_build_object(
                'type','date_reached','property',r.action->>'date_property','offset_days',r.action->'offset_days')
                ELSE jsonb_strip_nulls(r.trigger - 'time' - 'interval_minutes') END,
            coalesce(r.action->'filters',r.action->'rows'->'filters','[]'::jsonb),
            jsonb_strip_nulls(jsonb_build_object('type',coalesce(r.action->>'operation',r.action->>'type'),
                'recipient_property',r.action->'recipient_property')),
            r.owner_id,r.created_at,r.updated_at
        FROM automation_rules r JOIN databases d
            ON d.id::text = coalesce(r.action->>'database_id',r.action->'rows'->>'database_id')
    """)
    op.execute("""DELETE FROM automation_rules WHERE action->>'type'='database_action'
                  OR action->'rows'->>'database_id' IS NOT NULL""")
