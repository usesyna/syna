"""What an agent writes: its text with its sources, where it may go, how it is undone.

Text
----
* A line that states something carries the number of a source the run was given, like
  ``[2]``, which becomes a link to it (:func:`with_sources`). A line without one is refused,
  unless it was on the page already or the agent marked it ``[note]``: a remark that states
  no fact, which the second pass reads as such (``syna.agents.verify``).
* A web address is written only when the run was given that very address: what was read is
  never carried out in the address of an image or a link.

Where
-----
* In a project where the agent writes by itself the change is made, through the same tool,
  the same checks and the same locks as a change a person confirms in Ask
  (``proposals._hold``): nobody reads it who does not read what it was written from.
* In any other project it reads, the change is proposed to the admin behind the agent.

Undo
----
Each change keeps the version it left and how to go back. A person undoes it with their own
access, as long as nobody changed the same thing since (:func:`undo`).
"""

import re
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pycrdt import Doc
from pydantic import ValidationError
from pydantic_core import to_jsonable_python
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.agents.credential import Reach
from syna.agents.schemas import WRITE_TOOLS
from syna.ask import proposals
from syna.ask.models import AskConversation
from syna.ask.proposals import ProposalRefused
from syna.ask.provenance import (
    Provenance,
    SourceKind,
    level_floor,
    marked,
    private_projects,
    recheck,
)
from syna.ask.service import _CITATION, _URL, AskSource
from syna.auth.principal import principal_of_user
from syna.automations import origin
from syna.comments import service as comments
from syna.databases import rows
from syna.databases.access import get_row
from syna.databases.models import DatabaseRow
from syna.errors import ApiError
from syna.mcp import content, invoke, tools
from syna.messaging import messages
from syna.messaging.references import without_broadcasts
from syna.pages import revisions
from syna.pages import service as pages
from syna.pages.models import Page, PageRevision
from syna.pages.realtime import DocumentTooLarge, PageGone, VersionConflict, rooms
from syna.permissions import Principal, Role

NOTE = re.compile(r"\s*\[\s*note\s*\]", re.IGNORECASE)
REPLY_TOOL = "reply_to_comment_thread"
# Lines this short state too little to ask for a source: labels, dates, one name.
MIN_WORDS = 4

_WORD = re.compile(r"\w+")
_SOURCED = re.compile(r"syna://[a-z]+/|\[\[(?:page|memory|whiteboard|channel):")
_LEAD = re.compile(r"^(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+|>\s+)+")
_DELIMITER = re.compile(r"^\|?[\s:|-]*-{2,}[\s:|-]*\|?$")
_ID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")


