"""Who is on which cell of a table, live.

A client says over its stream where the cursor of the person is, again now and then while
it stays, and with no property when it leaves. Nothing is stored: a place that is not said
again fades from the screens of the others. Who it is comes from the session, never from
the message, and it reaches the people who can read the row when it is delivered, as every
event of a row does.
"""

import uuid
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import limits, realtime
from syna.auth.models import User
from syna.databases.access import get_row
from syna.databases.models import Database
from syna.databases.properties import Schema, invalid
from syna.databases.rows import to_rows
from syna.errors import ApiError
from syna.permissions import Principal
from syna.ratelimit import RateLimiter

_moves = RateLimiter(limit=limits.CELL_MOVES_PER_MINUTE, window=60.0)


@realtime.client_message("database_cell")
async def _on_cell(session: AsyncSession, principal: Principal, message: dict[str, Any]) -> None:
    """``{"type": "database_cell", "row_id": ..., "property_id": ... or null}``."""
    wait = _moves.hit(str(principal.user_id))
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "database.cell_rate_limited",
            "Too many moves in a short time: try again in a moment",
            params={"retry_after": wait},
        )
    found = await get_row(session, principal, uuid.UUID(message["row_id"]))
    property_id = message["property_id"]
    if property_id is not None:
        properties = await session.scalar(
            select(Database.properties).where(Database.id == found.page.parent_id)
        )
        if Schema(properties or []).get(property_id) is None:
            raise invalid("This property does not exist")
    await realtime.publish_ephemeral(
        session,
        "database_cell.people",
        {
            "database_id": found.page.parent_id,
            "row_id": found.page.id,
            "property_id": property_id,
            "user_id": principal.user_id,
            "name": await session.scalar(select(User.name).where(User.id == principal.user_id)),
        },
        to_rows(found.page.workspace_id, found.page.parent_id, [found.page.id]),
    )
