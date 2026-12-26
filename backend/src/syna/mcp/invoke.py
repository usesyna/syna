"""Calling a tool, apart from the MCP transport.

The MCP server (``syna.mcp.server``) calls a tool with the principal of a token, and
the assistant with the principal of the browser session of the person who asked it.
Both go through :func:`invoke`: the tool is looked up among those the principal may
call, its arguments validated, and it runs in a database session of its own, checked
again before its result leaves (``syna.mcp.authorization``). A refusal of any kind is a
:class:`~syna.mcp.tools.ToolError` with a stable code; nothing is raised.
"""

import dataclasses
import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException, status
from pydantic import ValidationError

from syna.ask.provenance import Provenance, private_projects_of, readable_by_id
from syna.ask.versions import Version
from syna.ask.versions import read as read_versions
from syna.auth.principal import Principal
from syna.auth.token_usage import record_mcp_call
from syna.db import SessionLocal
from syna.errors import LOCK_NOT_AVAILABLE

# The tools, registered when their modules are imported: the knowledge tools of
# ``syna.mcp.tools`` first (every area imports it), then one module per area.
from syna.mcp import agents as _agents  # noqa: F401
from syna.mcp import automations as _automations  # noqa: F401
from syna.mcp import comments as _comments  # noqa: F401
from syna.mcp import content, idempotency, tools
from syna.mcp import conversations as _conversations  # noqa: F401
from syna.mcp import databases as _databases  # noqa: F401
from syna.mcp import favourites as _favourites  # noqa: F401
from syna.mcp import feedback as _feedback  # noqa: F401
from syna.mcp import files as _files  # noqa: F401
from syna.mcp import guides as _guides  # noqa: F401
from syna.mcp import html_pages as _html_pages  # noqa: F401
from syna.mcp import notifications as _notifications  # noqa: F401
from syna.mcp import organisation as _organisation  # noqa: F401
from syna.mcp import pages as _pages  # noqa: F401
from syna.mcp import review as _review  # noqa: F401
from syna.mcp import skills as _skills  # noqa: F401
from syna.mcp import snippets as _snippets  # noqa: F401
from syna.mcp import sources as _sources  # noqa: F401
from syna.mcp import summaries as _summaries  # noqa: F401
from syna.mcp import synced_blocks as _synced_blocks  # noqa: F401
from syna.mcp import whiteboards as _whiteboards  # noqa: F401
from syna.mcp.authorization import Held, Transcripts, note_transcript
from syna.memory import derivations
from syna.memory.content import HELD_MESSAGES
from syna.memory.models import MemoryItem
from syna.messaging.models import Message
from syna.pages import dependencies
from syna.pages import service as pages
from syna.pages.markdown import directive_problems
from syna.pages.models import Page

logger = logging.getLogger(__name__)

# The state Postgres gives the transaction it ends to settle a deadlock.
DEADLOCK = "40P01"
EXCERPT_LENGTH = 280

# (class, primary key) -> the access columns of a content row, as the call loaded it.
type Loaded = dict[tuple[type, Any], dict[str, Any]]


@dataclass(frozen=True, slots=True)
class Invocation:
    """What a call ended with: its outcome, or its refusal, and the content rows it loaded
    or followed (``Authorization.loaded``) as it answered."""

    outcome: tools.Outcome | None
    error: tools.ToolError | None = None
    loaded: Loaded = field(default_factory=dict)
    # (class, primary key) of the content rows the outcome shows without loading them
    # (search hits, the conversations of messages found), read again by the call's checks,
    # with where they were when read when the tool noted it.
    shown: Loaded = field(default_factory=dict)
    # For the assistant: the private projects of every workspace of the person, read before
    # anything else the call read and again after it; what it read in them was read while
    # they were private (a project private at either read counts).
    private_projects: frozenset[Any] = frozenset()
    # The rows the outcome was computed from without showing them (the rows of a total, a
    # calculation, a relation or a rollup), with where they were when it was computed.
    computed: Loaded = field(default_factory=dict)

    inherited: Provenance = field(default_factory=Provenance)

    # The messages in the transcripts whose text the outcome gives, as it gives it.
    transcripts: Transcripts = field(default_factory=dict)
    excerpts: dict[uuid.UUID, str] = field(default_factory=dict)
    excerpt_inputs: dict[uuid.UUID, set[uuid.UUID]] = field(default_factory=dict)
    # For the assistant: the version of the memory items, and of the mirrors of the pages,
    # whose text the outcome gives, read with it. The others are not known.
    versions: dict[uuid.UUID, Version] = field(default_factory=dict)
    # The agent guides ``after`` read, only with the outcome of the tool itself: a refusal,
    # or the receipt of a room's write that failed after, leaves without them.
    guides: tuple[content.Guide, ...] = ()

    @property
    def code(self) -> str | None:
        return self.error.code if self.error is not None else None


