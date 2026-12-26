"""Writes the assistant proposes in an agent turn, applied only when the person confirms.

A write tool the assistant calls in agent mode never runs during the turn. :func:`propose`
checks it as the tool would be called (its arguments, a target the person can edit), applies
the derived-content rule to what the turn had read (``syna.ask.provenance``: the level is
raised to the level floor, a target that would widen the audience of an input is refused),
and stores a proposal with a preview: what is written, where, at which level and who will
read it. The model is told that it was proposed and not applied.

:func:`apply` runs it, from the person's browser session only, for the person who asked:
the person may change the project, the level (never below the floor) and the title first.
Everything is checked again: what the turn read, the target, and who will read it, which
must not be wider than the preview the person saw (otherwise ``ask.proposal_stale`` with a
fresh preview, to confirm again). The tool then runs through ``syna.mcp.invoke`` as the
assistant: its own checks, its locks, its audit entry (``assistant.write`` with the
proposal), and inside that call the turn's inputs, the target and who reads it are resolved
and checked once more, as they are then: a target that moved or changed level, more readers
than confirmed or a change of access up to the write stops it. A page changed since the
preview makes the proposal stale. :func:`discard` drops one, :func:`discard_pending_of_turn`
those of a stopped turn. A proposal expires after :data:`EXPIRY`; expiry is read from the
clock when a proposal is shown or confirmed.

:func:`from_answer` makes a proposal from a saved answer without a model: save it as a
page (``create_page`` with its citations), create a task (``create_rows`` in a database
with a title property) or add it as a fact (``add_fact`` with its sources as evidence).
It is derived from everything the answer depended on, checked again first, and confirmed
like any other proposal.
"""

import contextlib
import dataclasses
import re
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from fastapi import HTTPException, status
from pydantic import ValidationError
from pydantic_core import to_jsonable_python
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history, permissions
from syna.ask import conversations
from syna.ask.models import AskConversation, AskProposal, AskTurn
from syna.ask.provenance import (
    ContentRow,
    InConversation,
    Place,
    Provenance,
    Rechecked,
    Refusal,
    SourceKind,
    Target,
    audience_preview,
    check_target,
    level_floor,
    marked,
    private_projects,
    readable_by_id,
    recheck,
)
from syna.ask.schemas import (
    AnswerAction,
    AskAnswerAction,
    AskProposalClearanceCount,
    AskProposalEdits,
    AskProposalLevel,
    AskProposalNamed,
    AskProposalOut,
    AskProposalPreview,
    AskProposalReaders,
    AskProposalRoleCount,
    AskProposalTarget,
    AskProposalThread,
    AskProposalTrashed,
    ProposalField,
    ProposalStatus,
)
from syna.audiences.preview import people_readers
from syna.auth.models import User
from syna.databases.access import get_database
from syna.databases.invited import INVITED, invited_among
from syna.databases.models import Database, DatabaseForm, DatabaseRow, DatabaseView
from syna.databases.properties import (
    OPTION_TYPES,
    REFERENCE_TYPES,
    PropertyType,
    Schema,
    mention_key,
    mentioned_users,
)
from syna.errors import ApiError
from syna.favourites import router as favourites
from syna.mcp import content
from syna.memory import personal
from syna.memory.access import readable_items, without_conversations
from syna.memory.models import MemoryItem, MemoryKind
from syna.memory.service import matches_ids
from syna.messaging import access as conversation_access
from syna.messaging import messages
from syna.messaging.models import Conversation, Message
from syna.pages import branch_history, dependencies
from syna.pages import service as pages
from syna.pages.models import DOCUMENT_KINDS, Page, PageKind
from syna.permissions import Principal, Role
from syna.storage.models import Attachment
from syna.whiteboards import service as whiteboards
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import ConfidentialityLevel, Project, Workspace, WorkspaceMember

if TYPE_CHECKING:
    from syna.mcp import tools

__all__ = [
    "EXPIRY",
    "TRASH_TOOLS",
    "WRITE_TOOLS",
    "ProposalRefused",
    "ProposalStatus",
    "Proposed",
    "Shown",
    "apply",
    "discard",
    "discard_pending_of_turn",
    "editable",
    "from_answer",
    "list_proposals",
    "of_turns",
    "out",
    "propose",
    "undo",
    "view",
]

# The writes the assistant may propose. Everything else that writes (purges, levels,
# moves, the properties of a database, channels and their members, scheduling, editing or deleting
# messages) stays with a person in Syna.
FAVOURITE_TOOLS = frozenset({"add_favourite", "remove_favourite", "reorder_favourites"})
WRITE_TOOLS = frozenset(
    {
        "create_page",
        "update_page",
        "add_fact",
        "create_note",
        "create_rows",
        "update_row",
        "update_rows",
        "create_view",
        "create_whiteboard",
        "add_whiteboard_elements",
        "add_whiteboard_diagram",
        "post_message",
        "trash_page",
        "trash_rows",
        "trash_whiteboard",
        "remember_about_me",
        *FAVOURITE_TOOLS,
    }
)
# Kept for the person alone (``syna.memory.personal``): its only reader is the person.
REMEMBER = "remember_about_me"
# Trashing takes content away from its readers: it never widens who reads anything.
TRASH_TOOLS = frozenset({"trash_page", "trash_rows", "trash_whiteboard"})
_ROW_TOOLS = frozenset({"create_rows", "update_row", "update_rows"})
# Nothing of what the turn read is stored as the content of what these write.
_NO_CONTENT = TRASH_TOOLS | {"create_view"}
# Tools that write in content that is there already.
_CHANGES = frozenset(
    {
        "update_page",
        "update_row",
        "update_rows",
        "add_whiteboard_elements",
        "add_whiteboard_diagram",
    }
)
# Tools that create content at a level of their own (``level_rank``).
_LEVEL_TOOLS = frozenset({"create_page", "create_note", "create_whiteboard", "add_fact"})
# What the person may change before confirming, by tool.
_EDITABLE: dict[str, tuple[ProposalField, ...]] = {
    "create_page": ("project", "level", "title"),
    "create_note": ("project", "level", "title"),
    "create_whiteboard": ("project", "level", "title"),
    "add_fact": ("project", "level", "title"),
    "update_page": ("title",),
    "update_row": ("title",),
}
# A refusal of the tool that means the target changed since the preview.
_CONFLICTS = frozenset({"page.version_conflict", "database.conflict"})

EXPIRY = timedelta(hours=24)
# What an agent proposes waits longer: nobody is there when it does (``syna.agents``).
AGENT_EXPIRY = timedelta(days=7)

type Json = dict[str, Any]


def _mcp() -> tuple[Any, Any]:
    """The MCP invoker and tools, imported when first used: ``syna.mcp.tools`` imports the
    router of this domain."""
    from syna.mcp import invoke, tools

    return invoke, tools


