"""Other Syna servers a person works on from their own.

Revision ID: d4b8f1a6c273
Revises: d3b8f60a5e17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4b8f1a6c273"
down_revision: str | Sequence[str] | None = "d3b8f60a5e17"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), primary_key=True)


def _time(name: str, *, now: bool = False, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()") if now else None,
        nullable=nullable,
    )


def _owner(name: str, table: str, of: str) -> sa.Column:
    return sa.Column(
        name,
        sa.Uuid(),
        sa.ForeignKey(f"{of}.id", ondelete="CASCADE", name=f"fk_{table}_{name}_{of}"),
        nullable=False,
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.create_table(
        "linked_servers",
        _id(),
        _owner("user_id", "linked_servers", "users"),
        sa.Column("origin", sa.String(300), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("icon", sa.String(64)),
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("access_token", sa.Text()),
        sa.Column("refresh_token", sa.Text()),
        _time("access_expires_at"),
        sa.Column("renewing_until", sa.DateTime(timezone=True)),
        sa.Column("read_only", sa.Boolean(), nullable=False),
        sa.Column("account_name", sa.String(200), nullable=False),
        sa.Column("account_email", sa.String(320), nullable=False),
        sa.Column("protocol", sa.Integer(), nullable=False),
        sa.Column("abilities", postgresql.ARRAY(sa.Text()), nullable=False),
        _time("ended_at", nullable=True),
        _time("created_at", now=True),
        _time("updated_at", now=True),
        sa.UniqueConstraint("user_id", "origin", name="uq_linked_servers_user_id_origin"),
    )
    op.create_table(
        "linked_server_attempts",
        _id(),
        _owner("user_id", "linked_server_attempts", "users"),
        _owner("session_id", "linked_server_attempts", "sessions"),
        sa.Column("origin", sa.String(300), nullable=False),
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("state_hash", sa.String(64), nullable=False),
        sa.Column("verifier", sa.Text(), nullable=False),
        _time("expires_at"),
        _time("created_at", now=True),
        sa.UniqueConstraint("state_hash", name="uq_linked_server_attempts_state_hash"),
    )
    for column in ("user_id", "session_id", "expires_at"):
        op.create_index(f"ix_linked_server_attempts_{column}", "linked_server_attempts", [column])
    op.create_table(
        "linked_server_revocations",
        _id(),
        sa.Column("origin", sa.String(300), nullable=False),
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("refresh_token", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        _time("next_attempt_at", now=True),
        _time("created_at", now=True),
    )
    op.create_index(
        "ix_linked_server_revocations_next_attempt_at",
        "linked_server_revocations",
        ["next_attempt_at"],
    )


def downgrade() -> None:
    # Older code would take the grants of linked servers for those of MCP clients.
    op.execute(
        "DELETE FROM personal_access_tokens t USING oauth_grants g "
        "WHERE g.token_id = t.id AND g.scopes = ARRAY['linked']"
    )
    op.execute("DELETE FROM oauth_authorizations WHERE scopes = ARRAY['linked']")
    # Older code fails on a writer it does not know. The person stays the author.
    for table, column in (
        ("pages", "updated_by_agent"),
        ("pages", "created_by_agent"),
        ("whiteboards", "updated_by_agent"),
    ):
        op.execute(f"UPDATE {table} SET {column} = NULL WHERE {column} ->> 'agent' = 'link'")
    for table in ("linked_server_revocations", "linked_server_attempts", "linked_servers"):
        op.drop_table(table)
