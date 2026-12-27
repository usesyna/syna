"""The Syna app: its devices, the codes that let it in and the tickets of its sockets.

Revision ID: c3f8a1d5e927
Revises: a9c4e1b7d260
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3f8a1d5e927"
down_revision: str | Sequence[str] | None = "a9c4e1b7d260"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _session() -> sa.Column:
    return sa.Column("session_id", sa.Uuid(), nullable=False)


def _hash(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.String(length=64), nullable=nullable)


def _moment(name: str, *, nullable: bool = False, now: bool = False) -> sa.Column:
    default = sa.text("now()") if now else None
    return sa.Column(name, sa.DateTime(timezone=True), server_default=default, nullable=nullable)


def _of_session(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["session_id"],
        ["sessions.id"],
        name=op.f(f"fk_{table}_session_id_sessions"),
        ondelete="CASCADE",
    )


def _unique(table: str, column: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint(column, name=op.f(f"uq_{table}_{column}"))


def upgrade() -> None:
    # What came before is saved, and its locks end.
    with op.get_context().autocommit_block():
        pass
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column("sessions", sa.Column("for_app", sa.String(length=43), nullable=True))
    # The tables are new and empty: their constraints and indexes make nobody wait.
    op.create_table(
        "app_devices",
        _id(),
        _session(),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        _hash("access_hash"),
        _moment("access_expires_at"),
        _hash("family_hash"),
        _hash("refresh_hash"),
        _hash("used_hash", nullable=True),
        _moment("used_at", nullable=True),
        _hash("rotation", nullable=True),
        _moment("last_seen_at", now=True),
        _moment("created_at", now=True),
        _of_session("app_devices"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_devices")),
        _unique("app_devices", "session_id"),
        _unique("app_devices", "access_hash"),
        _unique("app_devices", "family_hash"),
    )
    op.create_table(
        "app_codes",
        _id(),
        _session(),
        _hash("code_hash"),
        sa.Column("challenge", sa.String(length=43), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        _moment("expires_at"),
        _moment("created_at", now=True),
        _of_session("app_codes"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_codes")),
        _unique("app_codes", "code_hash"),
    )
    op.create_index(op.f("ix_app_codes_session_id"), "app_codes", ["session_id"])
    op.create_table(
        "socket_tickets",
        _id(),
        _session(),
        _hash("ticket_hash"),
        sa.Column("path", sa.String(length=200), nullable=False),
        _moment("expires_at"),
        _moment("created_at", now=True),
        _of_session("socket_tickets"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_socket_tickets")),
        _unique("socket_tickets", "ticket_hash"),
    )
    op.create_index(op.f("ix_socket_tickets_session_id"), "socket_tickets", ["session_id"])


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    # A session of the app is of no use without its device, and would look like a browser.
    op.execute("DELETE FROM sessions WHERE id IN (SELECT session_id FROM app_devices)")
    op.execute("DELETE FROM instance_settings WHERE key = 'app_enabled'")
    for table in ("socket_tickets", "app_codes", "app_devices"):
        op.drop_table(table)
    op.drop_column("sessions", "for_app")