class ProposalRefused(Exception):
    """Why a write cannot be proposed: a stable ``code`` and a sentence for the model."""

    def __init__(self, code: str, message: str, **params: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.params = params
        # The content rows the target was resolved to before it was refused: what the
        # refusal tells about, given to a model only within its ceiling.
        self.read: Provenance | None = None


def _unreachable() -> ProposalRefused:
    return ProposalRefused(
        "ask.target_refused",
        "The target does not exist or you cannot edit it.",
        reason="target",
    )


# --- The target -----------------------------------------------------------------------


@dataclass(frozen=True)
class _Sidebar:
    workspace_id: uuid.UUID
    level_rank: int
    # The projects of the pins the change touches: the pins are read by the person's tokens,
    # which may reach no more than these.
    project_ids: frozenset[uuid.UUID | None] = frozenset()


@dataclass
class _Resolved:
    """Where a write goes, as the person can reach it now."""

    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    target: Target | _Sidebar
    # The level of the existing target, or the default level of new content.
    level_rank: int | None
    # New content: the lowest level it may take (its parent's, its evidence's).
    minimum: int = 0
    parent: Page | None = None
    # The existing target: kind, id and title.
    subject: tuple[str, uuid.UUID, str | None] | None = None
    rows: list[Page] = field(default_factory=list)
    # The content rows it was resolved to (target, parent, rows, evidence): what a reply
    # about the proposal tells.
    read: list[ContentRow] = field(default_factory=list)
    # A fact: the memory items it rests on. A reply: the first message of its thread.
    evidence: list[MemoryItem] = field(default_factory=list)
    thread: AskProposalThread | None = None
    # A row: its version, read with its title, level and role in one statement.
    row_version: int | None = None
    # Several rows: the version of each.
    row_versions: dict[uuid.UUID, int] = field(default_factory=dict)
    # Something kept for the person alone: its one reader, whoever reads its project.
    only_reader: uuid.UUID | None = None
    pins: list[favourites.FavouriteOut] = field(default_factory=list)


async def _editable_page(
    session: AsyncSession,
    principal: Principal,
    page_id: uuid.UUID,
    kinds: frozenset[PageKind] | set[PageKind] | None = None,
) -> Page:
    found = await pages.find_page(session, principal, page_id)
    if (
        found is None
        or found.page.trashed_at is not None
        or not found.access.role.at_least(Role.EDITOR)
        or (kinds is not None and found.page.kind not in kinds)
    ):
        raise _unreachable()
    return found.page


async def _editable_row(
    session: AsyncSession, principal: Principal, row_id: uuid.UUID
) -> tuple[Page, int]:
    """The row and its version, read in one permission filtered statement: its title, level
    and version are those of one moment, whatever is renamed or raised after."""
    version = (
        select(func.coalesce(DatabaseRow.version, 0))
        .where(DatabaseRow.id == Page.id)
        .scalar_subquery()
    )
    found = (
        await session.execute(
            pages.visible_pages(principal)
            .add_columns(version.label("row_version"))
            .where(Page.id == row_id)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if (
        found is None
        or found.Page.trashed_at is not None
        or found.Page.kind is not PageKind.ROW
        or not found.role.at_least(Role.EDITOR)
    ):
        raise _unreachable()
    return found.Page, found.row_version


async def _editable_project(
    session: AsyncSession, principal: Principal, project_id: uuid.UUID
) -> Project:
    access = await permissions.get_project_access(session, principal, project_id)
    if access is None or not access.role.at_least(Role.EDITOR):
        raise _unreachable()
    return await session.get_one(Project, project_id, populate_existing=True)


async def _editable_board(
    session: AsyncSession, principal: Principal, whiteboard_id: uuid.UUID
) -> Whiteboard:
    found = await whiteboards.find_whiteboard(session, principal, whiteboard_id)
    if (
        found is None
        or found.whiteboard.trashed_at is not None
        or not found.access.role.at_least(Role.EDITOR)
    ):
        raise _unreachable()
    return found.whiteboard


def _in_place(content: Page | Whiteboard, kind: str) -> _Resolved:
    return _Resolved(
        content.workspace_id,
        content.project_id,
        Place(content.workspace_id, content.project_id, content.level_rank),
        content.level_rank,
        subject=(kind, content.id, content.title),
        read=[content],
    )


async def _new_in_project(
    session: AsyncSession,
    principal: Principal,
    project_id: uuid.UUID,
    parent_id: uuid.UUID | None = None,
) -> _Resolved:
    project = await _editable_project(session, principal, project_id)
    resolved = _Resolved(
        project.workspace_id,
        project.id,
        Place(project.workspace_id, project.id, project.default_level_rank),
        project.default_level_rank,
    )
    if parent_id is not None:
        parent = await _editable_page(session, principal, parent_id)
        if parent.project_id != project.id:
            raise _unreachable()
        resolved.parent = parent
        resolved.read.append(parent)
        resolved.level_rank = resolved.minimum = parent.level_rank
    return resolved


async def _remembered(session: AsyncSession, principal: Principal) -> _Resolved:
    """Where an entry of the person's memory goes: the default project of the workspace of
    the conversation, at the level ``syna.memory.personal`` gives it, for them alone."""
    if principal.workspace_id is None:
        raise _unreachable()
    try:
        project = await personal.home(session, principal, principal.workspace_id)
    except ApiError:
        raise _unreachable() from None
    level = await personal.level(session, project)
    return _Resolved(
        project.workspace_id,
        project.id,
        Place(project.workspace_id, project.id, level),
        level,
        only_reader=principal.user_id,
    )


async def _new_fact(session: AsyncSession, principal: Principal, args: Any) -> _Resolved:
    evidence_ids = set(args.evidence_ids)
    if not evidence_ids:
        if args.project_id is None:
            raise ProposalRefused(
                "request.invalid", "A fact without evidence needs a project_id.", reason="target"
            )
        return await _new_in_project(session, principal, args.project_id)
    items = list(
        await session.scalars(readable_items(principal).where(MemoryItem.id.in_(evidence_ids)))
    )
    projects = {item.project_id for item in items}
    if len(items) != len(evidence_ids) or len(projects) != 1:
        raise _unreachable()
    [project_id] = projects
    if args.project_id is not None and args.project_id != project_id:
        raise _unreachable()
    resolved = await _new_in_project(session, principal, project_id)
    resolved.read += items
    resolved.evidence = items
    resolved.level_rank = resolved.minimum = max(item.level_rank for item in items)
    return resolved


async def _resolve(session: AsyncSession, principal: Principal, tool: str, args: Any) -> _Resolved:
    """Where the write of ``tool`` with ``args`` goes; refused unless the person can edit it."""
    if tool in FAVOURITE_TOOLS:
        if (
            args.workspace_id != principal.workspace_id
            or not await permissions.get_workspace_access(session, principal, args.workspace_id)
        ):
            raise _unreachable()
        entries = args.items if tool == "reorder_favourites" else [args]
        expected = (args.expected_items or []) if tool == "reorder_favourites" else []
        wanted = [(entry.kind, entry.target_id) for entry in [*entries, *expected]]
        pins = await favourites.resolve_targets(session, principal, args.workspace_id, wanted)
        if len(pins) != len(wanted):
            raise _unreachable()
        # Each pin is visible at its target's level, including in token-scoped lists.
        changed = pins[: len(entries)]
        floor = min((pin.level_rank or 0 for pin in changed), default=0)
        return _Resolved(
            args.workspace_id,
            None,
            _Sidebar(
                args.workspace_id,
                floor,
                frozenset(pin.project.id if pin.project else None for pin in changed),
            ),
            None,
            only_reader=principal.user_id,
            pins=changed,
        )
    match tool:
        case "create_page" | "create_whiteboard":
            return await _new_in_project(session, principal, args.project_id, args.parent_id)
        case "create_note":
            return await _new_in_project(session, principal, args.project_id)
        case "add_fact":
            return await _new_fact(session, principal, args)
        case "remember_about_me":
            return await _remembered(session, principal)
        case "update_page":
            page = await _editable_page(session, principal, args.id, DOCUMENT_KINDS)
            return _in_place(page, "database_row" if page.kind is PageKind.ROW else "page")
        case "trash_page":
            page = await _editable_page(session, principal, args.id)
            try:
                found = await pages.get_page(session, principal, page.id, Role.EDITOR)
                await pages._editable_branch(session, found, whole_databases=True)
            except HTTPException:
                raise _unreachable() from None
            return _in_place(page, "database" if page.kind is PageKind.DATABASE else "page")
        case "create_rows":
            database = await _editable_page(
                session, principal, args.database_id, {PageKind.DATABASE}
            )
            return _in_place(database, "database")
        case "update_row":
            row, version = await _editable_row(session, principal, args.row_id)
            resolved = _in_place(row, "database_row")
            resolved.row_version = version
            return resolved
        case "update_rows":
            return await _rows_to_change(session, principal, args)
        case "create_view":
            if args.page_id is not None:
                raise ProposalRefused(
                    "request.invalid", "Propose a view of the database, not of a page."
                )
            database = await _editable_page(
                session, principal, args.database_id, {PageKind.DATABASE}
            )
            return _in_place(database, "database")
        case "trash_rows":
            database = await _editable_page(
                session, principal, args.database_id, {PageKind.DATABASE}
            )
            resolved = _in_place(database, "database")
            for row_id in dict.fromkeys(args.row_ids):
                row = await _editable_page(session, principal, row_id, {PageKind.ROW})
                if row.parent_id != database.id:
                    raise _unreachable()
                resolved.rows.append(row)
                resolved.read.append(row)
            return resolved
        case "add_whiteboard_elements" | "add_whiteboard_diagram" | "trash_whiteboard":
            board = await _editable_board(session, principal, args.whiteboard_id)
            return _in_place(board, "whiteboard")
        case "post_message":
            found = await conversation_access.get_access(session, principal, args.conversation_id)
            if found is None or found.conversation.archived_at is not None:
                raise _unreachable()
            conversation = found.conversation
            return _Resolved(
                conversation.workspace_id,
                conversation.project_id,
                InConversation(conversation.id),
                conversation.level_rank,
                subject=("conversation", conversation.id, conversation.name),
                read=[conversation],
                thread=await _thread(session, conversation, args.thread_root_id),
            )
        case "reply_to_comment_thread":
            # Never proposed: an agent answers where it was mentioned (``syna.agents``).
            return await _commented(session, principal, args.thread_id)
    raise ProposalRefused("tool.not_proposable", f"{tool} cannot be proposed.")


async def _rows_to_change(session: AsyncSession, principal: Principal, args: Any) -> _Resolved:
    """Rows of one database, each one the person can edit. The change counts as written at the
    lowest level of the rows: whoever reads that one reads what it says."""
    changed = [
        await _editable_row(session, principal, row_id)
        for row_id in dict.fromkeys(entry.row_id for entry in args.rows)
    ]
    databases = {row.parent_id for row, _ in changed}
    if len(databases) != 1 or args.database_id not in (None, *databases):
        raise ProposalRefused(
            "request.invalid", "Propose a change to rows of one database at a time."
        )
    [database_id] = databases
    database = await pages.find_page(session, principal, database_id)
    if database is None:
        raise _unreachable()
    level = min(row.level_rank for row, _ in changed)
    resolved = _in_place(database.page, "database")
    resolved.target = Place(database.page.workspace_id, database.page.project_id, level)
    resolved.level_rank = level
    resolved.rows = [row for row, _ in changed]
    resolved.read += resolved.rows
    resolved.row_versions = {row.id: version for row, version in changed}
    return resolved


async def _commented(
    session: AsyncSession, principal: Principal, thread_id: uuid.UUID
) -> _Resolved:
    """What a comment thread is on: a reply is read by whoever reads it."""
    from syna.comments import service as comments
    from syna.grants import service as grants

    try:
        thread, _ = await comments.get_thread(session, principal, thread_id)
    except ApiError:
        raise _unreachable() from None
    model = Page if thread.target_type == "page" else MemoryItem
    row = await session.get(model, thread.target_id, populate_existing=True)
    if row is None or row.audience_id is not None:
        raise _unreachable()
    given = None
    if isinstance(row, Page) and any(
        one.user_id == thread.created_by_id for one in await grants.given_to(session, row.id)
    ):
        # They read the discussions they opened on a page given to them.
        given = (row.id, frozenset({thread.created_by_id}))
    return _Resolved(
        row.workspace_id,
        row.project_id,
        Place(row.workspace_id, row.project_id, row.level_rank, given),
        row.level_rank,
        subject=(thread.target_type, row.id, row.title),
        read=[row],
    )


async def _thread(
    session: AsyncSession, conversation: Conversation, root_id: uuid.UUID | None
) -> AskProposalThread | None:
    """The thread a reply goes in, as posting it finds it (``messages.find_thread_root``):
    the thread of its first message, deleted or not while it has replies. A deleted first
    message names no author."""
    if root_id is None:
        return None
    message = await messages.find_thread_root(session, conversation, root_id)
    if message is None:
        raise _unreachable()
    author = None
    if message.author_id is not None and message.deleted_at is None:
        author = await session.get(User, message.author_id)
    return AskProposalThread(
        id=message.id, author=author.name if author else None, created_at=message.created_at
    )


def _placed(resolved: _Resolved, level_rank: int | None) -> Target | _Sidebar:
    if isinstance(resolved.target, Place) and level_rank is not None:
        return dataclasses.replace(resolved.target, level_rank=level_rank)
    return resolved.target


async def _target(
    session: AsyncSession, principal: Principal, tool: str, model: Any
) -> tuple[_Resolved, int | None, Target | _Sidebar]:
    """Where a confirmed write goes, as the person reaches it now, and at which level."""
    resolved = await _resolve(session, principal, tool, model)
    level = resolved.level_rank
    if tool in _LEVEL_TOOLS:
        level = model.level_rank
        if level < resolved.minimum:
            raise ProposalRefused(
                "ask.target_refused",
                "The level cannot be lower than the level of the page it goes under.",
                reason="level",
                level_floor=resolved.minimum,
            )
    return resolved, level, _placed(resolved, level)


async def _for_the_person(
    session: AsyncSession, provenance: Provenance, target: Target | _Sidebar
) -> Refusal | None:
    """Check the workspace and level, and the scopes of credentials that can read a pin."""
    assert isinstance(target, (Place, _Sidebar))
    for source in provenance.sources.values():
        if source.workspace_id != target.workspace_id:
            return Refusal("workspace", frozenset({source.key}))
        if source.level_rank is None:
            return Refusal("private_audience", frozenset({source.key}))
        if source.level_rank > target.level_rank:
            return Refusal("level", frozenset({source.key}))
        if isinstance(target, _Sidebar):
            # A token of the person that reads the pin need not read what the pin was derived
            # from: only an input of the pin's own project, open to all, can be relied on.
            if source.audience_id is not None:
                return Refusal("private_audience", frozenset({source.key}))
            if source.kind in (SourceKind.CONVERSATION, SourceKind.MESSAGE):
                return Refusal("readers", frozenset({source.key}))
            if target.project_ids != {source.project_id}:
                return Refusal("project", frozenset({source.key}))
    if isinstance(target, _Sidebar):
        item_ids = [row_id for kind, row_id in provenance.sources if kind is SourceKind.ITEM]
        if item_ids:
            readable = await session.scalars(
                select(MemoryItem.id).where(
                    matches_ids(MemoryItem.id, item_ids), without_conversations()
                )
            )
            denied = set(item_ids).difference(readable)
            if denied:
                return Refusal("readers", frozenset((SourceKind.ITEM, row_id) for row_id in denied))
    return None


async def _check(
    session: AsyncSession,
    principal: Principal,
    provenance: Provenance,
    target: Target | _Sidebar,
    *,
    personal: bool = False,
) -> None:
    """Refused when the write would let more people read what it was derived from; with
    ``personal``, the target is read by the person alone (:func:`_for_the_person`)."""
    refusal = (
        await _for_the_person(session, provenance, target)
        if personal
        else await check_target(session, principal, provenance, target)
    )
    if refusal is None:
        return
    messages = {
        "target": "You cannot write there at that level.",
        "workspace": "What this was derived from belongs to another workspace.",
        "private_audience": "What this was derived from is restricted to a private audience.",
        "level": "What this was derived from is above the level of the target.",
        "project": "What this was derived from is in a project that not every reader of the "
        "target reaches.",
        "readers": "Someone who reads the target does not read what this was derived from.",
        "changed": "What this was derived from changed: read it again.",
    }
    raise ProposalRefused(
        "ask.target_refused",
        f"This would let more people read what it was derived from: {messages[refusal.reason]}",
        reason=refusal.reason,
        level_floor=refusal.level_floor,
    )


# --- What the turn read -------------------------------------------------------------------


def _sources_changed(stored: Provenance, rechecked: Rechecked) -> bool:
    """Whether an input is out of reach now, or moved: another place or audience, or a
    higher level than the proposal was made with."""
    if rechecked.unreadable:
        return True
    for key, now in rechecked.current.sources.items():
        before = stored.sources[key]
        if (now.workspace_id, now.project_id, now.audience_id) != (
            before.workspace_id,
            before.project_id,
            before.audience_id,
        ):
            return True
        if now.level_rank is not None and (before.level_rank or 0) < now.level_rank:
            return True
    return False


# --- The preview ---------------------------------------------------------------------------


async def _reader_ids(session: AsyncSession, target: Target, level_rank: int | None) -> list[str]:
    """Who will read the target: kept with the preview, never shown, to tell whether the
    audience grew before the write."""
    if isinstance(target, Place):
        overview = permissions.workspace_access_overview(target.workspace_id).subquery()
        level = target.level_rank if level_rank is None else level_rank
        ids = set(
            await session.scalars(
                select(overview.c.user_id).where(
                    overview.c.project_id == target.project_id,
                    overview.c.clearance_rank >= level,
                )
            )
        )
    else:
        conversation = await session.get_one(Conversation, target.conversation_id)
        ids = await conversation_access.readers_now(session, conversation)
    return sorted(str(user_id) for user_id in ids)


async def _named(session: AsyncSession, resolved: _Resolved, level_rank: int | None) -> Json:
    workspace = await session.get_one(Workspace, resolved.workspace_id)
    project_name = None
    if resolved.project_id is not None:
        project_name = await session.scalar(
            select(Project.name).where(Project.id == resolved.project_id)
        )
    level = None
    if level_rank is not None:
        name = await session.scalar(
            select(ConfidentialityLevel.name).where(
                ConfidentialityLevel.workspace_id == resolved.workspace_id,
                ConfidentialityLevel.rank == level_rank,
            )
        )
        level = AskProposalLevel(rank=level_rank, name=name or f"level {level_rank}")
    return {
        "workspace": AskProposalNamed(id=workspace.id, name=workspace.name),
        "project": None
        if resolved.project_id is None
        else AskProposalNamed(id=resolved.project_id, name=project_name),
        "parent": None
        if resolved.parent is None
        else AskProposalNamed(id=resolved.parent.id, name=resolved.parent.title),
        "level": level,
    }


def _trashed(resolved: _Resolved) -> AskProposalTrashed:
    """What goes to the trash with the target that the preview names: the rows of a
    database. What is under a page goes with it, and is not counted: a count kept with the
    proposal would still tell of it once the person no longer reads some of it."""
    return AskProposalTrashed(
        rows=[AskProposalNamed(id=row.id, name=row.title) for row in resolved.rows]
    )


_ACTIONS: dict[str, Literal["create", "update", "trash", "post"]] = {
    "create_page": "create",
    "create_note": "create",
    "add_fact": "create",
    "create_rows": "create",
    "create_whiteboard": "create",
    "update_page": "update",
    "update_row": "update",
    "update_rows": "update",
    "create_view": "create",
    "add_whiteboard_elements": "update",
    "add_whiteboard_diagram": "update",
    "post_message": "post",
    "remember_about_me": "create",
    **dict.fromkeys(FAVOURITE_TOOLS, "update"),
    "trash_page": "trash",
    "trash_rows": "trash",
    "trash_whiteboard": "trash",
}


async def _stops_sharing(
    session: AsyncSession,
    tool: str,
    args: Mapping[str, Any],
    resolved: _Resolved,
    stored: Provenance,
) -> bool:
    """Whether a change of content read outside its project ends that: what holds text from
    other content is served by no link or site, nor to those it was given to."""
    from syna.databases.access import load_database
    from syna.grants.service import given_to
    from syna.sharing.service import share_state
    from syna.synced_blocks.service import on_site

    if tool not in _CHANGES or resolved.subject is None:
        return False
    entries = {resolved.subject[1]: args}
    if tool == "update_rows":
        entries = {uuid.UUID(str(entry["row_id"])): entry for entry in args["rows"]}
    kind = Whiteboard if resolved.subject[0] == "whiteboard" else Page
    for content_id, entry in entries.items():
        content = await session.get_one(kind, content_id)
        own = {content.id}
        if tool in ("update_row", "update_rows"):
            own.add(content.parent_id)
            schema = Schema((await load_database(session, content.parent_id)).properties)
            given = [
                schema.get(key) or schema.by_name_folded(key) for key in entry.get("values") or ()
            ]
            if entry.get("title") is None and all(
                prop is not None and prop.type in REFERENCE_TYPES for prop in given
            ):
                continue
        if {source.id for source in stored.sources.values()} <= own or await session.scalar(
            select(dependencies.has_inputs(content.id))
        ):
            continue
        if (
            await on_site(session, content)
            or (await share_state(session, content.id)).published
            or any(one.ceiling >= content.level_rank for one in await given_to(session, content.id))
        ):
            return True
    return False


async def _preview(
    session: AsyncSession,
    tool: str,
    args: Mapping[str, Any],
    resolved: _Resolved,
    level_rank: int | None,
    stored: Provenance,
    *,
    current_markdown: str | None = None,
    base_version: int | None = None,
) -> Json:
    """What the person is shown before confirming, and who reads the target (kept apart)."""
    target = _placed(resolved, level_rank)
    if resolved.only_reader is not None:
        readers = await people_readers(
            session, resolved.workspace_id, {resolved.only_reader}, project_id=resolved.project_id
        )
        reader_ids = [str(resolved.only_reader)]
    else:
        readers = await audience_preview(session, target, level_rank)
        reader_ids = await _reader_ids(session, target, level_rank)
    subject = resolved.subject
    title = args.get("title")
    if tool in FAVOURITE_TOOLS:
        title = ", ".join(pin.title or str(pin.target_id) for pin in resolved.pins)
    if title is None and subject is not None:
        title = subject[2]
    preview = AskProposalPreview(
        action=_ACTIONS[tool],
        title=title,
        **await _named(session, resolved, level_rank),
        target=None
        if subject is None
        else AskProposalTarget(kind=subject[0], id=subject[1], title=subject[2]),
        readers=AskProposalReaders(
            total=readers.total,
            by_role=[
                AskProposalRoleCount(role=role, count=count)
                for role, count in readers.by_role.items()
            ],
            by_clearance=[
                AskProposalClearanceCount(level_rank=rank, level_name=name, count=count)
                for rank, name, count in readers.by_clearance
            ],
        ),
        current_markdown=current_markdown,
        base_version=base_version,
        trashed=_trashed(resolved) if tool in TRASH_TOOLS else None,
        evidence=[AskProposalNamed(id=item.id, name=item.title) for item in resolved.evidence],
        thread=resolved.thread,
        rows=[AskProposalNamed(id=row.id, name=row.title) for row in resolved.rows]
        if tool == "update_rows"
        else [],
        stops_sharing=await _stops_sharing(session, tool, args, resolved, stored),
    )
    return {**preview.model_dump(mode="json"), "reader_ids": reader_ids}


# With mentions, the properties whose values are ids of people, rows or pages.
_NAMED_TYPES = frozenset({PropertyType.PERSON, PropertyType.RELATION, PropertyType.PAGE})


async def _named_values(
    session: AsyncSession, principal: Principal, tool: str, args: Mapping[str, Any], database: Page
) -> Json:
    """The names of what a change of rows gives by id, so that the person confirms words: the
    properties, options and people, and the rows and pages linked that they read. A value is
    named where it is given (``<property>:<value>``), and only where its property refers to
    something: the same characters in a text are just that text."""
    from syna.databases.access import load_database

    schema = Schema((await load_database(session, database.id)).properties)
    entries = [args] if tool == "update_row" else args.get("rows") or []
    names: dict[str, str] = {}
    people: dict[str, uuid.UUID] = {}
    linked: dict[str, uuid.UUID] = {}
    for entry in entries:
        for key, value in (entry.get("values") or {}).items():
            prop = schema.get(key)
            if prop is not None:
                names[key] = prop.name
            prop = prop or schema.by_name_folded(key)
            for item in value if isinstance(value, list) else [value]:
                if not isinstance(item, str) or prop is None:
                    continue
                given = f"{key}:{item}"
                if prop.type in OPTION_TYPES:
                    if (option := prop.option(item)) is not None:
                        names[given] = option["name"]
                elif prop.type is PropertyType.MENTION:
                    found = mention_key(item)
                    if users := mentioned_users([found]):
                        people[given] = users[0]
                    elif found is not None:
                        with contextlib.suppress(ValueError):
                            linked[given] = uuid.UUID(found)
                elif prop.type in _NAMED_TYPES:
                    with contextlib.suppress(ValueError):
                        where = people if prop.type is PropertyType.PERSON else linked
                        where[given] = uuid.UUID(item)
    if not (people or linked):
        return {"names": names}
    members = await session.execute(
        select(User.id, User.name).where(
            User.id.in_(people.values()),
            User.id.in_(
                select(WorkspaceMember.user_id).where(
                    WorkspaceMember.workspace_id == database.workspace_id
                )
            ),
        )
    )
    by_id = dict(members.tuples().all())
    waiting = await invited_among(session, set(people.values()) - by_id.keys())
    by_id |= dict.fromkeys(waiting, INVITED)
    names.update((given, by_id[id_]) for given, id_ in people.items() if id_ in by_id)
    read = await session.execute(
        pages.visible_pages(principal)
        .with_only_columns(Page.id, Page.title)
        .where(Page.id.in_(linked.values()))
    )
    titles = dict(read.tuples().all())
    return {
        "names": names,
        "linked": [
            {"id": str(id_), "name": titles[id_], "value": given}
            for given, id_ in linked.items()
            if id_ in titles
        ],
    }


def _public(preview: Mapping[str, Any]) -> Json:
    return AskProposalPreview.model_validate(preview).model_dump(mode="json")


# --- Proposing --------------------------------------------------------------------------


def editable(proposal: AskProposal) -> list[ProposalField]:
    """What the person may change in this proposal before confirming it."""
    fields = list(_EDITABLE.get(proposal.tool, ()))
    if proposal.tool == "add_fact" and proposal.arguments.get("evidence_ids"):
        # A fact lives in the project of its evidence.
        fields.remove("project")
    return fields


def _validated(tool: str, arguments: Mapping[str, Any]) -> Any:
    _, tools = _mcp()
    spec = tools.TOOLS.get(tool)
    if tool not in WRITE_TOOLS or spec is None:
        raise ProposalRefused(
            "tool.not_proposable",
            f"{tool} is not a write the assistant can propose: only a person can do it, in Syna.",
        )
    try:
        return spec.arguments.model_validate(dict(arguments))
    except ValidationError as exc:
        errors = [
            {"loc": ".".join(str(part) for part in error["loc"]), "message": error["msg"]}
            for error in exc.errors()
        ]
        summary = "; ".join(
            f"{error['loc'] or 'arguments'}: {error['message']}" for error in errors
        )
        raise ProposalRefused(
            "request.invalid", f"The arguments are not valid ({summary})", errors=errors
        ) from None


def _require_session(principal: Principal) -> None:
    if principal.token_id is not None or principal.session_id is None:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.session_required",
            "This endpoint requires a browser session",
        )


@dataclass(frozen=True, slots=True)
class Proposed:
    proposal: AskProposal
    # What the model is told: what, where and at which level.
    text: str
    # The content rows ``text`` tells about (target, parent, rows, evidence).
    read: Provenance
    # What the model is told when ``read`` may not be given to it: nothing but the id.
    bare: str


def _summary(tool: str, preview: Mapping[str, Any], args: Mapping[str, Any]) -> str:
    title = preview.get("title") or "(untitled)"
    count = len(args.get("rows") or args.get("row_ids") or [])
    what = {
        "add_favourite": "add a sidebar favourite",
        "remove_favourite": "remove a sidebar favourite",
        "reorder_favourites": "reorder sidebar favourites",
        "create_page": f"create the page “{title}”",
        "create_note": "save a note",
        "add_fact": "record a fact",
        "create_rows": f"add {count} rows to the database “{title}”",
        "create_whiteboard": f"create the whiteboard “{title}”",
        "update_page": f"change the page “{title}”",
        "update_row": f"change the row “{title}”",
        "update_rows": f"change {count} rows of the database “{title}”",
        "create_view": f"save the view “{args.get('name', '')}” of the database “{title}”",
        "add_whiteboard_elements": f"draw on the whiteboard “{title}”",
        "add_whiteboard_diagram": f"draw a diagram on the whiteboard “{title}”",
        "post_message": f"post a message in “{title}”",
        "remember_about_me": f"remember about the person: “{args.get('text', '')}”",
        "trash_page": f"move the page “{title}” and what is under it to the trash",
        "trash_rows": f"move {count} rows of the database “{title}” to the trash",
        "trash_whiteboard": f"move the whiteboard “{title}” to the trash",
    }[tool]
    place = preview["workspace"]["name"]
    if preview.get("project"):
        place += f" / {preview['project']['name']}"
    level = f", {preview['level']['name']}" if preview.get("level") else ""
    return f"{what} ({place}{level})"


async def propose(
    session: AsyncSession,
    principal: Principal,
    conversation: AskConversation,
    turn_id: uuid.UUID,
    tool: str,
    arguments: Mapping[str, Any],
    provenance: Provenance,
    *,
    by_agent: bool = False,
) -> Proposed:
    """Store a proposal of the write ``tool`` with ``arguments``, derived from
    ``provenance``, for the person to confirm; the caller commits.

    ``principal`` is the person's browser session, narrowed to the conversation's
    workspace; with ``by_agent``, the credential of a run of an agent the person is behind
    (``syna.agents``), who confirms it like any other. Raises :class:`ProposalRefused` when
    it cannot be proposed: a tool that is not a proposable write, invalid arguments, a
    target out of reach, an input no longer readable, or a target that would widen who reads
    an input."""
    if not by_agent:
        _require_session(principal)
    if conversation.user_id != principal.user_id:
        raise conversations.conversation_not_found()
    model = _validated(tool, arguments)
    args = to_jsonable_python(dict(arguments))
    rechecked = await recheck(session, principal, provenance)
    if rechecked.unreadable:
        raise ProposalRefused(
            "ask.sources_changed",
            "Some of what this was derived from can no longer be read: nothing was proposed.",
        )
    # What was read keeps the highest level it was read at, where it is now.
    stored = Provenance.load(provenance.dump())
    for source in rechecked.current.sources.values():
        stored.note(source)
    private = await private_projects(session, principal.user_id)
    resolved = await _resolve(session, principal, tool, model)
    read = Provenance()
    read.add(*resolved.read)
    read = marked(read, private)
    if tool == "add_fact" and model.evidence_ids:
        # A fact is derived from its evidence too, whether the turn read it or not.
        stored.add(
            *await session.scalars(
                readable_items(principal).where(MemoryItem.id.in_(set(model.evidence_ids)))
            )
        )
    floor = level_floor(stored).get(resolved.workspace_id)
    level = resolved.level_rank
    if tool in _LEVEL_TOOLS:
        given = model.level_rank if model.level_rank is not None else resolved.level_rank
        level = max(given or 0, resolved.minimum, floor or 0)
        args["level_rank"] = level
    current_markdown, base_version = None, None
    try:
        await _check(
            session,
            principal,
            stored,
            _placed(resolved, level),
            personal=resolved.only_reader is not None,
        )
        if tool == "update_page":
            current_markdown, base_version = await _current_page(
                principal, conversation.id, model.id, model
            )
            args["base_version"] = base_version
        elif tool == "update_row" and model.base_version is None:
            # A version the caller read is kept: it is what they saw. Without one, the person
            # is shown the row as it is now, so an edit made before they confirm makes the
            # proposal stale instead of being overwritten. The title shown, the level read
            # and the version come from one statement (:func:`_editable_row`).
            args["base_version"] = resolved.row_version or 0
        elif tool == "update_rows":
            for entry, checked in zip(args["rows"], model.rows, strict=True):
                if checked.base_version is None:
                    entry["base_version"] = resolved.row_versions[checked.row_id]
    except ProposalRefused as refused:
        # It tells about the target, as a reply about the proposal would.
        refused.read = read
        raise
    preview = await _preview(
        session,
        tool,
        args,
        resolved,
        level,
        stored,
        current_markdown=current_markdown,
        base_version=base_version,
    )
    if tool in _ROW_TOOLS:
        [database] = [page for page in resolved.read if page.kind is PageKind.DATABASE] or [
            await session.get_one(Page, resolved.read[0].parent_id)
        ]
        preview |= await _named_values(session, principal, tool, args, database)
    proposal = AskProposal(
        conversation_id=conversation.id,
        turn_id=turn_id,
        user_id=principal.user_id,
        workspace_id=resolved.workspace_id,
        tool=tool,
        arguments=args,
        preview=preview,
        provenance=stored.dump(),
        level_floor=floor,
        status="pending",
        expires_at=datetime.now(UTC) + (AGENT_EXPIRY if by_agent else EXPIRY),
    )
    session.add(proposal)
    await session.flush()
    told = (
        f"Proposal id {proposal.id}. The person sees a preview and decides; nothing is written "
        "unless they confirm it. Do not say that it was done."
    )
    return Proposed(
        proposal,
        f"Proposed, NOT applied: {_summary(tool, preview, args)}. {told}",
        read,
        f"Proposed, NOT applied. {told}",
    )


async def _current_page(
    principal: Principal, conversation_id: uuid.UUID, page_id: uuid.UUID, args: Any
) -> tuple[str, int]:
    """The page as Markdown and its version, read as the assistant reads it."""
    if args.mode not in ("replace", "append"):
        # The person confirms a change of a page on a preview of the whole page.
        raise ProposalRefused(
            "request.invalid", "Propose a change of a page with the replace or append mode."
        )
    invoke, tools = _mcp()
    read = await invoke.invoke(
        principal, tools.AssistantActor(conversation_id), "get_page", {"id": str(page_id)}
    )
    if read.error is not None or read.outcome is None:
        raise _unreachable()
    data = read.outcome.data
    version = data["page"]["version"]
    if args.mode == "replace" and args.base_version is not None and args.base_version != version:
        raise ProposalRefused(
            "page.version_conflict",
            f"The page changed since version {args.base_version}: it is now at version "
            f"{version}. Read it again with get_page before proposing a change.",
            current_version=version,
        )
    return data.get("body", data["markdown"]), version


# --- Confirming -----------------------------------------------------------------------------


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "ask.proposal_not_found", "Proposal not found")


async def _locked(
    session: AsyncSession, principal: Principal, conversation_id: uuid.UUID, proposal_id: uuid.UUID
) -> AskProposal:
    await conversations.get_conversation(session, principal, conversation_id)
    proposal = await session.scalar(
        select(AskProposal)
        .where(
            AskProposal.id == proposal_id,
            AskProposal.conversation_id == conversation_id,
            AskProposal.user_id == principal.user_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if proposal is None:
        raise _not_found()
    return proposal


def _expired(proposal: AskProposal) -> bool:
    return proposal.expires_at <= datetime.now(UTC)


def _not_pending(proposal: AskProposal) -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "ask.proposal_not_pending",
        "This proposal was already decided",
        params={"status": proposal.status},
    )


async def _settle(
    session: AsyncSession, proposal: AskProposal, state: ProposalStatus, result: Json | None
) -> None:
    proposal.status = state
    proposal.result = result
    proposal.decided_at = datetime.now(UTC)
    await session.commit()


def _outdated(reason: str, **params: Any) -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "ask.proposal_outdated",
        "What this proposal was made from changed since: it can no longer be applied",
        params={"reason": reason, **params},
    )


def _edit_refused(refused: ProposalRefused) -> ApiError:
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "ask.proposal_edit_refused",
        refused.message,
        params={"code": refused.code, **refused.params},
    )


