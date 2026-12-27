"""How a WebSocket says who opens it: with the session cookie, or, from the Syna app, with a
ticket (``syna.auth.app_access``) in its subprotocols, which stay out of the logs."""

import uuid
from dataclasses import dataclass

from fastapi import WebSocket
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.app_access import use_ticket
from syna.auth.principal import (
    SESSION_COOKIE,
    Principal,
    principal_from_session_token,
    principal_of_session,
)
from syna.cross_site import APP_ORIGINS, origin_allowed
from syna.db import SessionLocal

PROTOCOL = "syna"
_TICKET = "syna.ticket."


@dataclass(frozen=True)
class Caller:
    """What a socket was opened with; asked again for as long as it stays open."""

    cookie: str | None = None
    session_id: uuid.UUID | None = None
    # What the server answers to the subprotocols the client offered.
    protocol: str | None = None
    # Its ticket is no longer good, or never was: the app asks for another one, which the
    # server refuses when it is the device that is signed out.
    stale: bool = False

    async def principal(self, session: AsyncSession) -> Principal | None:
        if self.session_id is not None:
            return await principal_of_session(session, self.session_id)
        return await principal_from_session_token(session, self.cookie) if self.cookie else None


NOBODY = Caller()


async def caller_of(websocket: WebSocket) -> Caller | None:
    """Who opens this socket, or None when the page that opens it is of another site.

    Browsers send the session cookie with any WebSocket they open: only our pages may. The
    app is let in by its ticket alone.
    """
    origin = websocket.headers.get("origin")
    offered = websocket.scope.get("subprotocols") or []
    ticket = next((value for value in offered if value.startswith(_TICKET)), None)
    if ticket is None:
        if origin is not None and not origin_allowed(origin, websocket.headers.get("host")):
            return None
        return Caller(cookie=websocket.cookies.get(SESSION_COOKIE))
    if origin is not None and origin.lower() not in APP_ORIGINS:
        return None
    path = websocket.url.path.removeprefix("/api/v1")
    async with SessionLocal() as session:
        session_id = await use_ticket(session, ticket.removeprefix(_TICKET), path)
        await session.commit()
    return Caller(session_id=session_id, protocol=PROTOCOL, stale=session_id is None)
