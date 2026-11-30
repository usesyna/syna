"""Background work of the MCP server."""

from syna.db import SessionLocal
from syna.jobs import periodic
from syna.mcp import idempotency


@periodic("mcp.prune_idempotency_keys", cron="23 * * * *")
async def prune_idempotency_keys() -> None:
    """Delete the idempotency keys past their window, of tokens used again or not."""
    async with SessionLocal() as session:
        await idempotency.prune(session)
        await session.commit()