def _edited(proposal: AskProposal, edits: AskProposalEdits) -> Json:
    """The arguments with the person's changes; refused when one is not allowed."""
    args = dict(proposal.arguments)
    allowed = editable(proposal)
    given = edits.model_dump(exclude_none=True)
    names: dict[str, ProposalField] = {
        "project_id": "project",
        "level_rank": "level",
        "title": "title",
    }
    for key in given:
        if names[key] not in allowed:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "ask.proposal_edit_invalid",
                f"The {names[key]} of this proposal cannot be changed",
                params={"field": names[key]},
            )
    if edits.project_id is not None and str(edits.project_id) != args.get("project_id"):
        args["project_id"] = str(edits.project_id)
        # In another project, it goes to its top level.
        if "parent_id" in args:
            args["parent_id"] = None
    if edits.level_rank is not None:
        if proposal.level_floor is not None and edits.level_rank < proposal.level_floor:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "ask.proposal_level_below_floor",
                "The level cannot be lower than the level of what this was derived from",
                params={"level_floor": proposal.level_floor},
            )
        args["level_rank"] = edits.level_rank
    if edits.title is not None:
        args["title"] = edits.title
    return args


async def _lock_grants(
    session: AsyncSession,
    stored: Provenance,
    target: Target | _Sidebar,
    *,
    save_artifact: bool,
    room_write: bool,
    caller_id: uuid.UUID,
) -> None:
    """Until the write's call ends, what deciding where it may go and who reads it rests on,
    in the order changes of access take it, so that one waits for the other and none crosses:

    * the target's workspace, against someone joining it (accepting an invitation locks it
      first, ``syna.workspaces.invites.accept_invite``);
    * the projects of the inputs and of the target, against a change of their visibility;
    * (not for the sidebar, read by the caller alone: only the caller's membership is taken,
      for writing)
      the accounts that are off, then the memberships, of the workspace's people, against an
      account reactivated, a clearance or a role raised, a membership resumed, a guest made
      a member or a project membership added (the others lock the membership they change
      first, ``syna.workspaces.service``; a reactivation locks the account, which only the
      accounts that are off can be: the accounts that are on are left alone, so that signing
      in, or any change of one, does not wait for the write): who reads the target,
      compared with the confirmed preview inside the call (:func:`_hold`), stays so until
      it commits;
    * for a conversation, the conversation, as posting locks it, against a change of its
      people.
    """
    project_ids = {s.project_id for s in stored.sources.values() if s.project_id is not None}
    if isinstance(target, Place):
        workspace_id: uuid.UUID | None = target.workspace_id
        project_ids.add(target.project_id)
    elif isinstance(target, _Sidebar):
        workspace_id = target.workspace_id
    else:
        found = (
            await session.execute(
                select(Conversation.workspace_id, Conversation.project_id).where(
                    Conversation.id == target.conversation_id
                )
            )
        ).one_or_none()
        workspace_id = None if found is None else found.workspace_id
        if found is not None and found.project_id is not None:
            project_ids.add(found.project_id)
    if workspace_id is not None:
        await session.execute(
            select(Workspace.id).where(Workspace.id == workspace_id).with_for_update(read=True)
        )
    if project_ids:
        await session.execute(
            select(Project.id)
            .where(Project.id.in_(project_ids))
            .order_by(Project.id)
            # The room takes its own share lock in the transaction storing the content.
            .with_for_update(read=room_write or not save_artifact, key_share=not room_write)
        )
    if isinstance(target, _Sidebar):
        # The sidebar is read by the caller alone: only their membership is taken, for
        # writing as the change itself takes it. A share lock on everyone's, held while
        # another caller waits to write theirs, would deadlock the two.
        await session.execute(
            select(WorkspaceMember.id)
            .where(
                WorkspaceMember.workspace_id == target.workspace_id,
                WorkspaceMember.user_id == caller_id,
            )
            .with_for_update(key_share=True)
        )
    elif workspace_id is not None:
        people = select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace_id)
        await session.execute(
            select(User.id)
            .where(User.id.in_(people), User.is_active.is_(False))
            .order_by(User.id)
            .with_for_update(read=True)
        )
        await session.execute(
            select(WorkspaceMember.id)
            .where(WorkspaceMember.workspace_id == workspace_id)
            .order_by(WorkspaceMember.id)
            .with_for_update(read=True)
        )
    if isinstance(target, InConversation):
        await session.execute(
            select(Conversation.id)
            .where(Conversation.id == target.conversation_id)
            .with_for_update(key_share=True)
        )


