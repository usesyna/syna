"""Who knows what: what each person chose, and the turns of Ask answered with people.

Revision ID: c83d5f1a9e27
Revises: f07b2d8e3a71
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c83d5f1a9e27"
down_revision: str | Sequence[str] | None = "f07b2d8e3a71"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = "'answered', 'not_covered', 'sources_only', 'no_model', 'provider_error'"


def _outcomes(allowed: str) -> None:
    name = op.f("ck_ask_turns_outcome")
    op.drop_constraint(name, "ask_turns", type_="check")
    op.create_check_constraint(name, "ask_turns", f"outcome IN ({allowed})")


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    _outcomes(f"{BEFORE}, 'people'")
    op.create_table(
        "who_knows_preferences",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("suggested", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("ask_about", sa.Text(), server_default=sa.text("''"), nullable=False),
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
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_who_knows_preferences_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_who_knows_preferences_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_who_knows_preferences")),
        sa.UniqueConstraint(
            "workspace_id", "user_id", name=op.f("uq_who_knows_preferences_workspace_id_user_id")
        ),
    )
    op.create_index(op.f("ix_who_knows_preferences_user_id"), "who_knows_preferences", ["user_id"])


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("UPDATE ask_turns SET outcome = 'not_covered' WHERE outcome = 'people'")
    _outcomes(BEFORE)
    # Last, with its index: it holds the users and the workspaces.
    op.drop_table("who_knows_preferences")
