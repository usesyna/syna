"""What an agent turn of Ask Syna has read, and where what it writes may go.

In agent mode the assistant calls tools with the asker's access. Every content
row a turn loads (a memory item; a page, databases and their rows included; a
whiteboard; a conversation, for the messages read in it; a file a database names)
is noted in the turn's :class:`Provenance` with where it lives: workspace,
project, level and private audience. From it:

* :func:`level_floor`: the highest level read in each workspace. What the turn
  writes takes at least that level.
* :func:`check_target`: whether a proposed write may land somewhere. Derived
  content never widens the audience, so everyone who will read the target must
  already read every input: the same workspace, a level at or above each
  input's, and

  - in a project (:class:`Place`): inputs of that project or of projects the
    whole workspace reads, never content of a private audience, as for a living
    block (``automations.actions.page_scope``);
  - in a channel: what every reader of the channel reads, as for a rule posting
    there (``automations.actions.channel_reads``), the channel's own content
    included;
  - in a direct conversation: its own content, and what every participant reads,
    as for an answer of the assistant there (``search.readable_now_shared``).

  It judges the provenance it is given: pass the one :func:`recheck` returns to
  judge the rows as they are now. Memory items are checked as they are now too.
* :func:`recheck`: every row read again with the person's current access: what
  they can no longer read is withheld, and what moved (project, level, audience)
  is told apart.
* :func:`within_ceiling`: the rows that may be sent to the answering workspace's
  model, under the external processing ceiling, as Ask's retrieval does.
* :func:`audience_preview`: who will read a target, counted by role and clearance.

Access is never decided here: every read goes through the functions of the
domains, built on ``syna.permissions``.
"""