def _hold(
    stored: Provenance,
    tool: str,
    model: Any,
    confirmed: Target | _Sidebar,
    readers: Collection[str],
) -> Callable[["tools.Call"], Awaitable[None]]:
    """Inside the tool's call, then again with each of its final checks (in the write's
    critical section, right before anything is stored, under its locks): the inputs read
    again, and the target resolved again as it is then, which must be the one confirmed
    (same place and level), still allowed for the inputs (the visibility of their projects
    included) and read by nobody the person did not see in the preview. What this rests
    on is locked first (:func:`_lock_grants`). A trash takes content away from its readers:
    it is checked once, before the call writes, since the write changes its target."""
    _, tools = _mcp()

    async def check(call: "tools.Call") -> None:
        session, principal = call.session, call.principal
        rechecked = await recheck(session, principal, stored)
        if _sources_changed(stored, rechecked):
            raise tools.ToolError(
                "ask.sources_changed", "What this proposal was made from changed since."
            )
        try:
            resolved, level, target = await _target(session, principal, tool, model)
            if target != confirmed:
                raise ProposalRefused(
                    "ask.target_refused", "Where this goes changed since it was confirmed."
                )
            await _check(
                session, principal, stored, target, personal=resolved.only_reader is not None
            )
        except ProposalRefused as refused:
            raise tools.ToolError(refused.code, refused.message) from None
        now = (
            {str(resolved.only_reader)}
            if resolved.only_reader is not None
            else set(await _reader_ids(session, target, level))
        )
        if tool not in TRASH_TOOLS and now - set(readers):
            raise tools.ToolError(
                "ask.target_refused", "More people would read this than the person confirmed."
            )

    async def before(call: "tools.Call") -> None:
        if tool == REMEMBER and call.principal.workspace_id is not None:
            # Before the locks below, as an add from the person's settings takes it.
            await personal.lock(call.session, call.principal, call.principal.workspace_id)
        save_artifact = tool not in TRASH_TOOLS and bool(stored.sources)
        room_target = None
        if tool == "update_page":
            room_target = model.id
        elif tool in {"add_whiteboard_elements", "add_whiteboard_diagram"}:
            room_target = model.whiteboard_id
        await _lock_grants(
            call.session,
            stored,
            confirmed,
            save_artifact=save_artifact,
            room_write=room_target is not None,
            caller_id=call.principal.user_id,
        )
        if save_artifact:
            # The room locks its own target in its content transaction. The project
            # lock above already serializes changes to that target's placement.
            ids = {s.id for s in stored.sources.values()} - {room_target}
            for model_type in (Page, Whiteboard, MemoryItem, Conversation, Message, Attachment):
                await call.session.execute(
                    select(model_type.id)
                    .where(model_type.id.in_(ids))
                    .order_by(model_type.id)
                    .with_for_update(read=True)
                )
        await check(call)
        if tool not in TRASH_TOOLS:
            call.authorization.guard(lambda: check(call))

    return before


