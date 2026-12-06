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
from syna.errors import ApiError
from syna.pages import realtime
from syna.pages.models import PageKind
from syna.pages.realtime import CLOSE_FORBIDDEN, CLOSE_UNAUTHENTICATED, Denied, PageGone, Room
from syna.pages.service import AgentRevision
from syna.whiteboards import document, service
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Role


class SceneTooLarge(Exception):
    """A scene that would not fit in a document."""


class WhiteboardRoom(Room):
    model = Whiteboard
    is_board = True

    def __init__(self, whiteboard_id: uuid.UUID, state: bytes | None, version: int) -> None:
        super().__init__(whiteboard_id, PageKind.WHITEBOARD, state, version)

    async def validate_client_update(self, update: bytes) -> None:
        draft = document.load(self.doc.get_update())
        draft.apply_update(update)
        before = document.file_references(self.doc)
        references = {
            key: ref
            for key, ref in document.file_references(draft).items()
            if ref != before.get(key)
        }
        if references:
            async with SessionLocal() as session:
                try:
                    await service.validate_image_references(session, self.page_id, references)
                except ApiError as exc:
                    raise realtime.UpdateRejected(exc.detail, CLOSE_FORBIDDEN) from None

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
        session: AsyncSession,
        *,
        editors: set[uuid.UUID | None],
        agent_revision: AgentRevision | None,
    ) -> int | None:
        # An attachment may have been trashed before an in-flight edit was stored.
        dirty = self.dirty
        if await service.prune_stale_images(session, self.page_id, self.doc):
            self.dirty = dirty
        state = self.doc.get_update()
        self.within_limit(state)
        text, snapshot = document.derive(self.doc)
        return await service.store_content(
            session,
            self.page_id,
            state=state,
            text=text,
            snapshot=snapshot,
            editor_id=self.last_editor_id,
            agent_revision=agent_revision,
        )

    async def check_draft(self, session: AsyncSession, draft: Doc) -> None:
        await service.prune_stale_images(session, self.page_id, draft)

    async def persist_draft(
        self,
        session: AsyncSession,
        draft: Doc,
        state: bytes,
        *,
        editor_id: uuid.UUID | None,
        agent_revision: AgentRevision | None,
        restored_from_id: uuid.UUID | None,
    ) -> int | None:
        text, snapshot = document.derive(draft)
        return await service.store_content(
            session,
            self.page_id,
            state=state,
            text=text,
            snapshot=snapshot,
            editor_id=editor_id,
            agent_revision=agent_revision,
        )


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
        agent_revision: AgentRevision | None = None,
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
            with room.pause_client_updates() if agent_revision else contextlib.nullcontext():
                try:
                    # Until nothing is pending: an edit can arrive while the previous ones are
                    # stored.
                    while room.dirty:
                        await room.store()
                    # The row stays locked from the check of the version until the scene is
                    # stored.
                    async with SessionLocal() as session:
                        await room.lock_tenancy(session)
                        await room.merge_stored(session)
                        if room.version != base_version:
                            raise realtime.VersionConflict(room.version)
                        await service.validate_image_references(session, whiteboard_id, files)
                        room.apply_measured(
                            lambda doc: document.replace_scene(doc, elements, files)
                        )
                        room.note_editor(editor_id)
                        room.agent_revision = agent_revision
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