import dataclasses
import enum
import itertools
import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import (
    Boolean,
    Integer,
    Select,
    SQLColumnExpression,
    String,
    Uuid,
    and_,
    column,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from syna import derived, llm, permissions
from syna.audiences.preview import Readers, people_readers, project_readers
from syna.auth.principal import principal_of_user
from syna.automations.actions import (
    channel_has_guests,
    channel_reads,
    inputs_in_scope,
    page_scope,
    within_connection_audience,
)
from syna.databases.access import Reader
from syna.llm import settings as llm_settings
from syna.memory.access import as_read, readable_items
from syna.memory.models import MemoryItem
from syna.messaging import access as conversation_access
from syna.messaging.assistant import reader_principals
from syna.messaging.mirror import _placement as memory_placement
from syna.messaging.models import Conversation, ConversationKind, ConversationMember, Message
from syna.pages import service as pages
from syna.pages.models import Page
from syna.permissions import Principal
from syna.search import service as search
from syna.storage.models import Attachment
from syna.whiteboards import service as whiteboards
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Project, ProjectVisibility, Workspace, WorkspaceMember
from syna.workspaces.settings import get_settings

__all__ = [
    "Ceiling",
    "ContentRow",
    "InConversation",
    "Place",
    "Provenance",
    "Rechecked",
    "Refusal",
    "Source",
    "SourceKind",
    "audience_preview",
    "check_target",
    "level_floor",
    "marked",
    "place_of_page",
    "place_of_whiteboard",
    "private_projects",
    "private_projects_of",
    "readable_by_id",
    "readable_rows",
    "recheck",
    "recorded_sources_readable",
    "restricted_sources",
    "source_of",
    "within_ceiling",
]


# --- What a turn read -------------------------------------------------------------


class SourceKind(enum.StrEnum):
    ITEM = "memory_item"
    PAGE = "page"
    WHITEBOARD = "whiteboard"
    CONVERSATION = "conversation"
    MESSAGE = "message"
    # A file of a project, named by a database: its name, type and size are given.
    ATTACHMENT = "attachment"


type SourceKey = tuple[SourceKind, uuid.UUID]
type ContentRow = MemoryItem | Page | Whiteboard | Conversation | Attachment | Source


@dataclass(frozen=True, slots=True)
class Source:
    """A content row a turn read, and where it lives."""

    kind: SourceKind
    id: uuid.UUID
    workspace_id: uuid.UUID
    # None for a direct or group conversation: it has no project and no level.
    project_id: uuid.UUID | None
    level_rank: int | None
    # Set for content of a private audience: a private channel, a direct conversation.
    audience_id: uuid.UUID | None
    # Read while its project was private (:func:`marked`): what was read may go only where
    # content of a private project may, even once the project is opened to the workspace.
    project_private: bool = field(default=False, compare=False)

    conversation_id: uuid.UUID | None = None
    # Of a row read for an external person, whom it named to them then: what was written from
    # it is theirs while they may know of them all (``databases.rows.people_lost``).
    people: frozenset[uuid.UUID] | None = field(default=None, compare=False)

    @property
    def key(self) -> SourceKey:
        return self.kind, self.id


def source_of(row: ContentRow) -> Source:
    """The source a loaded row stands for, as the row is."""
    match row:
        case Source():
            return row
        case MemoryItem():
            return Source(
                SourceKind.ITEM,
                row.id,
                row.workspace_id,
                row.project_id,
                row.level_rank,
                row.audience_id,
            )
        case Page():
            return Source(
                SourceKind.PAGE,
                row.id,
                row.workspace_id,
                row.project_id,
                row.level_rank,
                row.audience_id,
            )
        case Whiteboard():
            return Source(
                SourceKind.WHITEBOARD,
                row.id,
                row.workspace_id,
                row.project_id,
                row.level_rank,
                None,
            )
        case Attachment():
            return Source(
                SourceKind.ATTACHMENT,
                row.id,
                row.workspace_id,
                row.project_id,
                row.level_rank,
                None,
            )
        case Conversation():
            return Source(
                SourceKind.CONVERSATION,
                row.id,
                row.workspace_id,
                row.project_id,
                row.level_rank,
                row.limited_to,
            )
    raise TypeError(f"Not a content row: {type(row).__name__}")


@dataclass
class Provenance:
    """The content rows a turn has read, built up as its tools return."""

    sources: dict[SourceKey, Source] = field(default_factory=dict)

    def add(self, *rows: ContentRow) -> None:
        for row in rows:
            self.note(source_of(row))

    def note(self, source: Source) -> None:
        """Record a source. Read again, it never counts as more widely readable than when it
        was first read: what a turn holds may be older than the row as it is now. It keeps
        the highest level it was read at, and where it was first read: its workspace and
        project, the private audience it was restricted to, a project private then."""
        earlier = self.sources.get(source.key)
        if earlier is not None:
            levels = [
                level for level in (earlier.level_rank, source.level_rank) if level is not None
            ]
            source = dataclasses.replace(
                source,
                workspace_id=earlier.workspace_id,
                project_id=earlier.project_id,
                level_rank=max(levels) if levels else None,
                audience_id=earlier.audience_id or source.audience_id,
                project_private=earlier.project_private or source.project_private,
                people=earlier.people
                if source.people is None
                else source.people | (earlier.people or frozenset()),
            )
        self.sources[source.key] = source

    def dump(self) -> list[dict[str, Any]]:
        """JSON for storage (a proposal keeps what it was derived from)."""
        return [
            {
                "kind": source.kind.value,
                "id": str(source.id),
                "workspace_id": str(source.workspace_id),
                "project_id": _text(source.project_id),
                "level_rank": source.level_rank,
                "audience_id": _text(source.audience_id),
                "project_private": source.project_private,
                **(
                    {"conversation_id": str(source.conversation_id)}
                    if source.conversation_id
                    else {}
                ),
                **(
                    {"people": sorted(map(str, source.people))} if source.people is not None else {}
                ),
            }
            for source in self.sources.values()
        ]

    @classmethod
    def load(cls, data: Iterable[dict[str, Any]]) -> "Provenance":
        provenance = cls()
        for entry in data:
            provenance.note(
                Source(
                    SourceKind(entry["kind"]),
                    uuid.UUID(entry["id"]),
                    uuid.UUID(entry["workspace_id"]),
                    _uuid(entry["project_id"]),
                    entry["level_rank"],
                    _uuid(entry["audience_id"]),
                    entry.get("project_private", False),
                    _uuid(entry.get("conversation_id")),
                    frozenset(map(uuid.UUID, entry["people"])) if "people" in entry else None,
                )
            )
        return provenance


def private_projects_of(user_id: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    """The private projects of every workspace the person belongs to: every project they may
    read, whichever workspace a turn reads it in."""
    return select(Project.id).where(
        Project.workspace_id.in_(
            select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user_id)
        ),
        Project.visibility == ProjectVisibility.PRIVATE,
    )


async def private_projects(session: AsyncSession, user_id: uuid.UUID) -> frozenset[uuid.UUID]:
    """The private projects the person may read in (:func:`private_projects_of`), read before
    what is read in them: content read after it in one of them was read while it was private
    (:func:`marked`)."""
    return frozenset(await session.scalars(private_projects_of(user_id)))


def marked(provenance: Provenance, private: Collection[uuid.UUID]) -> Provenance:
    """The sources, each marked when its project is among ``private``, the projects private
    before it was read: opened to the workspace later, what was read stays as restricted
    (:func:`check_target`)."""
    result = Provenance()
    for source in provenance.sources.values():
        restricted = source.project_private or source.project_id in private
        result.note(dataclasses.replace(source, project_private=restricted))
    return result


def _text(value: uuid.UUID | None) -> str | None:
    return None if value is None else str(value)


def _uuid(value: str | None) -> uuid.UUID | None:
    return None if value is None else uuid.UUID(value)


def level_floor(provenance: Provenance) -> dict[uuid.UUID, int]:
    """The highest level read in each workspace: the lowest level what is written there may
    take. Direct conversations have no level: their content goes nowhere but back to them."""
    floor: dict[uuid.UUID, int] = {}
    for source in provenance.sources.values():
        if source.level_rank is not None:
            floor[source.workspace_id] = max(
                floor.get(source.workspace_id, source.level_rank), source.level_rank
            )
    return floor


# --- Where a write goes -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Place:
    """Content written into a project at a level: a page (new, under a parent, or changed),
    a database or its rows, a whiteboard, a fact, a note. Its readers are those of the
    project at that level, wherever it sits in the tree."""

    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    # Who else reads what is written there, through a page given to them alone
    # (``syna.grants``): that page, and the people.
    given: tuple[uuid.UUID, frozenset[uuid.UUID]] | None = None


@dataclass(frozen=True, slots=True)
class InConversation:
    """A message posted in a channel or a direct conversation, in a thread or not."""

    conversation_id: uuid.UUID


type Target = Place | InConversation


async def place_of_page(
    session: AsyncSession, principal: Principal, page_id: uuid.UUID
) -> Place | None:
    """Where a page, a database or a row is, when the person reads it and it is not trashed;
    a new page under it is placed in its project, at the level chosen for it."""
    found = await pages.find_page(session, principal, page_id)
    if found is None or found.page.trashed_at is not None:
        return None
    return Place(found.page.workspace_id, found.page.project_id, found.page.level_rank)


async def place_of_whiteboard(
    session: AsyncSession, principal: Principal, whiteboard_id: uuid.UUID
) -> Place | None:
    found = await whiteboards.find_whiteboard(session, principal, whiteboard_id)
    if found is None or found.whiteboard.trashed_at is not None:
        return None
    board = found.whiteboard
    return Place(board.workspace_id, board.project_id, board.level_rank)


# Why a target is refused:
# ``target``: the person cannot read it (or place content there at that level);
# ``workspace``: an input belongs to another workspace;
# ``private_audience``: an input is restricted to an audience the target does not have;
# ``level``: an input is above the target's level (``level_floor`` is the lowest allowed);
# ``project``: an input is in a project not every reader of the target reaches;
# ``readers``: someone who reads the target does not read an input (a guest, a participant);
# ``changed``: a memory item is no longer where it was read; read it again.
type RefusalReason = Literal[
    "target", "workspace", "private_audience", "level", "project", "readers", "changed"
]


@dataclass(frozen=True, slots=True)
class Refusal:
    reason: RefusalReason
    # The inputs that cause it; empty for ``target``.
    sources: frozenset[SourceKey] = frozenset()
    level_floor: int | None = None


async def check_target(
    session: AsyncSession,
    principal: Principal,
    provenance: Provenance,
    target: Target,
    *,
    arriving: Mapping[uuid.UUID, int] | None = None,
) -> Refusal | None:
    """Why what a turn derived from ``provenance`` may not be written to ``target``; None
    when it may (the trust rule "derived content never widens the audience"). An input read
    in a private project since opened to the workspace has ``changed``: what was read then
    may no longer be in it, and is judged by nothing but the project as it is now.
    ``arriving`` are inputs about to go to the project of a :class:`Place` with it, each at
    its level there: looked up as they are now, they are judged where they will be."""
    opened = await _opened(session, provenance)
    if opened:
        return Refusal("changed", _keys(opened))
    if isinstance(target, Place):
        access = await permissions.get_project_access(session, principal, target.project_id)
        if (
            access is None
            or access.workspace_id != target.workspace_id
            or access.clearance_rank < target.level_rank
        ):
            return Refusal("target")
        refusal = await _check_place(session, provenance, target, arriving or {})
        return refusal or await _check_given(session, provenance, target)
    found = await conversation_access.get_access(session, principal, target.conversation_id)
    if found is None or found.conversation.archived_at is not None:
        return Refusal("target")
    if found.conversation.kind is ConversationKind.CHANNEL:
        return await _check_channel(session, provenance, found.conversation)
    return await _check_direct(session, provenance, found.conversation)


async def _opened(session: AsyncSession, provenance: Provenance) -> list[Source]:
    """The inputs read while their project was private, which it no longer is."""
    marked_private = [s for s in provenance.sources.values() if s.project_private]
    if not marked_private:
        return []
    still = set(
        await session.scalars(
            select(Project.id).where(
                Project.id.in_({s.project_id for s in marked_private}),
                Project.visibility == ProjectVisibility.PRIVATE,
            )
        )
    )
    return [s for s in marked_private if s.project_id not in still]


def _keys(sources: Iterable[Source]) -> frozenset[SourceKey]:
    return frozenset(source.key for source in sources)


def _common(
    sources: list[Source],
    workspace_id: uuid.UUID,
    audience_id: uuid.UUID | None,
    level_rank: int | None,
) -> Refusal | None:
    """The workspace, the private audience and the level of every input."""
    elsewhere = [source for source in sources if source.workspace_id != workspace_id]
    if elsewhere:
        return Refusal("workspace", _keys(elsewhere))
    private = [source for source in sources if source.audience_id not in (None, audience_id)]
    if private:
        return Refusal("private_audience", _keys(private))
    if level_rank is not None:
        above = [
            source
            for source in sources
            if source.level_rank is not None and source.level_rank > level_rank
        ]
        if above:
            floor = max(source.level_rank for source in above if source.level_rank is not None)
            return Refusal("level", _keys(above), floor)
    return None


# ``page_scope`` leaves out the memory item of the page a block is on; a target has none.
_NO_PAGE = uuid.UUID(int=0)


async def _check_place(
    session: AsyncSession, provenance: Provenance, target: Place, arriving: Mapping[uuid.UUID, int]
) -> Refusal | None:
    sources = list(provenance.sources.values())
    refusal = _common(sources, target.workspace_id, None, target.level_rank)
    if refusal is not None:
        return refusal
    scope = await page_scope(
        session, target.workspace_id, target.project_id, target.level_rank, _NO_PAGE
    )
    wider = [source for source in sources if source.project_id not in scope.project_ids]
    if wider:
        return Refusal("project", _keys(wider))
    items = [source for source in sources if source.kind is SourceKind.ITEM]
    placed = {id_: (target.project_id, rank) for id_, rank in arriving.items()}
    if items and not await inputs_in_scope(
        session, [item.id for item in items], scope, arriving=placed
    ):
        return Refusal("changed", _keys(items))
    return None


async def _check_given(
    session: AsyncSession, provenance: Provenance, target: Place
) -> Refusal | None:
    """Who reads the target through a page given to them reads nothing else of its project:
    the inputs must be that page, or something they read on their own."""
    if target.given is None:
        return None
    page_id, people = target.given
    others = [source for source in provenance.sources.values() if source.id != page_id]
    for user_id in sorted(people) if others else ():
        principal = await principal_of_user(session, user_id)
        readable = await readable_by_id(session, principal, {source.id for source in others})
        unread = [source for source in others if source.id not in readable]
        if unread:
            return Refusal("readers", _keys(unread))
    return None


async def _check_channel(
    session: AsyncSession, provenance: Provenance, channel: Conversation
) -> Refusal | None:
    assert channel.project_id is not None
    sources = list(provenance.sources.values())
    audience_id = channel.limited_to
    refusal = _common(sources, channel.workspace_id, audience_id, channel.level_rank)
    if refusal is not None:
        return refusal
    wider = [
        source
        for source in sources
        if source.project_id is not None
        and not await within_connection_audience(session, channel.project_id, source.project_id)
    ]
    if wider:
        return Refusal("project", _keys(wider))
    # Guests read the channel and nothing else.
    others = [
        source
        for source in sources
        if source.key != (SourceKind.CONVERSATION, channel.id)
        and source.conversation_id != channel.id
    ]
    if others and await channel_has_guests(session, channel):
        return Refusal("readers", _keys(others))
    items = [source for source in sources if source.kind is SourceKind.ITEM]
    if items and not await channel_reads(session, channel, [item.id for item in items]):
        return Refusal("readers", _keys(items))
    return None


async def _check_direct(
    session: AsyncSession, provenance: Provenance, conversation: Conversation
) -> Refusal | None:
    sources = list(provenance.sources.values())
    audience_id = conversation.audience_id
    refusal = _common(sources, conversation.workspace_id, audience_id, None)
    if refusal is not None:
        return refusal
    # What is not the conversation's own content must be read by every participant.
    shared = [source for source in sources if source.audience_id is None]
    if not shared:
        return None
    readers = await conversation_access.readers_now(session, conversation)
    unread: list[Source] = []
    items = [source for source in shared if source.kind is SourceKind.ITEM]
    if items:
        readable = await search.readable_now_shared(
            session,
            await reader_principals(session, conversation),
            [item.id for item in items],
            workspace_id=conversation.workspace_id,
            audience_id=audience_id,
        )
        unread += [item for item in items if item.id not in readable]
    for source in shared:
        if source.kind is SourceKind.ITEM:
            continue
        if source.kind in (SourceKind.CONVERSATION, SourceKind.MESSAGE):
            channel = await session.get(
                Conversation, source.conversation_id or source.id, populate_existing=True
            )
            reads = (
                set()
                if channel is None
                else await conversation_access.readers(session, channel, readers)
            )
        else:
            assert source.project_id is not None
            assert source.level_rank is not None
            reads = await permissions.readers_of(
                session, source.workspace_id, source.project_id, source.level_rank, readers
            )
        if reads != readers:
            unread.append(source)
    if unread:
        return Refusal("readers", _keys(unread))
    return None


# --- Read again ---------------------------------------------------------------------


def restricted_sources(
    principal: Principal, provenance: SQLColumnExpression
) -> Select[tuple[uuid.UUID]]:
    """IDs whose recorded scope the credential cannot read, for a JSONB provenance array."""
    source = (
        func.jsonb_to_recordset(provenance)
        .table_valued(
            column("id", Uuid),
            column("kind", String),
            column("conversation_id", Uuid),
            column("workspace_id", Uuid),
            column("project_id", Uuid),
            column("level_rank", Integer),
            column("audience_id", Uuid),
            column("project_private", Boolean),
        )
        .render_derived(with_types=True)
    )
    scope = (
        permissions.access_scope(principal)
        .add_columns(permissions.private_project_grant().label("private_grant"))
        .cte()
    )
    readable = (
        select(1)
        .select_from(scope)
        .where(
            scope.c.workspace_id == source.c.workspace_id,
            or_(source.c.project_private.is_not(True), scope.c.private_grant),
            permissions.content_visible(
                principal,
                scope,
                source.c.project_id,
                source.c.level_rank,
                audience_id=source.c.audience_id,
            ),
        )
        .exists()
    )
    in_conversation = source.c.kind.in_((SourceKind.CONVERSATION, SourceKind.MESSAGE))
    if permissions.reaches_conversations(principal):
        # Guests read channels they have joined, at their workspace clearance.
        guests = permissions.guest_scope(principal).subquery()
        member = (
            select(1)
            .select_from(guests)
            .join(ConversationMember, ConversationMember.workspace_id == guests.c.workspace_id)
            .where(
                in_conversation,
                ConversationMember.conversation_id
                == func.coalesce(source.c.conversation_id, source.c.id),
                ConversationMember.user_id == principal.user_id,
                guests.c.workspace_id == source.c.workspace_id,
                guests.c.clearance_rank >= source.c.level_rank,
                permissions.active_project(source.c.project_id),
                permissions.audience_visible(principal, source.c.audience_id),
            )
            .exists()
        )
        readable = or_(readable, member)
    if conversation_access.reaches_direct(principal):
        workspaces = permissions.workspace_scope(principal, guests=True).subquery()
        readable = or_(
            readable,
            and_(
                in_conversation,
                source.c.project_id.is_(None),
                source.c.level_rank.is_(None),
                source.c.workspace_id.in_(select(workspaces.c.workspace_id)),
                source.c.audience_id.in_(permissions.audiences_reached(principal)),
            ),
        )
    return select(source.c.id).where(readable.is_not(True))


async def recorded_sources_readable(
    session: AsyncSession, principal: Principal, recorded: Collection[dict[str, Any]] | None
) -> bool:
    """Check a snapshot already loaded for replay against the credential's access now."""
    if not recorded:
        return True
    denied = restricted_sources(principal, literal(list(recorded), JSONB))
    return await session.scalar(denied.limit(1)) is None


@dataclass(frozen=True, slots=True)
class Rechecked:
    # Rows the person can no longer read (gone, trashed, out of reach): withhold them.
    unreadable: frozenset[SourceKey]
    # Rows still read that changed project, level or audience since they were read.
    moved: frozenset[SourceKey]
    # The rows still read, as they are now.
    current: Provenance

    @property
    def changed(self) -> bool:
        return bool(self.unreadable or self.moved)


# Ids looked up at once: a statement takes at most 65,535 parameters, and a turn may hold
# every row of the databases it counted.
LOOKUP_BATCH = 10_000


async def readable_rows(
    session: AsyncSession,
    principal: Principal,
    ids: dict[SourceKind, Collection[uuid.UUID]],
    *,
    in_trash: bool = False,
) -> list[ContentRow]:
    """The rows among ``ids`` the person reads now, as they are now: pages and whiteboards
    in the trash only with ``in_trash`` (an agent turn may read the trash). Looked up in
    batches of :data:`LOOKUP_BATCH` ids."""
    rows: list[ContentRow] = []
    for kind, wanted in ids.items():
        for batch in itertools.batched(dict.fromkeys(wanted), LOOKUP_BATCH):
            rows += await _readable_batch(session, principal, {kind: batch}, in_trash=in_trash)
    return rows


async def _readable_batch(
    session: AsyncSession,
    principal: Principal,
    ids: dict[SourceKind, Collection[uuid.UUID]],
    *,
    in_trash: bool,
) -> list[ContentRow]:
    rows: list[ContentRow] = []
    if ids.get(SourceKind.ITEM):
        rows += await session.scalars(
            readable_items(principal)
            .where(MemoryItem.id.in_(list(ids[SourceKind.ITEM])))
            .execution_options(populate_existing=True)
        )
        await as_read(session, principal, rows)
    if ids.get(SourceKind.PAGE):
        found = await session.execute(
            pages.visible_pages(principal)
            .where(
                ~derived.hidden_rules(Page.id).exists(),
                Page.id.in_(list(ids[SourceKind.PAGE])),
                or_(Page.trashed_at.is_(None), in_trash),
            )
            .execution_options(populate_existing=True)
        )
        rows += [row.Page for row in found]
    if ids.get(SourceKind.WHITEBOARD):
        found = await session.execute(
            whiteboards.visible_whiteboards(principal)
            .where(
                Whiteboard.id.in_(list(ids[SourceKind.WHITEBOARD])),
                or_(Whiteboard.trashed_at.is_(None), in_trash),
            )
            .execution_options(populate_existing=True)
        )
        rows += [row.Whiteboard for row in found]
    if ids.get(SourceKind.MESSAGE):
        messages = await session.execute(
            conversation_access.readable_conversations(principal)
            .join(Message, Message.conversation_id == Conversation.id)
            .with_only_columns(Message.id, Conversation)
            .where(Message.id.in_(ids[SourceKind.MESSAGE]), Message.deleted_at.is_(None))
            .execution_options(populate_existing=True)
        )
        for message_id, conversation in messages:
            rows.append(
                dataclasses.replace(
                    source_of(conversation),
                    kind=SourceKind.MESSAGE,
                    id=message_id,
                    conversation_id=conversation.id,
                )
            )
    if ids.get(SourceKind.CONVERSATION):
        found = await session.execute(
            conversation_access.readable_conversations(principal)
            .where(Conversation.id.in_(list(ids[SourceKind.CONVERSATION])))
            .execution_options(populate_existing=True)
        )
        rows += [row[0] for row in found]
    if ids.get(SourceKind.ATTACHMENT):
        rows += await session.scalars(
            select(Attachment)
            .where(
                Attachment.id.in_(list(ids[SourceKind.ATTACHMENT])),
                Attachment.trashed_at.is_(None),
                Reader(principal).can_read(
                    Attachment.project_id, Attachment.level_rank, Attachment.audience_id
                ),
            )
            .execution_options(populate_existing=True)
        )
    return rows


async def readable_by_id(
    session: AsyncSession,
    principal: Principal,
    ids: Collection[uuid.UUID],
    *,
    in_trash: bool = False,
) -> dict[uuid.UUID, ContentRow]:
    """The content rows among ``ids``, of any kind, that the person reads now."""
    if not ids:
        return {}
    rows = await readable_rows(
        session, principal, dict.fromkeys(SourceKind, ids), in_trash=in_trash
    )
    return {row.id: row for row in rows}


async def recheck(
    session: AsyncSession, principal: Principal, provenance: Provenance, *, in_trash: bool = False
) -> Rechecked:
    """Every row read again with the person's access as it is now; a page or a whiteboard
    in the trash counts as unreadable, unless ``in_trash``."""
    ids: dict[SourceKind, list[uuid.UUID]] = {kind: [] for kind in SourceKind}
    for kind, row_id in provenance.sources:
        ids[kind].append(row_id)
    rows = await readable_rows(session, principal, ids, in_trash=in_trash)
    current = Provenance()
    for row in rows:
        current.note(source_of(row))
    moved = frozenset(
        key for key, source in current.sources.items() if provenance.sources[key] != source
    )
    # Current access also proves access to an unchanged scope, except when the
    # original private project may since have opened to the whole workspace.
    check = Provenance(
        {
            key: provenance.sources[key]
            for key in current.sources
            if key in moved or provenance.sources[key].project_private
        }
    )
    if check.sources:
        denied = set(
            await session.scalars(restricted_sources(principal, literal(check.dump(), JSONB)))
        )
        for key in check.sources:
            if key[1] in denied:
                del current.sources[key]
    unreadable = frozenset(provenance.sources.keys() - current.sources.keys())
    return Rechecked(unreadable, moved - unreadable, current)


# --- External processing --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ceiling:
    # The rows that may be sent to the answering workspace's model, with their level.
    sendable: dict[SourceKey, int]
    # The others: above a ceiling, from a workspace with another provider, or a direct
    # conversation the memory does not hold.
    left_out: frozenset[SourceKey]

    @property
    def level_rank(self) -> int:
        """The level of what is sent, for the gateway's own ceiling check."""
        return max(self.sendable.values(), default=0)


async def within_ceiling(
    session: AsyncSession, provenance: Provenance, workspace_id: uuid.UUID
) -> Ceiling:
    """What may be sent to the model of ``workspace_id``, as Ask's retrieval decides it.

    A row is sent at its level when that level is within the current ceiling of its
    own workspace and of the answering one. A row of another workspace only when both
    workspaces use the instance's own chat model. The content of a direct conversation
    is classified as the memory classifies it (``syna.messaging.mirror``): the default
    level of the workspace's default project; when the memory does not hold it
    (excluded, direct messages not indexed), it is never sent.
    """
    sources = list(provenance.sources.values())
    found = await session.scalars(
        select(Workspace)
        .where(Workspace.id.in_({workspace_id, *(source.workspace_id for source in sources)}))
        .execution_options(populate_existing=True)
    )
    workspaces = {workspace.id: workspace for workspace in found}
    ceilings = {
        workspace.id: get_settings(workspace).external_processing_max_rank
        for workspace in workspaces.values()
    }
    shared = await _sharing_the_model(session, workspaces, workspace_id)
    sendable: dict[SourceKey, int] = {}
    for source in sources:
        if source.workspace_id not in shared:
            continue
        level = source.level_rank
        if source.project_id is None:
            level = await _direct_level(session, source.conversation_id or source.id)
        if level is None:
            continue
        own, answering = ceilings[source.workspace_id], ceilings[workspace_id]
        if all(ceiling is None or level <= ceiling for ceiling in (own, answering)):
            sendable[source.key] = level
    return Ceiling(sendable, frozenset(provenance.sources.keys() - sendable.keys()))


async def _sharing_the_model(
    session: AsyncSession, workspaces: dict[uuid.UUID, Workspace], answering: uuid.UUID
) -> set[uuid.UUID]:
    """The workspaces whose content may reach the answering workspace's model: itself, and
    the others when both use the instance's own model."""

    async def instance_model(workspace: Workspace) -> bool:
        try:
            model = await llm_settings.resolve(session, workspace, "chat")
        except llm.NotConfigured:
            return False
        return model.source == "instance"

    if answering not in workspaces:
        return set()
    shared = {answering}
    if await instance_model(workspaces[answering]):
        for workspace in workspaces.values():
            if workspace.id != answering and await instance_model(workspace):
                shared.add(workspace.id)
    return shared


async def _direct_level(session: AsyncSession, conversation_id: uuid.UUID) -> int | None:
    conversation = await session.get(Conversation, conversation_id, populate_existing=True)
    if conversation is None:
        return None
    placement = await memory_placement(session, conversation)
    return None if placement is None else placement.level_rank


# --- Who will read it ---------------------------------------------------------------


async def audience_preview(
    session: AsyncSession, target: Target, level_rank: int | None = None
) -> Readers:
    """Who will read what is written to ``target``, counted by role and clearance.

    For a place, at ``level_rank`` (its own level when None: the person may choose
    another before confirming). For a conversation, who reads it now; a message takes
    the conversation's level, so ``level_rank`` does not apply.
    """
    if isinstance(target, Place):
        level = target.level_rank if level_rank is None else level_rank
        return await project_readers(session, target.workspace_id, target.project_id, level)
    conversation = await session.get_one(Conversation, target.conversation_id)
    readers = await conversation_access.readers_now(session, conversation)
    return await people_readers(
        session, conversation.workspace_id, readers, project_id=conversation.project_id
    )
