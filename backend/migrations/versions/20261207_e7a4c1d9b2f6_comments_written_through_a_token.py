"""Comments written by an agent through the API with an access token, apart from MCP.

Nothing to backfill: the column comes with the previous revision, released together with this
one, so no comment written through a token was recorded as ``mcp`` before."""

from alembic import op

revision = "e7a4c1d9b2f6"
down_revision = "c5d2e8f1a7b3"
branch_labels = None
depends_on = None


def _agent_check(values: str) -> None:
    name = op.f("ck_comments_agent")
    op.drop_constraint(name, "comments", type_="check")
    op.create_check_constraint(name, "comments", f"agent IN ({values})")


def upgrade() -> None:
    _agent_check("'mcp', 'token', 'assistant'")


def downgrade() -> None:
    op.execute("UPDATE comments SET agent = 'mcp' WHERE agent = 'token'")
    _agent_check("'mcp', 'assistant'")