_RESULT_KEYS = frozenset(
    {
        "id",
        "uri",
        "link",
        "version",
        "database_id",
        "conversation_id",
        "row_ids",
        "in_trash",
        "review_status",
        "mode",
    }
)
# Left out of what is kept: the other rows a two-way relation changed are none of the
# targets a reopened proposal checks again, so their ids could outlive the person's access.
_RESULT_LEFT_OUT = frozenset({"related_rows"})


def _result(data: Mapping[str, Any]) -> Json:
    """What a write returned, kept with the proposal: ids, links and versions, no content."""

    def kept(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {
                key: kept(inner)
                for key, inner in value.items()
                if key in _RESULT_KEYS or isinstance(inner, Mapping)
            }
        if isinstance(value, list):
            return [kept(inner) for inner in value if isinstance(inner, Mapping)]
        return value

    result: Json = {}
    for key, value in data.items():
        if key in _RESULT_LEFT_OUT:
            continue
        if key in _RESULT_KEYS:
            result[key] = value if not isinstance(value, Mapping) else kept(value)
        elif isinstance(value, Mapping | list):
            result[key] = kept(value)
    return to_jsonable_python(result)


async def apply(
    session: AsyncSession,
    principal: Principal,
    conversation_id: uuid.UUID,
    proposal_id: uuid.UUID,
    edits: AskProposalEdits | None = None,
) -> AskProposal:
    """Write what was proposed, as confirmed by the person with their browser session;
    commits. Every refusal is an :class:`~syna.errors.ApiError`."""
    _require_session(principal)
    proposal = await _locked(session, principal, conversation_id, proposal_id)
    if proposal.status != "pending":
        raise _not_pending(proposal)
    if _expired(proposal):
        await _settle(session, proposal, "expired", None)
        raise ApiError(status.HTTP_409_CONFLICT, "ask.proposal_expired", "This proposal expired")
    principal = dataclasses.replace(principal, workspace_id=proposal.workspace_id)
    edited = edits is not None and bool(edits.model_dump(exclude_none=True))
    args = _edited(proposal, edits) if edits is not None and edited else dict(proposal.arguments)
    try:
        model = _validated(proposal.tool, args)
    except ProposalRefused as refused:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "ask.proposal_edit_invalid",
            refused.message,
            params=refused.params,
        ) from None
    stored = Provenance.load(proposal.provenance)
    if _sources_changed(stored, await recheck(session, principal, stored)):
        await _settle(session, proposal, "stale", {"code": "ask.sources_changed"})
        raise _outdated("sources")
    try:
        resolved, level, target = await _target(session, principal, proposal.tool, model)
        await _check(session, principal, stored, target, personal=resolved.only_reader is not None)
    except ProposalRefused as refused:
        if edited:
            raise _edit_refused(refused) from None
        await _settle(session, proposal, "stale", {"code": refused.code})
        raise _outdated("target") from None
    shown = proposal.preview
    preview = await _preview(
        session,
        proposal.tool,
        args,
        resolved,
        level,
        stored,
        current_markdown=shown.get("current_markdown"),
        base_version=shown.get("base_version"),
    )
    proposal.arguments = args
    preview |= {key: shown[key] for key in ("names", "linked") if key in shown}
    proposal.preview = preview
    if proposal.tool not in TRASH_TOOLS and set(preview["reader_ids"]) - set(
        shown.get("reader_ids", [])
    ):
        # More people would read it than the preview the person confirmed showed.
        await session.commit()
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "ask.proposal_stale",
            "More people would read this than the preview showed: look at it again",
            params={"preview": _public(preview), "reason": "readers"},
        )
    if preview["stops_sharing"] and not shown.get("stops_sharing"):
        await session.commit()
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "ask.proposal_stale",
            "This would stop being shared, which the preview did not say: look at it again",
            params={"preview": _public(preview), "reason": "sharing"},
        )
    proposal.status = "applying"
    proposal.decided_at = datetime.now(UTC)
    await session.commit()

    invoke, tools = _mcp()
    hold = _hold(stored, proposal.tool, model, target, shown.get("reader_ids", []))
    replaced: Json = {}

    async def before(call: "tools.Call") -> None:
        await hold(call)
        if proposal.tool in ("update_row", "update_rows"):
            replaced.update(await _replaced(call, proposal.tool, model))

    inverse: Json = {}
    actor = tools.AssistantActor(
        conversation_id,
        proposal.id,
        tuple(stored.dump()) if proposal.tool not in _NO_CONTENT else (),
    )

    async def after(call: "tools.Call", outcome: "tools.Outcome") -> tuple[()]:
        found = _inverse(proposal.tool, args, outcome.data, replaced)
        if found is not None:
            if proposal.tool in _UNDONE_UNCHANGED:
                await call.session.flush()
                found["left"] = await _left(call.session, found)
            if actor.recorded:
                await call.session.flush()
                found["dependencies"] = [record.id for record in actor.recorded]
            inverse.update(to_jsonable_python(found))
        return ()

    invocation = await invoke.invoke(
        principal,
        actor,
        proposal.tool,
        args,
        before=before,
        after=after,
    )
    if invocation.error is None and invocation.outcome is not None:
        if inverse:
            proposal.preview = {**proposal.preview, "undo": inverse}
        result = {} if proposal.tool in FAVOURITE_TOOLS else _result(invocation.outcome.data)
        await _settle(session, proposal, "applied", result)
        return proposal
    error = invocation.error
    assert error is not None
    if error.code in _CONFLICTS:
        await _settle(session, proposal, "stale", {"code": error.code})
        raise _outdated("version", code=error.code)
    if error.code in {"ask.sources_changed", "ask.target_refused"}:
        await _settle(session, proposal, "stale", {"code": error.code})
        reason = "sources" if error.code == "ask.sources_changed" else "target"
        raise _outdated(reason, code=error.code)
    await _settle(session, proposal, "failed", {"code": error.code, "message": error.message})
    raise ApiError(
        status.HTTP_409_CONFLICT,
        "ask.proposal_failed",
        "The change could not be made: nothing was written",
        params={"code": error.code},
    )


