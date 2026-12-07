"""The last import of a source that sends its items, from the deliveries it applied before.

A source that sends its items has no runs: its last import is its latest delivery applied,
which the worker notes as it applies each one. Deliveries applied before it did so are noted
here, keeping a later time already noted."""

from alembic import op

revision = "9cf195a64083"
down_revision = "e7a4c1d9b2f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE connections AS connection
        SET last_success_at = latest.processed_at
        FROM (
            SELECT connection_id, max(processed_at) AS processed_at
            FROM connection_deliveries
            WHERE status = 'processed' AND processed_at IS NOT NULL
            GROUP BY connection_id
        ) AS latest
        WHERE connection.id = latest.connection_id
          AND (
              connection.last_success_at IS NULL
              OR connection.last_success_at < latest.processed_at
          )
    """)


def downgrade() -> None:
    # The times noted are true either way: nothing to take back.
    pass
