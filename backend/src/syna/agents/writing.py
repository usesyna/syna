"""What an agent writes: its text with its sources, where it may go, how it is undone.

Text
----
* A line that states something carries the number of a source the run was given, like
  ``[2]``, which becomes a link to it (:func:`with_sources`). A line without one is refused,
  unless it was on the page already or the agent marked it ``[note]``: a remark that states
  no fact, which the second pass reads as such (``syna.agents.verify``).
* A web address is written only when the run was given that very address: what was read is
  never carried out in it. It is looked for in the text and in the document the text becomes,
  where nothing can hide it. Nothing from the web is shown in the page (an image, an embed):
  a browser asks for its address by itself.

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

import contextlib
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

from pycrdt import Doc
from pydantic import ValidationError
from pydantic_core import to_jsonable_python
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.agents.credential import Reach
from syna.agents.models import AgentRunChange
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
from syna.ask.service import _CITATION, AskSource
from syna.auth.principal import principal_of_user
from syna.automations import origin
from syna.comments import service as comments
from syna.databases import rows
from syna.databases.access import get_row
from syna.databases.models import Database, DatabaseRow
from syna.databases.properties import PropertyType, Schema
from syna.databases.schemas import DatabaseRowRevision
from syna.errors import ApiError
from syna.mcp import content, invoke, tools
from syna.messaging import messages
from syna.messaging.references import without_broadcasts
from syna.pages import document, revisions
from syna.pages import service as pages
from syna.pages.models import ContentDependency, Page, PageKind, PageRevision
from syna.pages.realtime import DocumentTooLarge, PageGone, VersionConflict, rooms
from syna.permissions import Principal, Role
from syna.workspaces import hold

NOTE = re.compile(r"(?<!\s)\s*\[\s*note\s*\]", re.IGNORECASE)
REPLY_TOOL = "reply_to_comment_thread"
# Lines this short state too little to ask for a source: labels, dates, one name.
MIN_WORDS = 4

# Also as a browser reads them: with one slash or none, or the slashes the other way round.
_ADDRESS = re.compile(
    r"(?:\b[a-z][a-z0-9+.-]*:[/\\]{2}|\bhttps?:|\bmailto:|\bwww\.)\S+", re.IGNORECASE
)
# Within Syna: a path, a place in the page or a reference.
_INSIDE = re.compile(r"/(?![/\\])|#|syna:")
_WORD = re.compile(r"\w+")
_SOURCED = re.compile(r"syna://[a-z]+/|\[\[(?:page|memory|whiteboard|channel):")
_LEAD = re.compile(r"^(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+|>\s+)+")
_DELIMITER = re.compile(r"^(?:(?!--)[\s:|-])*--[\s:|-]*$")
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
    addresses: set[str] = field(default_factory=set)

    def allow(self, text: str) -> None:
        """The addresses of a text may be written."""
        self.addresses.update(_addresses(text))

    def returned(self, data: Any, asked: Mapping[str, Any]) -> None:
        """The addresses in what a tool returned may be written. Not one of the call itself:
        a result repeats what was asked, and the model may ask for anything."""
        own = "\n".join(_strings(asked))
        for text in _strings(to_jsonable_python(data, fallback=str)):
            self.addresses.update(found for found in _addresses(text) if found not in own)

    def has_address(self, address: str) -> bool:
        forms = {address, unquote(address)}
        return any(form in known for form in forms for known in self.addresses)

    def has_title(self, page_id: str, title: str | None) -> bool:
        """Whether the page was shown with this title, as the list of sources names it."""
        shown = f"“{title or '(untitled)'}” id={page_id}"
        return any(shown in text for text in self.texts)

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


def _addresses(text: str) -> list[str]:
    return [match.group(0).rstrip(".,;:!?)]}>\"'*_") for match in _ADDRESS.finditer(text)]


def _document(text: str) -> tuple[list[str], set[str], list[str]]:
    """What the text becomes in a page: the targets of its links, the addresses it shows
    something from, and its words."""
    links, shown, words = [], set(), []
    for node in document.nodes(content.from_markdown(text)):
        attrs = node.get("attrs") or {}
        inline = [child for child in node.get("content") or () if child.get("type") == "text"]
        words.append("".join(child["text"] for child in inline))
        for mark in node.get("marks") or ():
            links.append(str((mark.get("attrs") or {}).get("href") or ""))
        address = str(attrs.get("url") or attrs.get("src") or "")
        if address and not _INSIDE.match(address):
            shown.add(address)
    return [link for link in links if link and not _INSIDE.match(link)], shown, words


def check_document(text: str, given: Given, present: str = "") -> None:
    """:func:`check_addresses` for a text written as Markdown. ``present``: the page it goes
    in, whose images may stay as they are."""
    links, shown, words = _document(text)
    if shown - _document(present)[1]:
        raise Rejected(
            "agent.outside_media",
            "You may not show an image, a file or a page from the web: write a link instead.",
        )
    for address in links:
        _check_address(address, given)
    for line in words:
        check_addresses(line, given)


def check_addresses(text: str, given: Given) -> None:
    for address in _addresses(text):
        _check_address(address, given)


def _check_address(address: str, given: Given) -> None:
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
    text: str, given: Given, style: str, *, current: str = "", strict: bool = True
) -> str:
    """``text`` with its citations as links to the sources; :class:`Rejected` when a line has
    none, a number is not one of the sources, or an address was never given."""
    present = {line.strip() for line in current.splitlines()}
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
    written = "\n".join(lines).strip()
    check_addresses(written, given)
    if style != "plain":
        check_document(written, given, current)
    return written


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

    def of(self, provenance: Provenance, record: "Record | None" = None) -> "tools.AgentActor":
        return tools.AgentActor(
            conversation_id=self.run_id,
            provenance=tuple(provenance.dump()),
            agent_id=self.agent_id,
            run_id=self.run_id,
            account_id=self.account_id,
            name=self.name,
            record=record,
        )


@dataclass(frozen=True, slots=True)
class Leave:
    """What a run may still do, held right before a change of it is committed."""

    # How many more changes it may make.
    changes: int
    # When it must be over, on the monotonic clock.
    until: float

    def check(self, counted: int) -> None:
        if counted > self.changes:
            raise tools.ToolError(
                "agent.too_many_changes",
                f"This changes {counted} rows and you may make {self.changes} more changes in "
                "this run: nothing was written.",
            )
        if time.monotonic() > self.until:
            raise tools.ToolError("agent.out_of_time", "Your time is over: nothing was written.")


def counted_in(tool: str, args: Mapping[str, Any]) -> int:
    """How many changes a call is: each row it adds is one."""
    return len(args["rows"]) if tool == "create_rows" else 1


@dataclass(frozen=True, slots=True)
class Written:
    # The change as the log keeps it (``AgentRunChange.data``); None when nothing changed.
    change: dict[str, Any] | None
    # What the model is told, and what of it needs the model's ceiling checked.
    text: str
    read: Provenance | None = None
    bare: str | None = None
    # How many of the changes a run may make it took.
    counted: int = 0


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
) -> tuple[str, int, str]:
    """The page as Markdown, its version and its title, as the run may read them."""
    found = await invoke.invoke(principal, actor.of(Provenance()), "get_page", {"id": str(page_id)})
    if found.error is not None or found.outcome is None:
        raise Rejected("page.not_found", "The page does not exist or you cannot edit it.")
    data = found.outcome.data
    page = data["page"]
    return data.get("body", data["markdown"]), page["version"], page["title"]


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
    current = ""
    if tool == "update_page":
        current, version, title = await _page_now(session, principal, actor, args["id"])
        base = args.get("base_version")
        if base is None and args.get("mode") != "append":
            raise _unread("the page", "get_page")
        if base is not None and base != version:
            raise _stale("page.version_conflict")
        if args.get("title") is not None and not given.has_title(str(args["id"]), title):
            # The version does not count the title: someone gave it this one since.
            raise _stale("page.version_conflict")
        args["base_version"] = version
        given.allow(current)
        given.addresses.update(_document(current)[0])
    if args.get("markdown"):
        args["markdown"] = with_sources(args["markdown"], given, "markdown", current=current)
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
    leave: Leave,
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
    counted = 0 if answers else counted_in(tool, args)
    try:
        leave.check(counted)
    except tools.ToolError as over:
        raise Rejected(over.code, over.message) from None
    if not answers and (
        resolved.project_id not in reach.write
        or await _reaches_further(session, tool, model, resolved, reach)
    ):
        if conversation is None:
            raise Rejected("agent.not_allowed", "You may not write there.")
        return await _propose(
            session,
            principal,
            actor,
            await conversation(),
            turn_id,
            tool,
            args,
            stored,
            resolved,
            leave,
        )

    level = resolved.level_rank
    if tool in proposals._LEVEL_TOOLS:
        floor = level_floor(stored).get(resolved.workspace_id)
        asked = model.level_rank if model.level_rank is not None else resolved.level_rank
        level = max(asked or 0, resolved.minimum, floor or 0)
        args["level_rank"] = level
    if tool == "update_row":
        if model.page_layout is not None:
            raise Rejected("request.invalid", "How a page is laid out is for a person to choose.")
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
    record = Record(actor.run_id, tool, leave, counted=counted)
    await _before(session, principal, model, resolved, record)
    # Ends the transaction: the call below takes its own locks.
    await session.commit()

    # The room of a page stores the edits people have not stored yet first, which are theirs:
    # it takes the change of the agent alone for one that starts no rule.
    with contextlib.nullcontext() if tool == "update_page" else origin.rule_writes():
        called = await invoke.invoke(
            principal,
            actor.of(stored, record),
            tool,
            args,
            before=_still_admin(proposals._hold(stored, tool, model, target, readers), record),
            # A page is written by its room, which keeps the record itself.
            after=None if tool == "update_page" else _recorded(record),
        )
    if called.error is not None or called.outcome is None:
        assert called.error is not None
        if called.error.code in ("page.version_conflict", "database.conflict"):
            raise _stale(called.error.code)
        raise Rejected(called.error.code, called.error.message)
    result = Provenance()
    result.add(*resolved.read)
    return Written(
        record.data if record.kept else None,
        called.outcome.text,
        marked(result, await private_projects(session, principal.user_id)),
        "Done.",
        record.counted if record.kept else 0,
    )


async def _reaches_further(
    session: AsyncSession, tool: str, model: Any, resolved: "proposals._Resolved", reach: Reach
) -> bool:
    """Whether a change where the agent may write shows or changes something elsewhere, which
    is for a person to decide: on the web, to somebody a page was given to, or in the rows of
    a project it only proposes in, through the other side of a relation."""
    from syna.grants.service import given_to
    from syna.synced_blocks.service import published_outside

    place = resolved.subject[1] if resolved.subject else getattr(resolved.parent, "id", None)
    if tool == "post_message" or place is None:
        return False
    page = await session.get_one(Page, place)
    if await published_outside(session, page) or await given_to(session, page.id):
        return True
    if tool not in ("create_rows", "update_row"):
        return False
    database = await session.get_one(
        Database, page.parent_id if page.kind is PageKind.ROW else page.id
    )
    schema = Schema(database.properties)
    entries = model.rows if tool == "create_rows" else [model]
    others = set()
    keys = {key for entry in entries for key in entry.values or ()}
    if any(getattr(entry, "template_id", None) for entry in entries):
        # The template gives values of its own.
        keys.update(prop.id for prop in schema.active)
    for key in keys:
        prop = schema.get(key) or schema.by_name_folded(str(key))
        if prop is not None and prop.type is PropertyType.RELATION and prop.config.get("two_way"):
            others.add(uuid.UUID(str(prop.config["database_id"])))
    if not others:
        return False
    projects = set(await session.scalars(select(Page.project_id).where(Page.id.in_(others))))
    return not projects <= set(reach.write)


def _recorded(record: "Record") -> Callable[["tools.Call", "tools.Outcome"], Awaitable[Any]]:
    async def after(call: "tools.Call", outcome: "tools.Outcome") -> tuple[()]:
        await record.written(call.session, outcome.data)
        return ()

    return after


def _still_admin(
    hold: Callable[["tools.Call"], Awaitable[None]], record: "Record"
) -> Callable[["tools.Call"], Awaitable[None]]:
    """``hold``, for an agent whose admin still administers the workspace."""

    async def before(call: "tools.Call") -> None:
        call.session.info[rows.ROWS_BEFORE] = record.before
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
    actor: Actor,
    conversation: AskConversation,
    turn_id: uuid.UUID,
    tool: str,
    args: dict[str, Any],
    stored: Provenance,
    resolved: "proposals._Resolved",
    leave: Leave,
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
    counted = counted_in(tool, args)
    await keep(session, actor.run_id, change, counted)
    try:
        leave.check(counted)
    except tools.ToolError as over:
        raise Rejected(over.code, over.message) from None
    await session.commit()
    told = "Proposed, NOT done: you may not write there by yourself. The admin behind you decides."
    return Written(change, told, counted=counted)


# --- What a change keeps ----------------------------------------------------------------------


@dataclass
class Record:
    """The change of a run as undoing it needs it, written in the transaction of the change
    (:class:`syna.mcp.tools.AgentRecord`): a worker that dies right after leaves both, and
    nobody's later edit is taken for the agent's."""

    run_id: uuid.UUID
    tool: str
    leave: Leave
    # How many of the changes a run may make it takes.
    counted: int = 1
    data: dict[str, Any] = field(default_factory=dict)
    # Of a page the agent gives a title: the title it has when the agent was told of it.
    title: str | None = None
    before: list[rows.RowBefore] = field(default_factory=list)
    kept: bool = False
    dependencies: list[ContentDependency] = field(default_factory=list)

    def depends(self, dependency: ContentDependency) -> None:
        self.dependencies.append(dependency)

    async def locked(self, session: AsyncSession) -> None:
        if self.title is None:
            return
        page_id = uuid.UUID(self.data["id"])
        title = await session.scalar(select(Page.title).where(Page.id == page_id))
        if title != self.title:
            raise tools.ToolError("page.version_conflict", "The page has another title now.")
        self.data["title"] = title

    async def written(self, session: AsyncSession, data: Mapping[str, Any]) -> None:
        if self.tool == "update_row" and not self.before:
            # The row was so already.
            return
        self.data |= {"tool": self.tool, **await self._left(session, data)}
        if self.dependencies:
            await session.flush()
            self.data["dependencies"] = [str(entry.id) for entry in self.dependencies]
        if self.tool == "update_row":
            # The rows a date moved with it are changes too.
            self.counted = len(self.before)
        self.leave.check(self.counted)
        self.kept = True
        await keep(session, self.run_id, self.data, self.counted)

    async def _left(self, session: AsyncSession, data: Mapping[str, Any]) -> dict[str, Any]:
        match self.tool:
            case "create_page":
                page_id = uuid.UUID(str(data["page"]["id"]))
                return {
                    "kind": "page",
                    "id": str(page_id),
                    "state": await _page_state(session, page_id),
                }
            case "update_page":
                title = await session.scalar(
                    select(Page.title).where(Page.id == uuid.UUID(self.data["id"]))
                )
                if self.data.get("title") == title:
                    self.data["title"] = None
                return {"version": data["page"]["version"], "title_left": title}
            case "create_rows":
                ids = [row["id"] for row in data["rows"]]
                left = await _row_revisions(session, ids)
                return {
                    "rows": [
                        {"id": str(row_id), "left": left[row_id].model_dump(mode="json")}
                        for row_id in ids
                    ]
                }
            case "update_row":
                left = await _row_revisions(session, [row.row_id for row in self.before])
                return {
                    "rows": [
                        {
                            "id": str(row.row_id),
                            "values": row.values,
                            "title": row.title,
                            "version": left[row.row_id].version,
                        }
                        for row in self.before
                    ]
                }
            case "post_message":
                message = data["message"]
                return {
                    "kind": "message",
                    "id": str(message["id"]),
                    "conversation_id": str(message["conversation_id"]),
                }
            case _:
                return {"comment_id": str(data["comment_id"]), "thread_id": str(data["thread_id"])}


def ids_of(change: Mapping[str, Any]) -> list[uuid.UUID]:
    """What a change is in: the pages or rows, or the conversation of a message."""
    if "rows" in change:
        return [uuid.UUID(row["id"]) for row in change["rows"]]
    if change.get("kind") == "project":
        # Something new it proposes there: it is not made yet.
        return []
    value = change.get("conversation_id") or change.get("id")
    return [uuid.UUID(value)] if value else []


async def keep(
    session: AsyncSession, run_id: uuid.UUID, data: dict[str, Any], counted: int
) -> None:
    """Add a change to the log of a run; the caller commits it with the change."""
    last = await session.scalar(
        select(func.max(AgentRunChange.position)).where(AgentRunChange.run_id == run_id)
    )
    session.add(
        AgentRunChange(
            run_id=run_id,
            position=0 if last is None else last + 1,
            data=to_jsonable_python(data),
            counted=counted,
        )
    )
    await session.flush()


async def _before(
    session: AsyncSession,
    principal: Principal,
    model: Any,
    resolved: "proposals._Resolved",
    record: Record,
) -> None:
    """What the change goes back to, as far as it is known before it is made."""
    if record.tool == "update_page":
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
        record.data |= {"kind": "page", "id": str(model.id), "revision_id": str(revision_id)}
        if model.title is not None:
            record.title = found.page.title
    elif record.tool == "update_row":
        record.data |= {"kind": "database_row", "id": str(model.row_id)}
    elif resolved.subject is not None:
        record.data |= {"kind": resolved.subject[0], "id": str(resolved.subject[1])}


async def _page_state(session: AsyncSession, page_id: uuid.UUID) -> dict[str, Any]:
    """Everything of a page a person may have changed since."""
    page = (
        await session.execute(
            select(
                Page.version,
                Page.title,
                Page.updated_at,
                Page.level_rank,
                Page.parent_id,
                Page.project_id,
            ).where(Page.id == page_id)
        )
    ).one()
    return to_jsonable_python(dict(page._mapping))


async def _row_revisions(
    session: AsyncSession, row_ids: list[uuid.UUID]
) -> dict[uuid.UUID, DatabaseRowRevision]:
    found = await session.execute(
        select(
            DatabaseRow.id,
            DatabaseRow.version,
            DatabaseRow.position,
            Page.updated_at,
            Page.level_rank,
        )
        .join(Page, Page.id == DatabaseRow.id)
        .where(DatabaseRow.id.in_(row_ids))
    )
    return {
        row.id: DatabaseRowRevision(
            version=row.version,
            updated_at=row.updated_at,
            level_rank=row.level_rank,
            position=row.position,
        )
        for row in found
    }


# --- Undoing ----------------------------------------------------------------------------------


def _changed_since() -> ApiError:
    return ApiError(
        409, "agent_change.changed_since", "This was changed after the agent: undo it by hand"
    )


def gone() -> ApiError:
    return ApiError(404, "agent_change.not_found", "This change can no longer be undone")


# Marks the change as undone, in the transaction that undoes it.
type Mark = Callable[[AsyncSession], Awaitable[None]]


async def _undo_page(
    session: AsyncSession, principal: Principal, change: dict[str, Any], mark: Mark
) -> None:
    page_id = uuid.UUID(change["id"])
    found = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
    if change["tool"] == "create_page":
        await _trash_new_page(session, found, change["state"])
        await mark(session)
        return
    if found.page.version != change["version"]:
        raise _changed_since()
    revision_id = uuid.UUID(change["revision_id"])

    def restore(doc: Doc, source: PageRevision) -> None:
        revisions.restore_document(doc, source.state)

    async def prepare(restoring: AsyncSession, now: pages.PageAccess) -> None:
        if change.get("title") is None:
            # The agent did not touch the title: whatever it is now stays.
            return
        if now.page.title != change["title_left"]:
            raise _changed_since()
        await pages.update_page(restoring, now, {"title": change["title"]})

    async def record(restoring: AsyncSession, _: int) -> None:
        await mark(restoring)

    # The room restores the text, the title and the mark in one transaction of its own.
    await session.commit()
    try:
        await rooms.restore(
            found,
            revision_id,
            restore,
            base_version=change["version"],
            prepare=prepare,
            record=record,
            store_context=origin.rule_writes,
        )
    except VersionConflict:
        raise _changed_since() from None
    except (PageGone, DocumentTooLarge):
        raise gone() from None


async def _trash_new_page(
    session: AsyncSession, found: pages.PageAccess, state: dict[str, Any]
) -> None:
    """Trash a page an agent created, exactly as the agent left it."""
    page_id, project_id = found.page.id, found.page.project_id
    # What someone is writing in it now counts too.
    await rooms.flush(page_id)
    # From here to the commit nobody writes in it, moves it or puts a page under it.
    await pages.lock_tree(session, project_id)
    found = await pages.get_page(session, found.principal, page_id, Role.EDITOR, in_trash=False)
    if await _page_state(session, page_id) != state or await pages.has_descendants(
        session, page_id
    ):
        raise _changed_since()
    await pages.trash_page(session, found)


async def _restore_rows(
    session: AsyncSession, principal: Principal, changed: list[dict[str, Any]]
) -> None:
    """Give the row an agent changed, and those its date moved, the values they had."""
    ids = [uuid.UUID(entry["id"]) for entry in changed]
    row = await get_row(session, principal, ids[0], Role.EDITOR)
    # The rows are of one database: from here to the commit nobody else writes in them.
    await pages.lock_tree(session, row.page.project_id)
    left = await _row_revisions(session, ids)
    if any(
        row_id not in left or left[row_id].version != entry["version"]
        for row_id, entry in zip(ids, changed, strict=True)
    ):
        raise _changed_since()
    for row_id, entry in zip(ids, changed, strict=True):
        row = await get_row(session, principal, row_id, Role.EDITOR)
        # Nothing is moved again: each row goes back to its own date.
        await rows.update_row(
            session, principal, row, values=entry["values"], title=entry["title"], shift=False
        )
    for row_id, entry in zip(ids, changed, strict=True):
        now = await session.get_one(DatabaseRow, row_id, populate_existing=True)
        if any(now.values.get(key) != value for key, value in entry["values"].items()):
            # A property or something it named is no longer what it was.
            raise _changed_since()


async def _undo_rows(session: AsyncSession, principal: Principal, change: dict[str, Any]) -> None:
    if change["tool"] == "update_row":
        await _restore_rows(session, principal, change["rows"])
        return
    for entry in change["rows"]:
        await rooms.flush(uuid.UUID(entry["id"]))
    for entry in change["rows"]:
        row = await get_row(session, principal, uuid.UUID(entry["id"]), Role.EDITOR)
        try:
            # Checks the row again under the lock of the tree, its body and children included.
            await rows.trash_row(
                session, row, expected=DatabaseRowRevision.model_validate(entry["left"])
            )
        except ApiError as refused:
            if refused.status_code != 409:
                raise
            raise _changed_since() from None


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
        raise gone()
    if not (is_admin or access.can_manage):
        raise ApiError(403, "agent_change.cannot_undo", "Only an admin can take this back")
    await hold.ensure_not_held(session, access.conversation.workspace_id)
    await session.refresh(access.conversation, with_for_update=True)
    await messages.remove_content(session, access.conversation, message)


async def undo(
    session: AsyncSession,
    principal: Principal,
    change: AgentRunChange,
    *,
    is_admin: bool,
    mark: Mark,
) -> None:
    """Undo a change with the person's own access, all of it or nothing: it is refused when
    something changed since. ``mark`` runs in the transaction that undoes it; the caller
    commits the session."""
    data = change.data
    if data.get("proposal_id") or data.get("forgotten") or change.undone_at is not None:
        raise gone()
    if data["tool"] == "update_page":
        await _undo_page(session, principal, data, mark)
        return
    with origin.rule_writes():
        if data["tool"] == "create_page":
            await _undo_page(session, principal, data, mark)
            return
        if data["tool"] in ("create_rows", "update_row"):
            await _undo_rows(session, principal, data)
        else:
            await _undo_words(session, principal, data, is_admin=is_admin)
        await mark(session)