async def _replaced(call: "tools.Call", tool: str, model: Any) -> Json:
    """What a change of rows is about to replace, by row: only the values it gives, as the
    person reads them (what they cannot read in a cell stays there, now and when undone)."""
    from syna.databases import rows
    from syna.databases.access import load_database
    from syna.databases.compute import Reader
    from syna.mcp.databases import _property_id

    found: Json = {}
    for entry in model.rows if tool == "update_rows" else [model]:
        page = await call.session.get_one(Page, entry.row_id, populate_existing=True)
        schema = Schema((await load_database(call.session, page.parent_id)).properties)
        stored = await call.session.get(DatabaseRow, entry.row_id, populate_existing=True)
        visible = await rows.visible_values(
            call.session,
            Reader(call.principal),
            schema,
            stored.values if stored is not None else {},
            project_id=page.project_id,
        )
        keys = {_property_id(schema, key) for key in entry.values}
        titles = {prop.id for prop in schema.active if prop.type is PropertyType.TITLE}
        before: Json = {"values": {key: visible.get(key) for key in keys - titles}}
        if entry.title is not None or keys & titles:
            before["title"] = page.title or ""
        if tool == "update_row" and entry.page_layout is not None:
            before["page_layout"] = page.page_layout or "default"
        found[str(entry.row_id)] = before
    return found