def _tool_error(code: str, message: str, params: dict[str, Any] | None = None) -> tools.ToolError:
    error = tools.ToolError(code, message)
    error.params = params or {}
    return error


_GENERIC_CODES = {
    status.HTTP_400_BAD_REQUEST: "request.invalid",
    status.HTTP_403_FORBIDDEN: "permission.denied",
    status.HTTP_409_CONFLICT: "request.conflict",
    status.HTTP_422_UNPROCESSABLE_CONTENT: "request.invalid",
    status.HTTP_429_TOO_MANY_REQUESTS: "request.throttled",
}


def _from_http_error(exc: HTTPException, spec: tools.ToolSpec) -> tools.ToolError:
    """A refusal of a service as a tool error: its code when it has one, one by status otherwise."""
    code = getattr(exc, "code", None)
    if code is None:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            code = f"{spec.target}.not_found"
        else:
            code = _GENERIC_CODES.get(exc.status_code, "request.failed")
    return _tool_error(code, str(exc.detail), getattr(exc, "params", None))


def _invalid_arguments(exc: ValidationError, spec: tools.ToolSpec) -> tools.ToolError:
    errors = [
        {"loc": ".".join(str(part) for part in error["loc"]), "message": error["msg"]}
        for error in exc.errors()
    ]
    summary = "; ".join(f"{error['loc'] or 'arguments'}: {error['message']}" for error in errors)
    # The parameters of the tool, for an unknown one among them: a nested one is located by
    # its path already, and the tool's parameters would not fix it.
    if any(error["type"] == "extra_forbidden" and len(error["loc"]) == 1 for error in exc.errors()):
        allowed = ", ".join(spec.input_schema().get("properties", {})) or "none"
        summary += f"; allowed: {allowed}"
    return _tool_error(
        "request.invalid", f"The arguments are not valid ({summary})", {"errors": errors}
    )


# The names the id of what a tool works on goes by, whichever the tool gives it. A row is a
# page, and so is a database.
_SAME_ID = (
    frozenset({"id", "page_id", "row_id"}),
    frozenset({"id", "page_id", "database_id"}),
    frozenset({"id", "whiteboard_id"}),
    frozenset({"id", "conversation_id", "channel_id"}),
    frozenset({"id", "message_id"}),
    frozenset({"id", "thread_id"}),
    frozenset({"id", "project_id"}),
    frozenset({"id", "source_id"}),
    frozenset({"id", "automation_id", "rule_id"}),
    frozenset({"id", "item_id", "memory_id", "memory_item_id"}),
)
_ID_OF_TARGET = {
    "page": "page_id",
    "database": "database_id",
    "database_row": "row_id",
    "source": "source_id",
    "automation_rule": "automation_id",
    "memory_item": "item_id",
}


