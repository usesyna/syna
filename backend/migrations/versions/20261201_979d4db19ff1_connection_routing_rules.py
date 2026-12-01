"""connection routing rules

Ordered routing rules per connection choose the workspace, project, level and
audience of new items; an item no rule takes goes to the connection's own
target, as before, so existing connections keep working unchanged. Instance
connections may have no project: what no rule takes waits as an unrouted item
in their workspace. A routing log records where each new item went, and each run
and webhook delivery where what it wrote went: those that came before went to the
connection's own project, up to the top level of its workspace for what the source
restricts, when nothing changed that target since; where a run or a delivery reached
before such a change is not known, and its details stay withheld.

Downgrade refuses while instance connections, rules, unrouted or routed items exist.

Revision ID: 979d4db19ff1
Revises: 4d5be817cf5f
Create Date: 2026-12-01 10:06:01.670691

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "979d4db19ff1"
down_revision: str | Sequence[str] | None = "4d5be817cf5f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "connection_routing_rules",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "conditions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("level_rank", sa.Integer(), nullable=False),
        sa.Column("audience_id", sa.Uuid(), nullable=True),
        sa.Column(
            "state",
            sa.Enum(
                "active",
                "pending",
                "paused",
                name="state",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("state_message", sa.Text(), nullable=True),
        sa.Column("state_message_code", sa.String(length=64), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("accepted_by_id", sa.Uuid(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "position >= 0", name=op.f("ck_connection_routing_rules_position_positive")
        ),
        sa.ForeignKeyConstraint(
            ["accepted_by_id"],
            ["users.id"],
            name=op.f("fk_connection_routing_rules_accepted_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connections.id"],
            name=op.f("fk_connection_routing_rules_connection_id_connections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_connection_routing_rules_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "audience_id"],
            ["audiences.workspace_id", "audiences.id"],
            name="fk_connection_routing_rules_audience",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "level_rank"],
            ["confidentiality_levels.workspace_id", "confidentiality_levels.rank"],
            name="fk_connection_routing_rules_level",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_connection_routing_rules_project",
            ondelete="SET NULL (project_id)",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_connection_routing_rules_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connection_routing_rules")),
    )
    op.create_index(
        op.f("ix_connection_routing_rules_connection_id_position"),
        "connection_routing_rules",
        ["connection_id", "position"],
        unique=False,
    )
    op.create_index(
        op.f("ix_connection_routing_rules_workspace_id"),
        "connection_routing_rules",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "connection_routed_items",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("rule_id", sa.Uuid(), nullable=True),
        sa.Column(
            "via",
            sa.Enum(
                "rule",
                "default",
                "parent",
                "manual",
                name="via",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("level_rank", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connections.id"],
            name=op.f("fk_connection_routed_items_connection_id_connections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_connection_routed_items_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_connection_routed_items_workspace_id_workspaces"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["memory_items.id"],
            name=op.f("fk_connection_routed_items_item_id_memory_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"],
            ["connection_routing_rules.id"],
            name=op.f("fk_connection_routed_items_rule_id_connection_routing_rules"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connection_routed_items")),
        sa.UniqueConstraint("item_id", name=op.f("uq_connection_routed_items_item_id")),
    )
    op.create_index(
        op.f("ix_connection_routed_items_connection_id"),
        "connection_routed_items",
        ["connection_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_connection_routed_items_rule_id"),
        "connection_routed_items",
        ["rule_id"],
        unique=False,
    )
    op.create_table(
        "connection_unrouted_items",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("rule_id", sa.Uuid(), nullable=True),
        sa.Column("external_id", sa.String(length=512), nullable=False),
        sa.Column("parent_external_id", sa.String(length=512), nullable=True),
        sa.Column("item", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("restricted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "source_restricted", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("awaiting_parent", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("min_level_rank", sa.Integer(), nullable=True),
        sa.Column("private", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("home", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connections.id"],
            name=op.f("fk_connection_unrouted_items_connection_id_connections"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"],
            ["connection_routing_rules.id"],
            name=op.f("fk_connection_unrouted_items_rule_id_connection_routing_rules"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_connection_unrouted_items_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connection_unrouted_items")),
        sa.UniqueConstraint(
            "connection_id",
            "external_id",
            name=op.f("uq_connection_unrouted_items_connection_id_external_id"),
        ),
    )
    op.create_index(
        op.f("ix_connection_unrouted_items_connection_id_parent_external_id"),
        "connection_unrouted_items",
        ["connection_id", "parent_external_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_connection_unrouted_items_rule_id"),
        "connection_unrouted_items",
        ["rule_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_connection_unrouted_items_workspace_id_created_at"),
        "connection_unrouted_items",
        ["workspace_id", "created_at"],
        unique=False,
    )
    # Without a project, the composite keys of a connection check nothing: its workspace
    # gets a key of its own, so purging the workspace removes the connection with it.
    op.create_foreign_key(
        op.f("fk_connections_workspace_id_workspaces"),
        "connections",
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.alter_column("connections", "project_id", existing_type=sa.UUID(), nullable=True)
    op.alter_column("connections", "level_rank", existing_type=sa.INTEGER(), nullable=True)
    op.drop_constraint(op.f("ck_connections_scope"), "connections", type_="check")
    op.create_check_constraint(
        op.f("ck_connections_scope"),
        "connections",
        "scope IN ('shared', 'personal', 'instance')",
    )
    op.create_check_constraint(
        op.f("ck_connections_default_target"),
        "connections",
        "(project_id IS NULL) = (level_rank IS NULL) "
        "AND (project_id IS NOT NULL OR scope = 'instance')",
    )
    op.add_column(
        "connection_restricted_items",
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("connection_deliveries", sa.Column("replay_key", sa.String(length=255)))
    op.create_unique_constraint(
        op.f("uq_connection_deliveries_connection_id_replay_key"),
        "connection_deliveries",
        ["connection_id", "replay_key"],
    )
    for table in ("connection_runs", "connection_deliveries"):
        op.add_column(table, sa.Column("reach", postgresql.JSONB(astext_type=sa.Text())))
        op.execute(
            f"""
            UPDATE {table} AS r
            SET reach = jsonb_build_array(
                jsonb_build_object(
                    'project_id', c.project_id,
                    'level_rank', (
                        SELECT max(l.rank) FROM confidentiality_levels AS l
                        WHERE l.workspace_id = c.workspace_id
                    ),
                    'audience_id', c.audience_id
                )
            )
            FROM connections AS c
            WHERE c.id = r.connection_id
            -- The target, level and audience of the connection then were its current
            -- ones only when none changed after the run or delivery began.
            AND NOT EXISTS (
                SELECT FROM audit_events AS e
                WHERE e.target_type = 'connection'
                AND e.target_id = c.id::text
                AND e.action = 'connection.retarget'
                AND e.created_at >= r.created_at
            )
            """
        )


def downgrade() -> None:
    # Lock out new rules, routed items and instance connections until the tables are gone.
    op.execute(
        "LOCK TABLE connections, connection_routing_rules, connection_unrouted_items, "
        "connection_routed_items IN SHARE ROW EXCLUSIVE MODE"
    )
    # Plain SQL, so that an offline rollback script refuses just the same.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM connections WHERE scope = 'instance')
                OR EXISTS (SELECT FROM connection_routing_rules)
                OR EXISTS (SELECT FROM connection_unrouted_items)
                OR EXISTS (SELECT FROM connection_routed_items) THEN
                RAISE EXCEPTION
                    'Remove instance connections, routing rules and routed items first';
            END IF;
        END
        $$;
        """
    )
    op.drop_column("connection_deliveries", "reach")
    op.drop_constraint(
        op.f("uq_connection_deliveries_connection_id_replay_key"),
        "connection_deliveries",
        type_="unique",
    )
    op.drop_column("connection_deliveries", "replay_key")
    op.drop_column("connection_restricted_items", "source_updated_at")
    op.drop_column("connection_runs", "reach")
    op.drop_constraint(op.f("ck_connections_default_target"), "connections", type_="check")
    op.drop_constraint(op.f("ck_connections_scope"), "connections", type_="check")
    op.create_check_constraint(
        op.f("ck_connections_scope"), "connections", "scope IN ('shared', 'personal')"
    )
    op.alter_column("connections", "level_rank", existing_type=sa.INTEGER(), nullable=False)
    op.alter_column("connections", "project_id", existing_type=sa.UUID(), nullable=False)
    op.drop_constraint(
        op.f("fk_connections_workspace_id_workspaces"), "connections", type_="foreignkey"
    )
    op.drop_index(
        op.f("ix_connection_unrouted_items_workspace_id_created_at"),
        table_name="connection_unrouted_items",
    )
    op.drop_index(
        op.f("ix_connection_unrouted_items_rule_id"), table_name="connection_unrouted_items"
    )
    op.drop_index(
        op.f("ix_connection_unrouted_items_connection_id_parent_external_id"),
        table_name="connection_unrouted_items",
    )
    op.drop_table("connection_unrouted_items")
    op.drop_index(op.f("ix_connection_routed_items_rule_id"), table_name="connection_routed_items")
    op.drop_index(
        op.f("ix_connection_routed_items_connection_id"), table_name="connection_routed_items"
    )
    op.drop_table("connection_routed_items")
    op.drop_index(
        op.f("ix_connection_routing_rules_workspace_id"), table_name="connection_routing_rules"
    )
    op.drop_index(
        op.f("ix_connection_routing_rules_connection_id_position"),
        table_name="connection_routing_rules",
    )
    op.drop_table("connection_routing_rules")