# The changes whose rows or view must be as they left them to be taken back. A change of
# values carries the versions of its rows instead.
_UNDONE_UNCHANGED = frozenset({"create_rows", "trash_rows", "create_view"})


async def _left(session: AsyncSession, inverse: Json) -> str:
    """How the rows (with what is under them) or the view that ``inverse`` acts on are now,
    to tell whether anyone has touched them since; they stay locked with the transaction."""
    given = inverse["arguments"]
    database_id = uuid.UUID(str(given["database_id"]))
    if "view_id" in given:
        view_id = uuid.UUID(str(given["view_id"]))
        await session.execute(
            select(Database.id).where(Database.id == database_id).with_for_update()
        )
        state = await change_history.snapshot(
            session,
            change_history.revisions(DatabaseView, DatabaseView.id == view_id),
            change_history.revisions(DatabaseForm, DatabaseForm.id == view_id),
        )
        return change_history.digest(state.sequences)
    row_ids = sorted(uuid.UUID(str(row_id)) for row_id in given["row_ids"])
    project_id = await session.scalar(select(Page.project_id).where(Page.id == database_id))
    if project_id is not None:
        await pages.lock_tree(session, project_id)
    await branch_history.lock_schemas(session, row_ids, containing=[database_id])
    await branch_history.lock_pages(session, row_ids)
    state = change_history.Snapshot()
    for row_id in row_ids:
        state.include(await change_history.snapshot(session, *branch_history.subtree(row_id)))
    return change_history.digest(state.sequences)


def _inverse(tool: str, args: Json, data: Mapping[str, Any], replaced: Json) -> Json | None:
    """The call that takes a change back, kept with the applied proposal."""
    match tool:
        case "update_row":
            row_id = str(args["row_id"])
            version = data["row"]["version"]
            return {
                "tool": tool,
                "arguments": {"row_id": row_id, "base_version": version, **replaced[row_id]},
            }
        case "update_rows":
            rows = [
                {
                    "row_id": str(row["id"]),
                    "base_version": row["version"],
                    **replaced[str(row["id"])],
                }
                for row in data["rows"]
            ]
            return {"tool": tool, "arguments": {"rows": rows}}
        case "create_rows":
            return {
                "tool": "trash_rows",
                "arguments": {
                    "database_id": data["database_id"],
                    "row_ids": [row["id"] for row in data["rows"]],
                },
            }
        case "trash_rows":
            return {
                "tool": "restore_rows",
                "arguments": {"database_id": data["database_id"], "row_ids": data["row_ids"]},
            }
        case "create_view":
            return {
                "tool": "delete_view",
                "arguments": {"database_id": data["database_id"], "view_id": data["view"]["id"]},
            }
    return None


async def undo(
    session: AsyncSession, principal: Principal, conversation_id: uuid.UUID, proposal_id: uuid.UUID
) -> AskProposal:
    """Take an applied change back, for the person who confirmed it, with what they may write
    now; commits. Rows or a view changed since are left as they are, and so are all the others."""
    _require_session(principal)
    proposal = await _locked(session, principal, conversation_id, proposal_id)
    if not _can_undo(proposal):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "ask.proposal_not_undoable",
            "This change cannot be undone here",
        )
    inverse, result = proposal.preview["undo"], proposal.result or {}
    proposal.status = "applying"
    await session.commit()
    invoke, tools = _mcp()

    async def before(call: "tools.Call") -> None:
        if "left" in inverse and await _left(call.session, inverse) != inverse["left"]:
            raise tools.ToolError("database.conflict", "It changed since.")

    async def after(call: "tools.Call", outcome: "tools.Outcome") -> tuple[()]:
        # What came from the sources is no longer there to be withdrawn with them.
        await dependencies.set_aside(
            call.session, [uuid.UUID(value) for value in inverse.get("dependencies", ())]
        )
        return ()

    try:
        invocation = await invoke.invoke(
            dataclasses.replace(principal, workspace_id=proposal.workspace_id),
            tools.AssistantActor(conversation_id, proposal.id),
            inverse["tool"],
            inverse["arguments"],
            before=before,
            after=after,
        )
        done = invocation.error is None
    except BaseException:
        done = False
        raise
    finally:
        proposal.status = "applied"
        proposal.result = {**result, "undone": True} if done else result
        await session.commit()
    if invocation.error is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "ask.proposal_undo_refused",
            "The change could not be undone: nothing was written",
            params={"code": invocation.error.code},
        )
    return proposal


def _can_undo(proposal: AskProposal) -> bool:
    return (
        proposal.status == "applied"
        and "undo" in proposal.preview
        and not (proposal.result or {}).get("undone")
    )


async def discard(
    session: AsyncSession, principal: Principal, conversation_id: uuid.UUID, proposal_id: uuid.UUID
) -> AskProposal:
    """Drop a pending proposal (one that expired meanwhile is marked expired); commits."""
    _require_session(principal)
    proposal = await _locked(session, principal, conversation_id, proposal_id)
    if proposal.status == "pending":
        await _settle(session, proposal, "expired" if _expired(proposal) else "discarded", None)
    elif proposal.status not in {"discarded", "expired"}:
        raise _not_pending(proposal)
    return proposal


async def discard_pending_of_turn(
    session: AsyncSession, user_id: uuid.UUID, turn_id: uuid.UUID
) -> list[uuid.UUID]:
    """Discard what a stopped turn proposed and the person did not decide yet; the caller
    commits. Returns the ids discarded."""
    return list(
        await session.scalars(
            update(AskProposal)
            .where(
                AskProposal.turn_id == turn_id,
                AskProposal.user_id == user_id,
                AskProposal.status == "pending",
            )
            .values(status="discarded", decided_at=func.now())
            .returning(AskProposal.id)
            .execution_options(synchronize_session=False)
        )
    )


# --- Showing ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Shown:
    proposal: AskProposal
    # The status, expiry read from the clock.
    status: str
    # The person no longer reads what it was derived from or where it goes: nothing of it
    # but its status is shown.
    restricted: bool


async def _targets_readable(
    session: AsyncSession, principal: Principal, proposal: AskProposal
) -> bool:
    """Whether the person still reads every place and target the proposal names (in the
    trash or not)."""
    if proposal.tool in FAVOURITE_TOOLS:
        try:
            await _resolve(
                session, principal, proposal.tool, _validated(proposal.tool, proposal.arguments)
            )
        except ProposalRefused:
            return False
        return True
    preview = proposal.preview
    project = preview.get("project")
    if (
        project is not None
        and await permissions.get_project_access(session, principal, uuid.UUID(project["id"]))
        is None
    ):
        return False
    page_ids = [entry["id"] for entry in (preview.get("trashed") or {}).get("rows", [])]
    page_ids += [entry["id"] for key in ("rows", "linked") for entry in preview.get(key) or []]
    if preview.get("parent"):
        page_ids.append(preview["parent"]["id"])
    target = preview.get("target")
    if target is not None:
        target_id = uuid.UUID(target["id"])
        if target["kind"] == "whiteboard":
            if await whiteboards.find_whiteboard(session, principal, target_id) is None:
                return False
        elif target["kind"] == "conversation":
            if await conversation_access.get_access(session, principal, target_id) is None:
                return False
        else:
            page_ids.append(target["id"])
    for page_id in page_ids:
        if await pages.find_page(session, principal, uuid.UUID(page_id)) is None:
            return False
    evidence = set(proposal.arguments.get("evidence_ids") or [])
    if evidence:
        readable = await session.scalars(
            readable_items(principal).where(MemoryItem.id.in_([uuid.UUID(e) for e in evidence]))
        )
        if len(list(readable)) != len(evidence):
            return False
    return True


