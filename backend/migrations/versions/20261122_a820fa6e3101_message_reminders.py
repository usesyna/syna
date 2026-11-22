"""Store pending personal message reminders."""

from alembic import op

revision = "a820fa6e3101"
down_revision = "73a8da5c18b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE message_reminders (
            id uuid DEFAULT gen_random_uuid() CONSTRAINT pk_message_reminders PRIMARY KEY,
            user_id uuid NOT NULL CONSTRAINT fk_message_reminders_user_id_users
                REFERENCES users(id) ON DELETE CASCADE,
            message_id uuid NOT NULL CONSTRAINT fk_message_reminders_message_id_messages
                REFERENCES messages(id) ON DELETE CASCADE,
            due_at timestamptz NOT NULL,
            created_at timestamptz DEFAULT now() NOT NULL,
            CONSTRAINT uq_message_reminders_user_id_message_id UNIQUE (user_id, message_id)
        )
        """)
    op.execute("CREATE INDEX ix_message_reminders_due_at ON message_reminders (due_at)")
    op.execute("CREATE INDEX ix_message_reminders_message_id ON message_reminders (message_id)")


def downgrade() -> None:
    op.execute("LOCK TABLE message_reminders IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM message_reminders) THEN
                RAISE EXCEPTION
                    'Deliver or cancel all pending message reminders before downgrading';
            END IF;
        END
        $$
        """)
    op.drop_table("message_reminders")
