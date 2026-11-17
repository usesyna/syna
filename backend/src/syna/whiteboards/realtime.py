"""Realtime collaboration on whiteboards.

The same protocol, authentication, close codes, persistence and access checks
as pages (``syna.pages.realtime``), over ``WS /api/v1/realtime/whiteboards/{id}``;
the document is laid out as described in :mod:`syna.whiteboards.document`.

Two things differ from a page. The server stamps who a client is into its
awareness state (``user.id``, ``user.name`` and ``user.color``), over whatever
the client wrote, so nobody can show up as someone else. And an update that
makes the document too large closes the connection with ``4413``, the same
limits as for pages.
"""

import uuid
from typing import Any

from fastapi import WebSocket
from pycrdt import Doc
from sqlalchemy import select

from syna.auth.models import User
from syna.auth.principal import principal_from_session_token
from syna.config import get_settings
from syna.db import SessionLocal
from syna.pages import realtime
from syna.pages.models import PageKind
from syna.pages.realtime import CLOSE_FORBIDDEN, CLOSE_UNAUTHENTICATED, Denied, PageGone, Room
from syna.whiteboards import document, service
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Role

# Colors of the cursors, picked by user so that a person keeps theirs.
COLORS = (
    "#e03131",
    "#c2255c",
    "#9c36b5",
    "#6741d9",
    "#3b5bdb",
    "#1971c2",
    "#0c8599",
    "#099268",
    "#2f9e44",
    "#e8590c",
    "#f08c00",
    "#5c940d",
)


class SceneTooLarge(Exception):
    """A scene that would not fit in a document."""


class WhiteboardRoom(Room):
    def __init__(self, whiteboard_id: uuid.UUID, state: bytes | None, version: int) -> None:
        super().__init__(whiteboard_id, PageKind.WHITEBOARD, state, version)

    async def persist(self, state: bytes, restored_from_id: uuid.UUID | None) -> int | None:
        text, snapshot = document.derive(self.doc)
        async with SessionLocal() as session:
            version = await service.store_content(
                session,
                self.page_id,
                state=state,
                text=text,
                snapshot=snapshot,
                editor_id=self.last_editor_id,
            )
            await session.commit()
        return version


class WhiteboardRoomManager(realtime.RoomManager):
    async def _load(self, page_id: uuid.UUID) -> Room:
        async with SessionLocal() as session:
            row = (
                await session.execute(
                    select(Whiteboard.state, Whiteboard.version).where(Whiteboard.id == page_id)
                )
            ).one_or_none()
        if row is None:
            raise PageGone(page_id)
        return WhiteboardRoom(page_id, row.state, row.version)

    async def identify(self, user_id: uuid.UUID) -> dict[str, Any] | None:
        async with SessionLocal() as session:
            name = await session.scalar(select(User.name).where(User.id == user_id))
        return {"id": str(user_id), "name": name or "", "color": COLORS[user_id.int % len(COLORS)]}

    async def replace_scene(
        self,
        whiteboard_id: uuid.UUID,
        elements: list[dict[str, Any]],
        files: dict[str, dict[str, Any]],
        *,
        base_version: int,
        editor_id: uuid.UUID,
    ) -> int:
        """Replace the scene of a whiteboard; returns the new version.

        Raises `VersionConflict` when the content is no longer at ``base_version``,
        which includes edits made by connected editors in the meantime, and
        `SceneTooLarge` when the scene would not fit in a document.
        """
        scratch: Doc = Doc()
        document.replace_scene(scratch, elements, files)
        if len(scratch.get_update()) > get_settings().realtime_max_document_bytes:
            raise SceneTooLarge
        async with self.open(whiteboard_id) as room, room.lock:
            # Until nothing is pending: an edit can arrive while the previous ones are stored.
            while room.dirty:
                await room.store()
            if room.version != base_version:
                raise realtime.VersionConflict(room.version)
            document.replace_scene(room.doc, elements, files)
            room.size = len(room.doc.get_update())
            room.last_editor_id = editor_id
            room.dirty = True
            return await room.store()


rooms = WhiteboardRoomManager()


async def _authorize(token: str | None, whiteboard_id: uuid.UUID) -> tuple[uuid.UUID, bool]:
    """The user behind the session cookie and whether they may edit the whiteboard."""
    async with SessionLocal() as session:
        principal = await principal_from_session_token(session, token) if token else None
        if principal is None:
            raise Denied(CLOSE_UNAUTHENTICATED)
        found = await service.find_whiteboard(session, principal, whiteboard_id)
        if found is None or found.whiteboard.trashed_at is not None:
            raise Denied(CLOSE_FORBIDDEN)
        return principal.user_id, found.access.role.at_least(Role.EDITOR)


async def serve(websocket: WebSocket, whiteboard_id: uuid.UUID) -> None:
    """Run the collaboration session of one client on one whiteboard."""
    await realtime.serve(websocket, whiteboard_id, manager=rooms, authorize=_authorize)
