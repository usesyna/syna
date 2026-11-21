"""Recipients: who may receive an event, resolved again at every delivery.

An event never carries a frozen list of people computed when it was published.
It says who may receive it (some users, a workspace, the readers of a project
at a level, a kind a domain registered), and each API process asks, when it
delivers or replays the event, which of the people connected to it match *now*.
Losing access therefore stops the events at once.

Not to be confused with the private audiences of ``syna.audiences``, which
restrict stored content.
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
class Recipients:
    """Build one with :func:`to_users`, :func:`to_workspace`, :func:`to_project` or
    :func:`to_recipients`."""

    kind: str
    workspace_id: uuid.UUID | None = None
    # The project, or the target of a registered kind.
    id: uuid.UUID | None = None
    level_rank: int | None = None
    user_ids: tuple[uuid.UUID, ...] = ()
    # What a registered kind resolves besides its target (the rows of a database).
    ids: tuple[uuid.UUID, ...] = ()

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
        if self.ids:
            data["ids"] = [str(item_id) for item_id in self.ids]
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Recipients":
        def optional(key: str) -> uuid.UUID | None:
            return uuid.UUID(data[key]) if key in data else None

        return cls(
            kind=data["kind"],
            workspace_id=optional("workspace_id"),
            id=optional("id"),
            level_rank=data.get("level_rank"),
            user_ids=tuple(uuid.UUID(user_id) for user_id in data.get("user_ids", ())),
            ids=tuple(uuid.UUID(item_id) for item_id in data.get("ids", ())),
        )


def to_users(user_ids: Iterable[uuid.UUID], *, workspace_id: uuid.UUID | None = None) -> Recipients:
    """These people. With a workspace, only while their membership gives access to it."""
    return Recipients("users", workspace_id=workspace_id, user_ids=tuple(dict.fromkeys(user_ids)))


def to_workspace(workspace_id: uuid.UUID) -> Recipients:
    """Every member of the workspace with access."""
    return Recipients("workspace", workspace_id=workspace_id)


# Resolved by the domain that knows who shares a conversation with whom (``syna.messaging``).
PERSON = "person"


def to_person(workspace_id: uuid.UUID, user_id: uuid.UUID) -> Recipients:
    """The people who see this person in the workspace: its members, and the guests who
    share a conversation with the person."""
    return Recipients(PERSON, workspace_id=workspace_id, id=user_id)


def to_project(workspace_id: uuid.UUID, project_id: uuid.UUID, level_rank: int) -> Recipients:
    """Everyone who sees content of the project at this confidentiality level."""
    return Recipients("project", workspace_id=workspace_id, id=project_id, level_rank=level_rank)


def to_recipients(
    kind: str,
    target_id: uuid.UUID,
    *,
    workspace_id: uuid.UUID | None = None,
    ids: Iterable[uuid.UUID] = (),
) -> Recipients:
    """The recipients of a kind registered with :func:`register_recipients`; ``ids`` are
    more things its resolver looks at (the rows of a database)."""
    return Recipients(kind, workspace_id=workspace_id, id=target_id, ids=tuple(ids))


# (session, recipients, connected users) -> the ones who may receive the event.
Resolver = Callable[
    [AsyncSession, Recipients, Collection[uuid.UUID]], Awaitable[Collection[uuid.UUID]]
]


async def _users(
    session: AsyncSession, recipients: Recipients, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    named = set(recipients.user_ids) & set(user_ids)
    if recipients.workspace_id is None:
        return named
    # People named explicitly: guests of the workspace too.
    return await permissions.members_with_access(
        session, recipients.workspace_id, named, guests=True
    )


async def _workspace(
    session: AsyncSession, recipients: Recipients, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    if recipients.workspace_id is None:
        return ()
    return await permissions.members_with_access(session, recipients.workspace_id, user_ids)


async def _project(
    session: AsyncSession, recipients: Recipients, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    if recipients.workspace_id is None or recipients.id is None or recipients.level_rank is None:
        return ()
    return await permissions.readers_of(
        session, recipients.workspace_id, recipients.id, recipients.level_rank, user_ids
    )


async def _settings_reset(
    session: AsyncSession, recipients: Recipients, user_ids: Collection[uuid.UUID]
) -> Collection[uuid.UUID]:
    # Personal cache resets must also reach sessions held outside the workspace by two-step.
    if recipients.id is None:
        return ()
    return await permissions.members_with_access(session, recipients.id, user_ids, guests=True)


_resolvers: dict[str, Resolver] = {
    "workspace_settings_reset": _settings_reset,
    "users": _users,
    "workspace": _workspace,
    "project": _project,
}


def register_recipients(kind: str, resolver: Resolver) -> None:
    """Add a kind of recipients: ``resolver(session, recipients, user_ids)`` returns the users
    among ``user_ids`` who may see what is addressed to ``recipients.id``."""
    if kind in _resolvers:
        raise ValueError(f"A kind of recipients named {kind!r} is already registered")
    _resolvers[kind] = resolver


async def resolve(
    session: AsyncSession, recipients: Recipients, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """The users among ``user_ids`` who may receive the event right now."""
    resolver = _resolvers.get(recipients.kind)
    if resolver is None:
        logger.warning(
            "No resolver for the kind of recipients %r: nobody receives it", recipients.kind
        )
        return set()
    if not user_ids:
        return set()
    return set(await resolver(session, recipients, user_ids))
