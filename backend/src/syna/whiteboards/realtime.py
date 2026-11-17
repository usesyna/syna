"""Realtime collaboration on whiteboards.

The same protocol, authentication, close codes, persistence and access checks
as pages (``syna.pages.realtime``), over ``WS /api/v1/realtime/whiteboards/{id}``;
the document is laid out as described in :mod:`syna.whiteboards.document`.

What is stored, and the awareness state the server stamps for every client
(``user.id``, ``user.name`` and ``user.color``), are as for pages.
"""

import contextlib
import uuid
from typing import Any

from fastapi import WebSocket
from pycrdt import Doc
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.principal import principal_from_session_token
from syna.config import get_settings
from syna.db import SessionLocal
from syna.pages import realtime
from syna.pages.models import PageKind
from syna.pages.realtime import CLOSE_FORBIDDEN, CLOSE_UNAUTHENTICATED, Denied, PageGone, Room
from syna.whiteboards import document, service
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Role


class SceneTooLarge(Exception):
    """A scene that would not fit in a document."""


class WhiteboardRoom(Room):
    def __init__(self, whiteboard_id: uuid.UUID, state: bytes | None, version: int) -> None:
        super().__init__(whiteboard_id, PageKind.WHITEBOARD, state, version)

    async def _stored(self, session: AsyncSession) -> Any:
        return (
            await session.execute(
                select(Whiteboard.state, Whiteboard.version)
                .where(Whiteboard.id == self.page_id)
                # Not a key update: the caller's session holds a key share lock meanwhile.
                .with_for_update(key_share=True)
            )
        ).one_or_none()

    async def persist(
        self,
        state: bytes,
        restored_from_id: uuid.UUID | None,
        session: AsyncSession | None = None,
        *,
        record: realtime.Record | None = None,
    ) -> int | None:
        async with contextlib.AsyncExitStack() as stack:
            if session is None:
                session = await stack.enter_async_context(SessionLocal())
            # What another process stored since this room last did is kept, as for pages.
            if await self.merge_stored(session):
                state = self.doc.get_update()
            self.within_limit(state)
            text, snapshot = document.derive(self.doc)
            version = await service.store_content(
                session,
                self.page_id,
                state=state,
                text=text,
                snapshot=snapshot,
                editor_id=self.last_editor_id,
            )
            if version is not None and record is not None:
                await record(session, version)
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
        which includes edits made by connected editors in the meantime and what
        another process stored, and `SceneTooLarge` when the scene would not fit
        in a document, or would make the document of the room exceed its limit.
        """
        scratch: Doc = Doc()
        document.replace_scene(scratch, elements, files)
        if len(scratch.get_update()) > get_settings().realtime_max_document_bytes:
            raise SceneTooLarge
        async with self.open(whiteboard_id) as room, room.lock:
            try:
                # Until nothing is pending: an edit can arrive while the previous ones are
                # stored.
                while room.dirty:
                    await room.store()
                # The row stays locked from the check of the version until the scene is
                # stored.
                async with SessionLocal() as session:
                    await room.merge_stored(session)
                    if room.version != base_version:
                        raise realtime.VersionConflict(room.version)
                    room.apply_measured(lambda doc: document.replace_scene(doc, elements, files))
                    room.last_editor_id = editor_id
                    room.dirty = True
                    version = await room.store(session=session)
            except realtime.DocumentTooLarge:
                raise SceneTooLarge from None
        await realtime.announce_stored(whiteboard_id)
        return version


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