async def view(session: AsyncSession, principal: Principal, proposal: AskProposal) -> Shown:
    """A proposal as the person may see it now: restricted when they no longer read what it
    was derived from or where it goes. Every answer that carries a proposal goes through it."""
    narrowed = dataclasses.replace(principal, workspace_id=proposal.workspace_id)
    rechecked = await recheck(session, narrowed, Provenance.load(proposal.provenance))
    restricted = (
        # Its text went with what it was made from (``conversations.forget_items``).
        not proposal.preview
        or bool(rechecked.unreadable)
        or not await _targets_readable(session, narrowed, proposal)
    )
    state = proposal.status
    if state == "pending" and _expired(proposal):
        state = "expired"
    return Shown(proposal, state, restricted)


async def list_proposals(
    session: AsyncSession, principal: Principal, conversation_id: uuid.UUID
) -> list[Shown]:
    """The proposals of a conversation, each checked again against the person's access."""
    await conversations.get_conversation(session, principal, conversation_id)
    found = await session.scalars(
        select(AskProposal)
        .where(
            AskProposal.conversation_id == conversation_id,
            AskProposal.user_id == principal.user_id,
        )
        .order_by(AskProposal.created_at, AskProposal.id)
    )
    return [await view(session, principal, proposal) for proposal in found]


async def of_turns(
    session: AsyncSession, principal: Principal, turn_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[Shown]]:
    """The proposals of saved turns of the person, by turn, each checked again."""
    if not turn_ids:
        return {}
    found = await session.scalars(
        select(AskProposal)
        .where(AskProposal.turn_id.in_(list(turn_ids)), AskProposal.user_id == principal.user_id)
        .order_by(AskProposal.created_at, AskProposal.id)
    )
    shown: dict[uuid.UUID, list[Shown]] = {}
    for proposal in found:
        shown.setdefault(proposal.turn_id, []).append(await view(session, principal, proposal))
    return shown


async def pending_conversations(
    session: AsyncSession, principal: Principal, conversation_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Find saved conversations with a readable proposal the caller can still decide."""
    if not conversation_ids or principal.token_id is not None:
        return set()
    found = await session.scalars(
        select(AskProposal)
        .join(AskTurn, AskTurn.id == AskProposal.turn_id)
        .where(
            AskProposal.conversation_id.in_(conversation_ids),
            AskProposal.user_id == principal.user_id,
            AskProposal.status == "pending",
            AskProposal.expires_at > func.now(),
        )
    )
    pending = set()
    for proposal in found:
        if proposal.conversation_id in pending:
            continue
        if (
            await permissions.get_workspace_access(session, principal, proposal.workspace_id)
            is None
        ):
            continue
        shown = await view(session, principal, proposal)
        if shown.status == "pending" and not shown.restricted:
            pending.add(proposal.conversation_id)
    return pending


def out(shown: Shown) -> AskProposalOut:
    """A proposal as the person is shown it: only its status while ``restricted``."""
    proposal = shown.proposal
    restricted = shown.restricted
    return AskProposalOut(
        id=proposal.id,
        conversation_id=proposal.conversation_id,
        turn_id=proposal.turn_id,
        tool=proposal.tool,
        status=shown.status,
        restricted=restricted,
        arguments=None if restricted else proposal.arguments,
        preview=None if restricted else AskProposalPreview.model_validate(proposal.preview),
        editable=editable(proposal) if shown.status == "pending" else [],
        level_floor=proposal.level_floor,
        result=None if restricted else proposal.result,
        can_undo=not restricted and _can_undo(proposal),
        undone=bool((proposal.result or {}).get("undone")),
        expires_at=proposal.expires_at,
        decided_at=proposal.decided_at,
        created_at=proposal.created_at,
    )


# --- From a saved answer ----------------------------------------------------------------------

_CITATION = re.compile(r"\s*\[\s*\d{1,4}(?:\s*[,;]\s*\d{1,4})*\s*\]")
_ACTION_TOOLS: dict[AnswerAction, str] = {
    "save_page": "create_page",
    "create_task": "create_rows",
    "add_fact": "add_fact",
}


def _unavailable_answer() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "ask.answer_unavailable",
        "Only an answer you can still read entirely can be saved",
    )


def _label(title: str | None) -> str:
    return " ".join((title or "(untitled)").replace("[", "(").replace("]", ")").split())


def _cited(row: ContentRow) -> str:
    """A source as page Markdown: a citation of a memory item, a mention of a page."""
    match row:
        case MemoryItem():
            return f"[{_label(row.title)}]({content.memory_uri(row.id)})"
        case Page():
            return f"[{_label(row.title)}]({content.page_uri(row.id)})"
        case Whiteboard():
            return _label(row.title)
        case Conversation():
            return _label(row.name or "Conversation")
    raise TypeError(type(row).__name__)


def _answer_markdown(answer: str, sources: list[tuple[int, ContentRow]]) -> str:
    if not sources:
        return answer
    lines = [f"{number}. {_cited(row)}" for number, row in sources]
    return f"{answer}\n\n## Sources\n\n" + "\n".join(lines)


async def _action_arguments(
    session: AsyncSession,
    principal: Principal,
    action: AskAnswerAction,
    question: str,
    answer: str,
    sources: list[tuple[int, ContentRow]],
) -> Json:
    title = action.title or " ".join(question.split())[:255]
    if action.action == "save_page":
        if action.project_id is None:
            raise _action_invalid("project_id", "A project is needed to save the answer as a page")
        return {
            "project_id": action.project_id,
            "parent_id": action.parent_id,
            "title": title,
            "markdown": _answer_markdown(answer, sources),
            "level_rank": action.level_rank,
        }
    if action.action == "create_task":
        if action.database_id is None:
            raise _action_invalid("database_id", "A database is needed to create a task")
        found = await get_database(session, principal, action.database_id, Role.EDITOR)
        if not any(
            prop.type is PropertyType.TITLE for prop in Schema(found.database.properties).active
        ):
            raise _action_invalid("database_id", "The database has no title property")
        rows = [{"title": title, "body": _answer_markdown(answer, sources)}]
        return {"database_id": action.database_id, "rows": rows}
    evidence = [
        row.id
        for _, row in sources
        if isinstance(row, MemoryItem) and row.kind is not MemoryKind.FACT
    ]
    if not evidence and action.project_id is None:
        raise _action_invalid(
            "project_id", "A fact without memory items as sources needs a project"
        )
    return {
        "text": " ".join(_CITATION.sub("", answer).split())[:5000],
        "title": action.title,
        "evidence_ids": evidence,
        "project_id": action.project_id,
        "level_rank": action.level_rank,
    }


def _action_invalid(field_name: str, message: str) -> ApiError:
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "ask.action_invalid",
        message,
        params={"field": field_name},
    )


def _provenance_unknown() -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "ask.answer_provenance_unknown",
        "This answer was saved before where its sources were read was kept with it: ask "
        "again to save the new answer",
    )


async def from_answer(
    session: AsyncSession,
    principal: Principal,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    action: AskAnswerAction,
) -> AskProposalOut:
    """Propose to save an answer as a page, a task or a fact, for the person to confirm with
    :func:`apply`; commits. The proposal belongs to the answer's turn and is derived from
    everything the answer depended on, which the person must still read entirely (409
    ``ask.answer_unavailable``), as it was read when the answer was written
    (``AskTurn.provenance``): where it was, the private audience it was restricted to and
    whether its project was private then, and at no lower level than then
    (``turn.level_rank``), whatever was lowered or opened since. A refusal of the write is
    422 ``ask.action_refused``.

    A turn saved before that was kept, or written from such a turn (``provenance`` null):
    nobody can tell how far what it was written from was read, and it is refused with 409
    ``ask.answer_provenance_unknown``."""
    _require_session(principal)
    conversation, turn = await conversations.get_turn(session, principal, conversation_id, turn_id)
    if turn.outcome != "answered" or not turn.answer or turn.workspace_id is None:
        raise _unavailable_answer()
    if turn.provenance is None or turn.unknown_input_ids:
        raise _provenance_unknown()
    narrowed = dataclasses.replace(principal, workspace_id=turn.workspace_id)
    ids = {*turn.item_ids, *(uuid.UUID(source["item_id"]) for source in turn.sources)}
    rows = await readable_by_id(session, narrowed, ids)
    if set(rows) != ids:
        raise _unavailable_answer()
    # Each source as it was read when the answer was written; read again since, it never
    # counts as more widely readable than then (``Provenance.note``).
    provenance = Provenance.load(turn.provenance)
    provenance.add(*rows.values())
    written_at = turn.level_rank or 0
    for source in list(provenance.sources.values()):
        # What the answer was written from was sent at the turn's level: lowered since, it
        # still counts at that level.
        if source.workspace_id == turn.workspace_id and source.level_rank is not None:
            provenance.note(
                dataclasses.replace(source, level_rank=max(source.level_rank, written_at))
            )
    sources = [
        (source["number"], rows[uuid.UUID(source["item_id"])])
        for source in sorted(turn.sources, key=lambda source: source["number"])
    ]
    tool = _ACTION_TOOLS[action.action]
    arguments = await _action_arguments(
        session, narrowed, action, turn.question, turn.answer, sources
    )
    try:
        proposed = await propose(
            session, narrowed, conversation, turn.id, tool, arguments, provenance
        )
    except ProposalRefused as refused:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "ask.action_refused",
            refused.message,
            params={"code": refused.code, **refused.params},
        ) from None
    shown = out(await view(session, narrowed, proposed.proposal))
    await session.commit()
    return shown
