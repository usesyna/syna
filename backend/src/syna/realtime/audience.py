"""Audiences: who may receive an event, resolved again at every delivery.

An event never carries a frozen list of recipients computed when it was
published. It names an audience, and each API process asks, when it delivers
or replays the event, which of the people connected to it belong to that
audience *now*. Losing access therefore stops the events at once.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions

logger = logging.getLogger("syna.realtime")


@dataclass(frozen=True, slots=True)
class Audience:
    """Build one with :func:`to_users`, :func:`to_workspace`, :func:`to_project` or
    :func:`to_audience`."""

    kind: str
    workspace_id: uuid.UUID | None = None
    # The project, or the target of a registered kind.
    id: uuid.UUID | None = None
    level_rank: int | None = None
    user_ids: tuple[uuid.UUID, ...] = ()

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"kind": self.kind}
        if self.workspace_id is not None:
            data["workspace_id"] = str(self.workspace_id)
        if self.id is not None:
            data["id"] = str(self.id)
        if self.level_rank is not None:
            data["level_rank"] = self.level_rank
        if self.user_ids:
            data["user_ids"] = [str(user_id) for user_id in self.user_ids]
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Audience":
        def optional(key: str) -> uuid.UUID | None:
            return uuid.UUID(data[key]) if key in data else None

        return cls(
            kind=data["kind"],
            workspace_id=optional("workspace_id"),
            id=optional("id"),
            level_rank=data.get("level_rank"),
            user_ids=tuple(uuid.UUID(user_id) for user_id in data.get("user_ids", ())),
        )


def to_users(user_ids: Iterable[uuid.UUID], *, workspace_id: uuid.UUID | None = None) -> Audience:
    """These people. With a workspace, only while their membership gives access to it."""
    return Audience("users", workspace_id=workspace_id, user_ids=tuple(dict.fromkeys(user_ids)))


def to_workspace(workspace_id: uuid.UUID) -> Audience:
    """Every member of the workspace with access."""
    return Audience("workspace", workspace_id=workspace_id)


def to_project(workspace_id: uuid.UUID, project_id: uuid.UUID, level_rank: int) -> Audience:
    """Everyone who sees content of the project at this confidentiality level."""
    return Audience("project", workspace_id=workspace_id, id=project_id, level_rank=level_rank)


def to_audience(
    kind: str, target_id: uuid.UUID, *, workspace_id: uuid.UUID | None = None
) -> Audience:
    """The audience of a kind registered with :func:`register_audience`."""
    return Audience(kind, workspace_id=workspace_id, id=target_id)


# (session, audience, connected users) -> the ones who belong to the audience.
Resolver = Callable[
    [AsyncSession, Audience, Collection[uuid.UUID]], Awaitable[Collection[uuid.UUID]]
]


async def _users(
    session: AsyncSession, audience: Audience, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    named = set(audience.user_ids) & set(user_ids)
    if audience.workspace_id is None:
        return named
    return await permissions.members_with_access(session, audience.workspace_id, named)


async def _workspace(
    session: AsyncSession, audience: Audience, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    if audience.workspace_id is None:
        return ()
    return await permissions.members_with_access(session, audience.workspace_id, user_ids)


async def _project(
    session: AsyncSession, audience: Audience, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    if audience.workspace_id is None or audience.id is None or audience.level_rank is None:
        return ()
    return await permissions.readers_of(
        session, audience.workspace_id, audience.id, audience.level_rank, user_ids
    )


_resolvers: dict[str, Resolver] = {"users": _users, "workspace": _workspace, "project": _project}


def register_audience(kind: str, resolver: Resolver) -> None:
    """Add an audience kind: ``resolver(session, audience, user_ids)`` returns the users
    among ``user_ids`` who may see what is addressed to ``audience.id``."""
    if kind in _resolvers:
        raise ValueError(f"An audience kind named {kind!r} is already registered")
    _resolvers[kind] = resolver


async def resolve(
    session: AsyncSession, audience: Audience, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The users among ``user_ids`` who belong to the audience right now."""
    resolver = _resolvers.get(audience.kind)
    if resolver is None:
        logger.warning("No resolver for the audience kind %r: nobody receives it", audience.kind)
        return set()
    if not user_ids:
        return set()
    return set(await resolver(session, audience, user_ids))
