"""What can be commented on, and who may see it.

A thread hangs on a target ``(type, id)``. Each type has a small resolver that
answers, at request time, the questions the comments need: can this principal
read the target now (then they may read and write its threads), where does it
live (workspace, project, level, audience), who else can read it (the people
to notify) and which anchored threads lost their passage. Nothing about the
target is copied into the threads, so a level raise, a move or the trash
applies to its comments at once.

A new type is a class with the methods of :class:`TargetType`, registered with
:func:`register`, plus a subscriber that calls ``service.forget`` when its
targets are purged (see the end of this module).
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.audiences.models import AudienceMember
from syna.comments.models import CommentThread
from syna.memory import access
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import document
from syna.pages.models import Page
from syna.permissions import Principal, Role

__all__ = ["Target", "TargetType", "find", "readers", "register", "types"]


@dataclass(frozen=True, slots=True)
class Target:
    """A target the caller can read now, with the caller's role in its project."""

    type: str
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    role: Role
    # Who created the target: told about new threads on it.
    owner_id: uuid.UUID | None
    audience_id: uuid.UUID | None = None
    # Version of the content, for targets whose anchors live in a document.
    version: int | None = None


class TargetType(Protocol):
    name: str

    async def find(
        self, session: AsyncSession, principal: Principal, ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, Target]:
        """The targets among ``ids`` that the principal can read now (not in the trash)."""
        ...

    async def detached(
        self, session: AsyncSession, target: Target, threads: list[CommentThread]
    ) -> set[uuid.UUID]:
        """The anchored threads among ``threads`` whose passage is gone."""
        ...


_types: dict[str, TargetType] = {}


def register(target_type: TargetType) -> None:
    _types[target_type.name] = target_type


def types() -> list[str]:
    return sorted(_types)


def get_type(name: str) -> TargetType | None:
    return _types.get(name)


async def find(
    session: AsyncSession, principal: Principal, name: str, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, Target]:
    target_type = _types.get(name)
    if target_type is None or not ids:
        return {}
    return await target_type.find(session, principal, set(ids))


async def readers(
    session: AsyncSession, target: Target, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The people among ``user_ids`` who can read the target now.

    Project, level and audience: the same rules as the access scope, for
    people rather than for the caller.
    """
    if not user_ids:
        return set()
    overview = permissions.workspace_access_overview(target.workspace_id).subquery()
    stmt = select(overview.c.user_id).where(
        overview.c.project_id == target.project_id,
        overview.c.clearance_rank >= target.level_rank,
        overview.c.user_id.in_(set(user_ids)),
    )
    if target.audience_id is not None:
        stmt = stmt.where(
            overview.c.user_id.in_(
                select(AudienceMember.user_id).where(
                    AudienceMember.audience_id == target.audience_id
                )
            )
        )
    return set(await session.scalars(stmt))


# --- Pages (docs, databases and their rows) ---------------------------------


def anchors(snapshot: object) -> set[str]:
    """The thread ids of the comment anchors in a page snapshot."""
    found: set[str] = set()
    pending = [snapshot]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        pending.append(node.get("content"))
        for mark in node.get("marks") or []:
            if isinstance(mark, dict) and document.is_comment_anchor(mark.get("type")):
                thread_id = (mark.get("attrs") or {}).get(document.ANCHOR_ATTRIBUTE)
                if isinstance(thread_id, str):
                    found.add(thread_id.lower())
    return found


class PageTarget:
    name = "page"

    async def find(
        self, session: AsyncSession, principal: Principal, ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, Target]:
        scope = permissions.access_scope_cte(principal)
        rows = await session.execute(
            select(
                Page.id,
                Page.workspace_id,
                Page.project_id,
                Page.level_rank,
                Page.created_by_id,
                Page.version,
                scope.c.role,
            )
            .join(
                scope,
                permissions.content_visible(principal, scope, Page.project_id, Page.level_rank),
            )
            .where(Page.id.in_(ids), Page.trashed_at.is_(None))
        )
        return {
            row.id: Target(
                type=self.name,
                id=row.id,
                workspace_id=row.workspace_id,
                project_id=row.project_id,
                level_rank=row.level_rank,
                role=Role(row.role),
                owner_id=row.created_by_id,
                version=row.version,
            )
            for row in rows
        }

    async def detached(
        self, session: AsyncSession, target: Target, threads: list[CommentThread]
    ) -> set[uuid.UUID]:
        # Only a version stored after the thread was opened can have lost its anchor.
        candidates = [
            thread
            for thread in threads
            if thread.anchored and (target.version or 0) > (thread.anchor_version or 0)
        ]
        if not candidates:
            return set()
        snapshot = await session.scalar(select(Page.content_json).where(Page.id == target.id))
        present = anchors(snapshot)
        return {thread.id for thread in candidates if str(thread.id) not in present}


# --- Memory items -------------------------------------------------------------


class MemoryItemTarget:
    """Sources and facts. The mirror of a page is commented on as the page itself."""

    name = "memory_item"

    async def find(
        self, session: AsyncSession, principal: Principal, ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, Target]:
        scope = permissions.access_scope_cte(principal)
        rows = await session.execute(
            select(
                MemoryItem.id,
                MemoryItem.workspace_id,
                MemoryItem.project_id,
                MemoryItem.level_rank,
                MemoryItem.audience_id,
                MemoryItem.created_by_user_id,
                scope.c.role,
            )
            .join(scope, access.readable(principal, scope))
            .where(MemoryItem.id.in_(ids), MemoryItem.kind != MemoryKind.PAGE)
        )
        return {
            row.id: Target(
                type=self.name,
                id=row.id,
                workspace_id=row.workspace_id,
                project_id=row.project_id,
                level_rank=row.level_rank,
                role=Role(row.role),
                owner_id=row.created_by_user_id,
                audience_id=row.audience_id,
            )
            for row in rows
        }

    async def detached(
        self, session: AsyncSession, target: Target, threads: list[CommentThread]
    ) -> set[uuid.UUID]:
        anchored = [thread for thread in threads if thread.anchored]
        if not anchored:
            return set()
        body = await session.scalar(
            select(func.coalesce(MemoryItem.title, "") + "\n" + MemoryItem.body).where(
                MemoryItem.id == target.id
            )
        )
        return {thread.id for thread in anchored if (thread.quote or "") not in (body or "")}


register(PageTarget())
register(MemoryItemTarget())