def _own_names(spec: tools.ToolSpec, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
    """``arguments`` with the id of what the tool works on under the name the tool gives it,
    when the caller used another of its usual names. Only for a tool that requires that one
    id, or takes it as ``id``, and never for a name the tool uses for something else."""
    fields = spec.arguments.model_fields
    if "id" in fields:
        own, names = "id", {_ID_OF_TARGET.get(spec.target, "id")}
    else:
        required = [key for key, field in fields.items() if field.is_required()]
        ids = [key for key in required if key.endswith("_id")]
        if len(ids) != 1:
            return arguments
        own, names = ids[0], {ids[0]}
    if own in arguments:
        return arguments
    others = {name for group in _SAME_ID if names & group for name in group if names != {"id"}}
    given = [key for key in arguments if key in others and key not in fields]
    if len(given) != 1:
        return arguments
    return {own if key == given[0] else key: value for key, value in arguments.items()}


def _writing_problems(args: Any) -> list[str]:
    """What the Markdown of a call meant and the page does not show, one line each."""
    written = [("", getattr(args, "markdown", None))]
    rows = getattr(args, "rows", None)
    if isinstance(rows, list):
        written += [
            (f"row {index}, ", getattr(row, "body", None)) for index, row in enumerate(rows, 1)
        ]
    return [
        f"{where}{problem}"
        for where, text in written
        if isinstance(text, str) and ":::" in text
        for problem in directive_problems(text)
    ]


def _with_problems(outcome: tools.Outcome, problems: list[str]) -> tools.Outcome:
    if not problems:
        return outcome
    return dataclasses.replace(
        outcome,
        data={**outcome.data, "warnings": problems},
        text=f"{outcome.text}\nSaved, but some of the Markdown does not show as meant; fix it "
        "with another write:\n" + "\n".join(f"- {problem}" for problem in problems),
    )


def _found_in(row: Any, snippet: str | None) -> Held:
    """The messages in a transcript a search showed. The index may be older than the item: only
    what the item still says is known to come from the messages it has now."""
    if not isinstance(row, MemoryItem) or snippet is None:
        return None
    if " ".join(snippet.split()) not in " ".join(row.body.split()):
        return None
    return row.meta.get(HELD_MESSAGES)


def _shown(call: tools.Call) -> frozenset[tuple[type, Any]]:
    """The rows read again by id before the result left: content it shows unloaded."""
    shown: set[tuple[type, Any]] = set()
    for query, rows, _ in call.authorization.rechecks:
        [*columns] = query.column_descriptions
        if len(columns) != 1 or columns[0]["name"] != "id" or columns[0]["entity"] is None:
            continue
        shown.update((columns[0]["entity"], (row[0],)) for row in rows)
    return frozenset(shown)


async def _refusal_unless_revoked(call: tools.Call, refusal: tools.ToolError) -> tools.ToolError:
    """A refusal may quote what is stored (a property's name): it leaves, like a result, only
    while the call is still allowed what it started with, the content it loaded included."""
    if refusal.code.startswith("auth."):
        return refusal
    try:
        await tools.still_authorized(call, rolled_back=True)
    except tools.ToolError as exc:
        await call.session.rollback()
        return exc
    except HTTPException as exc:
        await call.session.rollback()
        return _from_http_error(exc, tools.TOOLS[call.tool])
    return refusal


async def invoke(
    principal: Principal,
    actor: tools.Actor,
    name: str,
    arguments: Mapping[str, Any] | None,
    *,
    client_name: str | None = None,
    before: Callable[[tools.Call], Awaitable[None]] | None = None,
    after: Callable[[tools.Call, tools.Outcome], Awaitable[Sequence[content.Guide]]] | None = None,
) -> Invocation:
    """Call the tool ``name`` with ``arguments`` as ``principal``, for ``actor``.

    ``client_name`` is the name the MCP client gives itself; the assistant calls as
    ``tools.ASSISTANT_CLIENT_NAME``, an agent by its name. ``before`` runs in the call,
    right before the tool:
    the rows it loads are checked again with the call's final check (under its locks for
    a write), and a ``ToolError`` it raises refuses the call. ``after`` runs in the call,
    right after the tool and before its final check: the agent guides it returns leave
    only with the tool's outcome (:attr:`Invocation.guides`)."""
    spec = next((s for s in tools.available(principal) if s.name == name), None)
    if spec is None:
        return Invocation(
            None,
            _tool_error(
                "tool.not_found",
                f"No tool named {name!r} is available to this token: list the tools again.",
            ),
        )
    key: str | None = None
    try:
        if spec.replay is not None and principal.token_id is not None:
            key, arguments = idempotency.take_key(arguments)
        args = spec.arguments.model_validate(_own_names(spec, arguments or {}))
    except ValidationError as exc:
        return Invocation(None, _invalid_arguments(exc, spec))
    if getattr(args, "dry_run", False):
        # A preview writes nothing: its key stays free for the write that follows it.
        key = None
    if isinstance(actor, tools.AgentActor):
        client_name = actor.name
    elif isinstance(actor, tools.AssistantActor):
        client_name = tools.ASSISTANT_CLIENT_NAME
    outcome: tools.Outcome | None = None
    error: tools.ToolError | None = None
    private: frozenset[Any] = frozenset()
    snapshot = isinstance(actor, tools.AssistantActor) and not spec.writes
    excerpts = {}
    excerpt_inputs = {}
    versions: dict[uuid.UUID, Version] = {}
    transcripts: Transcripts = {}
    inherited = Provenance()
    tool_reads: Loaded | None = None
    replayed: tools.Outcome | None = None
    guides: tuple[content.Guide, ...] = ()
    async with SessionLocal() as session:
        if snapshot:
            await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        call = tools.Call(session, principal, client_name, spec.name, actor, idempotency_key=key)
        if spec.writes:
            session.info[pages.AgentRevision] = tools.agent_revision(call)
        try:
            await tools.start(call)
            if isinstance(actor, tools.AssistantActor):
                private = frozenset(await session.scalars(private_projects_of(principal.user_id)))
            if before is not None:
                await before(call)
            if spec.name == "recent_changes":
                # Release the connection before the feed opens its own snapshot.
                # The final authorization check starts a new transaction after it closes.
                await session.rollback()
            if key is not None:
                replayed = await idempotency.claim(call)
            outcome = replayed or await spec.handler(call, args)
            if spec.writes:
                outcome = _with_problems(outcome, _writing_problems(args))
            if after is not None:
                guides = tuple(await after(call, outcome))
            if snapshot:
                # Resolving lineage also loads rows that were never shown in the result.
                tool_reads = dict(call.authorization.loaded)
                transcripts = dict(call.authorization.transcripts)
                # Read the lineage in the same snapshot as the tool's text. Withdrawing
                # a region can leave its host readable and consume its dependency.
                cited_keys = tool_reads.keys() | _shown(call) | call.authorization.seen.keys()
                ids = {key[0] for _, key in cited_keys | call.authorization.depends.keys()}
                inputs = await dependencies.inherited_inputs(
                    session, ids, inherited, by_target=excerpt_inputs
                )
                inputs.update(key[0] for cls, key in call.authorization.depends if cls is Message)
                current = await readable_by_id(session, principal, inputs | ids, in_trash=True)
                if not inputs <= current.keys():
                    raise tools.ToolError(
                        "content.source_unavailable", "A source is no longer available"
                    )
                for (cls, (row_id,)), seen in call.authorization.seen.items():
                    if cls is MemoryItem:
                        held = _found_in(current.get(row_id), seen.get("snippet"))
                        note_transcript(transcripts, row_id, held)
                # What was made from a transcript earlier may tell messages it no longer has.
                for item_id in inputs | {key[1] for key in inherited.sources}:
                    if isinstance(current.get(item_id), MemoryItem):
                        note_transcript(transcripts, item_id, None)
                # Capture citations in the snapshot that supplied their dependencies.
                cited = {key[0] for _, key in cited_keys}
                for row in current.values():
                    if row.id in cited and isinstance(row, MemoryItem):
                        excerpts[row.id] = " ".join((row.summary or row.body or "").split())[
                            :EXCERPT_LENGTH
                        ]
                page_ids = [i for i in cited if isinstance(current.get(i), Page)]
                if page_ids:
                    for page_id, text in await session.execute(
                        pages.visible_pages(principal)
                        .with_only_columns(Page.id, Page.content_text)
                        .where(Page.id.in_(page_ids))
                    ):
                        excerpts[page_id] = " ".join(text.split())[:EXCERPT_LENGTH]
                # The feed was read before this snapshot.
                if spec.name != "recent_changes":
                    mirrors = await derivations.mirror_ids(session, page_ids)
                    # Of a search hit only the words shown were read: maybe a summary's.
                    versions = await read_versions(
                        session,
                        {
                            row.id: ()
                            if (MemoryItem, (row.id,)) in tool_reads
                            else [row.summary or ""]
                            for row in current.values()
                            if row.id in cited and isinstance(row, MemoryItem)
                        }
                        | dict.fromkeys(mirrors.values(), ()),
                    )
                inherited.add(*current.values())
                # Recheck authorization in a fresh transaction before releasing the text.
                await session.commit()
            # Whatever the tool is (a read, a write, a dry run of one), what it returns
            # leaves only if the call is still allowed it now; a write under its locks.
            await tools.still_authorized(call, writes=spec.writes)
        except tools.ToolError as exc:
            await session.rollback()
            outcome, error = None, await _refusal_unless_revoked(call, exc)
        except HTTPException as exc:
            await session.rollback()
            outcome, error = None, await _refusal_unless_revoked(call, _from_http_error(exc, spec))
        except Exception as exc:
            await session.rollback()
            outcome = None
            if getattr(getattr(exc, "orig", None), "sqlstate", None) in (
                DEADLOCK,
                LOCK_NOT_AVAILABLE,
            ):
                # The database ended the statement on lock contention. The caller can retry.
                error = _tool_error(
                    "server.busy",
                    "Another change ran at the same time: nothing was written, try again.",
                )
            else:
                logger.exception("MCP tool %s failed", spec.name)
                error = _tool_error(
                    "server.error", "Something went wrong on the server; try again later."
                )
        if isinstance(actor, tools.AssistantActor):
            # Read again once the call has read what it read: a project made private while
            # it ran counts as private, whichever of the two reads saw it so.
            private |= frozenset(await session.scalars(private_projects_of(principal.user_id)))
        if error is not None:
            # The guides were read for an outcome that does not leave.
            guides = ()
        if error is not None and call.committed:
            # A room committed the change with its audit entry: it happened, whatever
            # failed after. The answer says so by id and version, nothing else.
            outcome, error = call.committed[-1], None
        if key is not None and outcome is not None and replayed is None:
            await idempotency.record(session, call, outcome)
        loaded = tool_reads if tool_reads is not None else dict(call.authorization.loaded)
        shown: Loaded = {}
        if error is None:
            shown = {key: {} for key in _shown(call)} | call.authorization.seen
        computed = dict(call.authorization.depends)
        await session.commit()
    if principal.token_id is not None:
        record_mcp_call(principal.token_id, client_name)
    return Invocation(
        outcome,
        error,
        loaded,
        shown,
        computed=computed,
        private_projects=private,
        inherited=inherited,
        transcripts=transcripts,
        excerpts=excerpts,
        excerpt_inputs=excerpt_inputs,
        versions=versions,
        guides=guides,
    )
