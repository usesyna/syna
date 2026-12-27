"""The registry of notifications: where they come from and the one path that creates them.

A domain that notifies people registers two things:

* a :class:`Source` for each kind of place its notifications are about (a
  conversation, a page): which of them a principal can read now (as SQL, for
  lists and counts), who among some people can read one now, who silenced
  one, and how a notification is shown to a reader (the name of the place,
  an excerpt, the path in the app), always through the reader's access;
* producers, with :func:`on`: ``async (session, event) -> Iterable[Notice]``
  called for an event of ``syna.events`` in the transaction of the change. A
  :class:`Notice` names the people, the source and the target, never text.

:func:`create` is the one path to the store, used by producers and by domains
that compute their recipients themselves (messaging). It never notifies the
actor, a deactivated account, someone who cannot read the source at that
moment, someone who silenced it or, for what a person does to reach them, who
blocked that person, and creates each notification once. It does
not publish: :func:`publish` sends ``notification.created`` to the people
notified, once the change has written everything else. Deliveries outside the
app (e-mail, push) plug in with :func:`add_delivery`.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable
from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy import Select, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, realtime
from syna.auth.models import User
from syna.blocks import service as blocks
from syna.notifications.models import Notification
from syna.permissions import Principal

logger = logging.getLogger("syna.notifications")

__all__ = [
    "Notice",
    "Place",
    "Ref",
    "Rendered",
    "Source",
    "add_delivery",
    "create",
    "forget",
    "get_source",
    "on",
    "publish",
    "register_source",
    "sources",
    "to_readers",
]


@dataclass(frozen=True, slots=True)
class Ref:
    """A reference to something of a domain: ``("message", id)``, ``("page", id)``."""

    type: str
    id: uuid.UUID


@dataclass(frozen=True, slots=True)
class Notice:
    """What a producer asks for: notify these people of ``target`` in ``source``."""

    kind: str
    workspace_id: uuid.UUID
    user_ids: Collection[uuid.UUID]
    source: Ref
    target: Ref
    actor_id: uuid.UUID | None = None
    thread_id: uuid.UUID | None = None
    # Set by messaging, so that the notification goes with its conversation or message.
    conversation_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class Place:
    """One of the places a notification for several is about, as its reader may see it."""

    kind: str
    title: str | None
    path: str


@dataclass(slots=True)
class Rendered:
    """A notification as one reader sees it now."""

    # The name of the place: "#general", a page title. None where it has none (a
    # direct conversation).
    place: str | None
    # A short text of the target (a message, a comment), when there is one.
    excerpt: str | None
    # Where the web app opens it, from its root (built with ``syna.weblinks``).
    path: str
    extra: dict = field(default_factory=dict)
    withheld: bool = False
    level_rank: int | None = None
    # How many things it sums up, when it is one for several.
    count: int | None = None
    # When it tells of mentions that waited for a person: in how many places, and which.
    mentions: int = 0
    places: list[Place] = field(default_factory=list)


class Source(Protocol):
    """A kind of place notifications are about. Registered once per name."""

    name: str

    def tenancy(self) -> Select:
        """Source id and the workspace and project pairs needed for delivery."""
        ...

    def readable(self, principal: Principal, workspace_id: uuid.UUID | None) -> Select:
        """``SELECT id`` of the sources of this kind the principal can read now."""
        ...

    async def readers(
        self,
        session: AsyncSession,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        user_ids: Collection[uuid.UUID],
    ) -> set[uuid.UUID]:
        """The people among ``user_ids`` who can read the source now."""
        ...

    async def silenced(
        self, session: AsyncSession, source_id: uuid.UUID, user_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        """The people among ``user_ids`` who do not want to hear about the source now."""
        ...

    async def render(
        self, session: AsyncSession, principal: Principal, notifications: list[Notification]
    ) -> dict[uuid.UUID, Rendered]:
        """How each notification (by id) reads for the principal. Leave out what they
        cannot read."""
        ...


Producer = Callable[[AsyncSession, events.Event], Awaitable[Iterable[Notice]]]
Delivery = Callable[[AsyncSession, list[Notification]], Awaitable[None]]

_sources: dict[str, Source] = {}
_deliveries: list[Delivery] = []


def register_source(source: Source) -> None:
    if source.name in _sources:
        raise ValueError(f"A notification source named {source.name!r} is already registered")
    _sources[source.name] = source

    async def resolve(
        session: AsyncSession, recipients: realtime.Recipients, user_ids: Collection[uuid.UUID]
    ) -> set[uuid.UUID]:
        named = set(recipients.user_ids) & set(user_ids)
        if not named or recipients.workspace_id is None or recipients.id is None:
            return set()
        return await source.readers(session, recipients.workspace_id, recipients.id, named)

    realtime.register_recipients(f"notification_source:{source.name}", resolve)


def to_readers(
    source: Ref, workspace_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> realtime.Recipients:
    """These people, only while they can read the source when an event is delivered or
    replayed, and with the two-step requirement of its workspace: for what is personal to
    them about it (a notification, its read state)."""
    return realtime.Recipients(
        f"notification_source:{source.type}",
        workspace_id=workspace_id,
        id=source.id,
        user_ids=tuple(dict.fromkeys(user_ids)),
    )


def get_source(name: str) -> Source | None:
    return _sources.get(name)


def sources() -> list[Source]:
    return list(_sources.values())


def on(*actions: str) -> Callable[[Producer], Producer]:
    """Register a producer for events of ``syna.events``::

    @registry.on("comment.reply")
    async def _replied(session, event) -> list[Notice]: ...
    """

    def decorator(producer: Producer) -> Producer:
        async def handle(session: AsyncSession, event: events.Event) -> None:
            notices = list(await producer(session, event))
            created = []
            for notice in notices:
                created.extend(await create(session, notice))
            await publish(session, created)

        events.subscribe(handle, actions=actions)
        return producer

    return decorator


def add_delivery(delivery: Delivery) -> None:
    """Called with the notifications just created, in their transaction (e-mail, push)."""
    _deliveries.append(delivery)


async def create(session: AsyncSession, notice: Notice) -> list[Notification]:
    """Store the notification for the people who may get it; returns what was created."""
    source = _sources.get(notice.source.type)
    if source is None:
        logger.warning("No notification source %r: nothing created", notice.source.type)
        return []
    wanted = set(notice.user_ids) - {notice.actor_id}
    if not wanted:
        return []
    wanted = set(await session.scalars(select(User.id).where(User.id.in_(wanted), User.is_active)))
    if wanted:
        wanted = await source.readers(session, notice.workspace_id, notice.source.id, wanted)
    if wanted:
        wanted -= await source.silenced(session, notice.source.id, wanted)
    if wanted and notice.actor_id is not None and notice.kind in blocks.SOCIAL:
        wanted -= await blocks.who_blocked(session, notice.actor_id, wanted)
    if not wanted:
        return []
    created = list(
        await session.scalars(
            insert(Notification)
            .values(
                [
                    {
                        "workspace_id": notice.workspace_id,
                        "user_id": user_id,
                        "kind": notice.kind,
                        "source_type": notice.source.type,
                        "source_id": notice.source.id,
                        "target_type": notice.target.type,
                        "target_id": notice.target.id,
                        "thread_id": notice.thread_id,
                        "conversation_id": notice.conversation_id,
                        "message_id": notice.message_id,
                        "actor_id": notice.actor_id,
                    }
                    for user_id in sorted(wanted, key=str)
                ]
            )
            .on_conflict_do_nothing()
            .returning(Notification)
        )
    )
    for delivery in _deliveries:
        await delivery(session, created)
    return created


def event_data(notification: Notification) -> dict:
    """What ``notification.created`` carries: the same for every person notified."""
    return {
        "kind": notification.kind,
        "workspace_id": notification.workspace_id,
        "source": {"type": notification.source_type, "id": notification.source_id},
        "target": {"type": notification.target_type, "id": notification.target_id},
        "thread_id": notification.thread_id,
        "conversation_id": notification.conversation_id,
        "message_id": notification.message_id,
        "actor_id": notification.actor_id,
    }


async def publish(session: AsyncSession, notifications: list[Notification]) -> None:
    """Tell the people notified, one event per kind and target. Call it after the last
    write of the change."""
    groups: dict[tuple, list[Notification]] = {}
    for notification in notifications:
        key = (
            notification.kind,
            notification.source_type,
            notification.source_id,
            notification.target_type,
            notification.target_id,
        )
        groups.setdefault(key, []).append(notification)
    for group in groups.values():
        first = group[0]
        message_id = first.target_id if first.target_type == "message" else first.message_id
        await realtime.publish(
            session,
            "notification.created",
            event_data(first),
            to_readers(
                Ref(first.source_type, first.source_id),
                first.workspace_id,
                [notification.user_id for notification in group],
            ),
            subject=f"message:{message_id}" if message_id is not None else None,
        )


async def forget(
    session: AsyncSession,
    *,
    source: Ref | None = None,
    target: Ref | None = None,
    thread_id: uuid.UUID | None = None,
) -> None:
    """Delete the notifications of a source, a target or a thread that no longer exists."""
    conditions = []
    if source is not None:
        conditions += [
            Notification.source_type == source.type,
            Notification.source_id == source.id,
        ]
    if target is not None:
        conditions += [
            Notification.target_type == target.type,
            Notification.target_id == target.id,
        ]
    if thread_id is not None:
        conditions.append(Notification.thread_id == thread_id)
    if conditions:
        await session.execute(delete(Notification).where(*conditions))