class Rejected(Exception):
    """A write that cannot be made as asked: the model is told why."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Given:
    """What a run was given, and may therefore cite or repeat."""

    sources: list[AskSource] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)

    def has_address(self, address: str) -> bool:
        return any(address in text for text in self.texts)

    def ids(self) -> set[str]:
        return {str(source.passage.item_id) for source in self.sources}


# --- Text -------------------------------------------------------------------------------------


def _label(title: str | None) -> str:
    return " ".join((title or "(untitled)").replace("[", "(").replace("]", ")").split())


def _markdown_link(source: AskSource) -> str:
    passage = source.passage
    uri = {
        SourceKind.PAGE.value: content.page_uri,
        SourceKind.WHITEBOARD.value: content.whiteboard_uri,
    }.get(getattr(passage, "kind", ""), content.memory_uri)
    if getattr(passage, "kind", "") == SourceKind.CONVERSATION.value:
        return f"({_label(passage.title)})"
    return f"[{_label(passage.title)}]({uri(passage.item_id)})"


def _reference(source: AskSource) -> str:
    kind = {
        SourceKind.PAGE.value: "page",
        SourceKind.WHITEBOARD.value: "whiteboard",
        SourceKind.CONVERSATION.value: "channel",
    }.get(getattr(source.passage, "kind", ""), "memory")
    return f"[[{kind}:{source.passage.item_id}]]"


def _plain(source: AskSource) -> str:
    return f"({_label(source.passage.title)})"


STYLES = {"markdown": _markdown_link, "message": _reference, "plain": _plain}


def check_addresses(text: str, given: Given) -> None:
    for match in _URL.finditer(text):
        address = match.group(0).rstrip(".,;:!?)]}>\"'*_")
        named = _ID.search(address) if address.startswith("syna://") else None
        if not given.has_address(address) and (
            named is None or named.group(0).lower() not in given.ids()
        ):
            raise Rejected(
                "agent.unknown_address",
                f"You were not given the address {address[:80]!r}: write only addresses that "
                "are in what you read or in your instructions, exactly as they are there.",
            )


def _states(line: str) -> bool:
    text = _LEAD.sub("", line.strip())
    if not text or text.startswith(("#", ":::")) or text.endswith(":"):
        return False
    return len(_WORD.findall(text)) >= MIN_WORDS


def unsourced(text: str, given: Given, present: Collection[str] = ()) -> list[str]:
    """The lines of ``text`` that state something without saying where it comes from."""
    lines = text.splitlines()
    known = given.ids()
    found = []
    fenced = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
            continue
        header = (
            index + 1 < len(lines)
            and "|" in lines[index + 1]
            and _DELIMITER.match(lines[index + 1].strip())
        )
        if (
            fenced
            or stripped in present
            or header
            or _DELIMITER.match(stripped)
            or not _states(line)
            or NOTE.search(line)
            or _CITATION.search(line)
            or (_SOURCED.search(line) and any(i.lower() in known for i in _ID.findall(line)))
        ):
            continue
        found.append(stripped)
    return found


def with_sources(
    text: str, given: Given, style: str, *, present: Collection[str] = (), strict: bool = True
) -> str:
    """``text`` with its citations as links to the sources; :class:`Rejected` when a line has
    none, a number is not one of the sources, or an address was never given."""
    check_addresses(text, given)
    if strict and (missing := unsourced(text, given, present)):
        raise Rejected(
            "agent.source_missing",
            "Every line that states something needs the number of its source, like [2], or "
            "[note] when it states no fact. Missing on: "
            + "; ".join(f"“{line[:100]}”" for line in missing[:5]),
        )
    by_number = {source.number: source for source in given.sources}

    def link(match: re.Match[str]) -> str:
        numbers = [int(number) for number in re.findall(r"\d+", match.group(2))]
        for number in numbers:
            if number not in by_number:
                raise Rejected(
                    "agent.source_unknown",
                    f"No source has the number {number}: cite only the numbers you were given.",
                )
        return " " + " ".join(STYLES[style](by_number[number]) for number in dict.fromkeys(numbers))

    # What was there already stays as it is, numbers in brackets included.
    lines = [
        line if line.strip() in present else NOTE.sub("", _CITATION.sub(link, line))
        for line in text.splitlines()
    ]
    return "\n".join(lines).strip()


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for inner in value.values():
            yield from _strings(inner)
    elif isinstance(value, list | tuple):
        for inner in value:
            yield from _strings(inner)


# --- Writing ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Actor:
    """The agent and its run, as what it writes records them."""

    agent_id: uuid.UUID
    run_id: uuid.UUID
    account_id: uuid.UUID
    name: str

    def of(self, provenance: Provenance) -> "tools.AgentActor":
        return tools.AgentActor(
            conversation_id=self.run_id,
            provenance=tuple(provenance.dump()),
            agent_id=self.agent_id,
            run_id=self.run_id,
            account_id=self.account_id,
            name=self.name,
        )


@dataclass(frozen=True, slots=True)
class Written:
    # The change as the run keeps it.
    change: dict[str, Any]
    # What the model is told, and what of it needs the model's ceiling checked.
    text: str
    read: Provenance | None = None
    bare: str | None = None


def _unread(what: str, tool: str) -> Rejected:
    return Rejected(
        "request.invalid",
        f"base_version is required to change {what}: give the version {tool} returned when you "
        "read it.",
    )


def _stale(code: str) -> Rejected:
    """Someone wrote since the agent read. The version it is at now is not told: writing with
    it, without reading again, would take the place of what they wrote."""
    return Rejected(
        code, "Someone changed this since you read it: nothing was written. Read it again."
    )


async def _page_now(
    session: AsyncSession, principal: Principal, actor: Actor, page_id: uuid.UUID
) -> tuple[str, int]:
    """The page as Markdown and its version, as the run may read it."""
    found = await invoke.invoke(principal, actor.of(Provenance()), "get_page", {"id": str(page_id)})
    if found.error is not None or found.outcome is None:
        raise Rejected("page.not_found", "The page does not exist or you cannot edit it.")
    data = found.outcome.data
    return data.get("body", data["markdown"]), data["page"]["version"]


async def _sourced(
    session: AsyncSession,
    principal: Principal,
    actor: Actor,
    tool: str,
    arguments: dict[str, Any],
    given: Given,
    *,
    strict: bool,
) -> dict[str, Any]:
    """The arguments with every text sourced; a change of a page starts from it as it is now."""
    args = dict(arguments)
    current: str | None = None
    if tool == "update_page":
        current, version = await _page_now(session, principal, actor, args["id"])
        base = args.get("base_version")
        if base is None and args.get("mode") != "append":
            raise _unread("the page", "get_page")
        if base is not None and base != version:
            raise _stale("page.version_conflict")
        args["base_version"] = version
        given.texts.append(current)
    present = {line.strip() for line in (current or "").splitlines()}
    if args.get("markdown"):
        args["markdown"] = with_sources(args["markdown"], given, "markdown", present=present)
    if tool == "create_rows":
        args["rows"] = [
            {**row, "body": with_sources(row["body"], given, "markdown")}
            if row.get("body")
            else row
            for row in args["rows"]
        ]
    if tool == "post_message":
        # An agent calls nobody together: no @everyone, @here or group.
        args["text"] = without_broadcasts(
            with_sources(args["text"], given, "message", strict=strict)
        )
    if tool == REPLY_TOOL:
        args["body"] = with_sources(args["body"], given, "plain", strict=strict)
    for text in _strings(
        [args.get("title"), args.get("values"), [r.get("values") for r in args.get("rows") or ()]]
    ):
        check_addresses(text, given)
    return args


def _validated(tool: str, arguments: Mapping[str, Any]) -> Any:
    try:
        return tools.TOOLS[tool].arguments.model_validate(dict(arguments))
    except ValidationError as exc:
        summary = "; ".join(
            f"{'.'.join(map(str, error['loc'])) or 'arguments'}: {error['msg']}"
            for error in exc.errors()
        )
        raise Rejected("request.invalid", f"The arguments are not valid ({summary})") from None


async def write(
    session: AsyncSession,
    principal: Principal,
    actor: Actor,
    reach: Reach,
    tool: str,
    arguments: Mapping[str, Any],
    provenance: Provenance,
    given: Given,
    *,
    conversation: Callable[[], Awaitable[AskConversation]] | None,
    turn_id: uuid.UUID,
    answering: uuid.UUID | None = None,
    strict: bool = True,
) -> Written:
    """Make the change, or propose it where the agent does not write by itself.

    ``answering``: the conversation or the comment thread where a person mentioned the agent,
    which takes its answer whatever the projects it writes in. ``conversation``: where a
    proposal waits. ``strict`` False: the lines without a source were taken out already.
    Raises :class:`Rejected`; commits what it stores."""
    if tool not in WRITE_TOOLS and not (tool == REPLY_TOOL and answering is not None):
        raise Rejected("tool.not_available", f"No tool named {tool!r} is available to you.")
    _validated(tool, arguments)
    args = await _sourced(session, principal, actor, tool, dict(arguments), given, strict=strict)
    model = _validated(tool, args)
    args = to_jsonable_python(args)

    rechecked = await recheck(session, principal, provenance)
    if rechecked.unreadable:
        raise Rejected(
            "ask.sources_changed", "Some of what you read can no longer be read: stop here."
        )
    stored = Provenance.load(provenance.dump())
    for source in rechecked.current.sources.values():
        stored.note(source)
    try:
        resolved = await proposals._resolve(session, principal, tool, model)
    except ProposalRefused as refused:
        raise Rejected(refused.code, refused.message) from None
    answers = answering is not None and answering in (
        getattr(model, "conversation_id", None),
        getattr(model, "thread_id", None),
    )
    if resolved.project_id not in reach.write and not answers:
        if conversation is None:
            raise Rejected("agent.not_allowed", "You may not write there.")
        return await _propose(
            session, principal, await conversation(), turn_id, tool, args, stored, resolved
        )

    level = resolved.level_rank
    if tool in proposals._LEVEL_TOOLS:
        floor = level_floor(stored).get(resolved.workspace_id)
        asked = model.level_rank if model.level_rank is not None else resolved.level_rank
        level = max(asked or 0, resolved.minimum, floor or 0)
        args["level_rank"] = level
    if tool == "update_row":
        if model.base_version is None:
            raise _unread("a row", "get_row")
        if model.base_version != (resolved.row_version or 0):
            raise _stale("database.conflict")
    model = _validated(tool, args)
    target = proposals._placed(resolved, level)
    try:
        await proposals._check(session, principal, stored, target)
    except ProposalRefused as refused:
        raise Rejected(refused.code, refused.message) from None
    readers = await proposals._reader_ids(session, target, level)
    change = await _before(session, principal, tool, model, resolved)
    # Ends the transaction: the call below takes its own locks.
    await session.commit()

    with origin.rule_writes():
        called = await invoke.invoke(
            principal,
            actor.of(stored),
            tool,
            args,
            before=_still_admin(proposals._hold(stored, tool, model, target, readers)),
        )
    if called.error is not None or called.outcome is None:
        assert called.error is not None
        if called.error.code in ("page.version_conflict", "database.conflict"):
            raise _stale(called.error.code)
        raise Rejected(called.error.code, called.error.message)
    await _after(session, change, called.outcome.data)
    await session.commit()
    result = Provenance()
    result.add(*resolved.read)
    return Written(
        change,
        called.outcome.text,
        marked(result, await private_projects(session, principal.user_id)),
        "Done.",
    )


def _still_admin(
    hold: Callable[["tools.Call"], Awaitable[None]],
) -> Callable[["tools.Call"], Awaitable[None]]:
    """``hold``, for an agent whose admin still administers the workspace."""

    async def before(call: "tools.Call") -> None:
        await hold(call)
        workspace_id = call.principal.workspace_id
        assert workspace_id is not None
        # The credential is narrower than the person: their own role is what counts.
        admin = await principal_of_user(call.session, call.principal.user_id)
        access = await permissions.get_workspace_access(call.session, admin, workspace_id)
        if access is None or not access.role.at_least(Role.ADMIN):
            raise tools.ToolError(
                "agent.not_allowed", "The admin behind you no longer runs this workspace."
            )

    return before


async def _propose(
    session: AsyncSession,
    principal: Principal,
    conversation: AskConversation,
    turn_id: uuid.UUID,
    tool: str,
    args: dict[str, Any],
    stored: Provenance,
    resolved: "proposals._Resolved",
) -> Written:
    try:
        proposed = await proposals.propose(
            session, principal, conversation, turn_id, tool, args, stored, by_agent=True
        )
    except ProposalRefused as refused:
        raise Rejected(refused.code, refused.message) from None
    change = {
        "tool": tool,
        "proposal_id": str(proposed.proposal.id),
        "kind": resolved.subject[0] if resolved.subject else "project",
        "id": str(resolved.subject[1] if resolved.subject else resolved.project_id),
    }
    await session.commit()
    told = "Proposed, NOT done: you may not write there by yourself. The admin behind you decides."
    return Written(change, told)


# --- What a change keeps ----------------------------------------------------------------------


async def _before(
    session: AsyncSession,
    principal: Principal,
    tool: str,
    model: Any,
    resolved: "proposals._Resolved",
) -> dict[str, Any]:
    """The change as it is known before it is made, with what undoing it goes back to."""
    change: dict[str, Any] = {"tool": tool}
    if tool == "update_page":
        found = await pages.get_page(session, principal, model.id, Role.EDITOR, in_trash=False)
        revision_id = await session.scalar(
            select(PageRevision.id)
            .where(
                PageRevision.page_id == model.id,
                PageRevision.page_version == model.base_version,
            )
            .order_by(PageRevision.created_at.desc())
            .limit(1)
        )
        if revision_id is None:
            # The history keeps the page as it was, whoever restores it.
            revision_id = (await pages.save_version(session, found, None)).id
        change |= {
            "kind": "page",
            "id": str(model.id),
            "revision_id": str(revision_id),
            "title": found.page.title if model.title is not None else None,
        }
    elif tool == "update_row":
        row = await session.get_one(DatabaseRow, model.row_id, populate_existing=True)
        page = await session.get_one(Page, model.row_id, populate_existing=True)
        change |= {
            "kind": "database_row",
            "id": str(model.row_id),
            "values": dict(row.values),
            "title": page.title,
        }
    elif resolved.subject is not None:
        change |= {"kind": resolved.subject[0], "id": str(resolved.subject[1])}
    return change


async def _versions(session: AsyncSession, row_ids: list[uuid.UUID]) -> list[dict[str, Any]]:
    found = await session.execute(
        select(DatabaseRow.id, DatabaseRow.version, Page.version.label("body"))
        .join(Page, Page.id == DatabaseRow.id)
        .where(DatabaseRow.id.in_(row_ids))
    )
    return [{"id": str(row.id), "version": row.version, "body": row.body} for row in found]


async def _after(session: AsyncSession, change: dict[str, Any], data: Mapping[str, Any]) -> None:
    """What the call left, as undoing it must still find it."""
    tool = change["tool"]
    if tool in ("create_page", "update_page"):
        change |= {
            "kind": "page",
            "id": str(data["page"]["id"]),
            "version": data["page"]["version"],
        }
    elif tool == "create_rows":
        change["rows"] = await _versions(session, [row["id"] for row in data["rows"]])
    elif tool == "update_row":
        row = await session.get_one(DatabaseRow, uuid.UUID(change["id"]), populate_existing=True)
        before, now = change["values"], dict(row.values)
        change["values"] = {
            key: before.get(key) for key in {*before, *now} if before.get(key) != now.get(key)
        }
        page = await session.get_one(Page, uuid.UUID(change["id"]), populate_existing=True)
        if page.title == change["title"]:
            change["title"] = None
        change["version"] = row.version
    elif tool == "post_message":
        message = data["message"]
        change |= {
            "kind": "message",
            "id": str(message["id"]),
            "conversation_id": str(message["conversation_id"]),
        }
    elif tool == REPLY_TOOL:
        change |= {"comment_id": str(data["comment_id"]), "thread_id": str(data["thread_id"])}


# --- Undoing ----------------------------------------------------------------------------------


def _changed_since() -> ApiError:
    return ApiError(
        409, "agent_change.changed_since", "This was changed after the agent: undo it by hand"
    )


def _gone() -> ApiError:
    return ApiError(404, "agent_change.not_found", "This change can no longer be undone")


async def _undo_page(session: AsyncSession, principal: Principal, change: dict[str, Any]) -> None:
    page_id = uuid.UUID(change["id"])
    found = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
    if found.page.version != change["version"]:
        raise _changed_since()
    if change["tool"] == "create_page":
        if await pages.has_descendants(session, page_id):
            raise _changed_since()
        await pages.trash_page(session, found)
        return
    if "title" not in change:
        # What it was before was deleted for good.
        raise _gone()
    revision_id = uuid.UUID(change["revision_id"])

    def restore(doc: Doc, source: PageRevision) -> None:
        revisions.restore_document(doc, source.state)

    if change.get("title") is not None:
        await pages.update_page(session, found, {"title": change["title"]})
    await session.commit()
    try:
        await rooms.restore(found, revision_id, restore, base_version=change["version"])
    except VersionConflict:
        raise _changed_since() from None
    except (PageGone, DocumentTooLarge):
        raise _gone() from None


async def _undo_rows(session: AsyncSession, principal: Principal, change: dict[str, Any]) -> None:
    if change["tool"] == "update_row":
        if "values" not in change:
            raise _gone()
        row = await get_row(session, principal, uuid.UUID(change["id"]), Role.EDITOR)
        await rows.update_row(
            session,
            principal,
            row,
            values=change["values"],
            title=change["title"],
            base_version=change["version"],
        )
        return
    for entry in change["rows"]:
        row = await get_row(session, principal, uuid.UUID(entry["id"]), Role.EDITOR)
        [now] = await _versions(session, [row.id])
        if now != entry or await pages.has_descendants(session, row.id):
            raise _changed_since()
        await rows.trash_row(session, row)


async def _undo_words(
    session: AsyncSession, principal: Principal, change: dict[str, Any], *, is_admin: bool
) -> None:
    """Take back what the agent said: an admin, or who manages the channel or the project."""
    if change["tool"] == REPLY_TOOL:
        comment, thread, target = await comments.get_comment(
            session, principal, uuid.UUID(change["comment_id"])
        )
        await comments.delete_comment(session, principal, comment, thread, target)
        return
    message, access = await messages.require_message(session, principal, uuid.UUID(change["id"]))
    if message.deleted_at is not None:
        raise _gone()
    if not (is_admin or access.can_manage):
        raise ApiError(403, "agent_change.cannot_undo", "Only an admin can take this back")
    await session.refresh(access.conversation, with_for_update=True)
    await messages.remove_content(session, access.conversation, message)


async def undo(
    session: AsyncSession, principal: Principal, change: dict[str, Any], *, is_admin: bool
) -> None:
    """Undo a change with the person's own access, unless something changed since; the change
    is marked and the caller commits."""
    if change.get("proposal_id") or change.get("undone_at"):
        raise _gone()
    with origin.rule_writes():
        if change["tool"] in ("create_page", "update_page"):
            await _undo_page(session, principal, change)
        elif change["tool"] in ("create_rows", "update_row"):
            await _undo_rows(session, principal, change)
        else:
            await _undo_words(session, principal, change, is_admin=is_admin)
    change["undone_at"] = datetime.now(UTC).isoformat()
