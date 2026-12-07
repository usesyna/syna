"""The summary tools of the MCP server: what a page or a fact was derived from, and asking
for a redo.

An agent that writes a summary (a page) links it to the items it was written from; Ask and
the search then show those sources to whoever reads them, and flag the summary as possibly
stale when a source changes after it was written. An agent may also flag a page or a fact
as needing a redo: a signal for people and other agents, never a verification. Only a person
at a browser confirms a summary (``POST /pages/{page_id}/summary/confirm``), and nothing
here changes who can read either side of a link.
"""

import uuid

from pydantic import Field

from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    Names,
    Outcome,
    ToolError,
    _audit_write,
    _shown_summaries,
    _summary_data,
    _summary_lines,
    tool,
)
from syna.memory import access as memory_access
from syna.memory import derivations
from syna.memory import service as memory
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import service as pages
from syna.permissions import Role

_ONE_TARGET = "Give page_id or fact_id, never both."


class SummaryTarget(Arguments):
    page_id: Id | None = Field(default=None, description=f"The page. {_ONE_TARGET}")
    fact_id: Id | None = Field(default=None, description=f"The fact. {_ONE_TARGET}")


class SetDerivedFrom(SummaryTarget):
    source_ids: list[Id] = Field(
        max_length=derivations.MAX_SOURCES,
        description="Every item the page or the fact was written from: memory item ids (from "
        "search), or page ids. Replaces the sources you can read; an empty list removes them.",
    )


class FlagNeedsRedo(SummaryTarget):
    note: str | None = Field(
        default=None,
        max_length=derivations.MAX_NOTE_LENGTH,
        description="What is wrong or out of date, for whoever rewrites it.",
    )


async def _page_mirror(call: Call, page_id: uuid.UUID) -> MemoryItem:
    found = await pages.get_page(call.session, call.principal, page_id, Role.EDITOR, in_trash=False)
    mirror = await derivations.page_mirror(call.session, found.page.id)
    # Checked again once the lock is held: a change of access made while it waited is seen.
    await pages.get_page(call.session, call.principal, page_id, Role.EDITOR, in_trash=False)
    if mirror is None:
        raise ToolError(
            "page.not_indexed", "This page is not in the memory yet: try again in a minute."
        )
    return mirror


async def _fact(call: Call, fact_id: uuid.UUID) -> MemoryItem:
    item, _ = await memory_access.get_manageable(call.session, call.principal, fact_id)
    if item.kind is not MemoryKind.FACT:
        raise ToolError("request.invalid", "That item is not a fact: pass a page as page_id.")
    return item


async def _outcome(call: Call, mirror: MemoryItem, verb: str, target: str) -> Outcome:
    signals = (await _shown_summaries(call, [mirror.id])).get(mirror.id)
    names = await Names.load(call.session, [mirror.workspace_id])
    lines = [f"{verb}: {target}", *_summary_lines(signals, names)]
    return Outcome({"id": target, **_summary_data(signals, names)}, "\n".join(lines))


@tool(
    "set_derived_from",
    SetDerivedFrom,
    target="page",
    writes=True,
    description=(
        "Say which items a page you wrote summarises (a summary, notes of a meeting, a digest), "
        "or correct the evidence of a fact: Ask and the search then show readers the original "
        "next to it, Ask prefers the original when both are found, and the summary is flagged "
        "as possibly stale when a source changes after it was written. Sources must be "
        "readable by you and in the page's workspace; a fact's must be in its project, of no "
        "other audience and at or below its level. Rewriting it later takes the sources as "
        "they are then."
    ),
)
async def set_derived_from(call: Call, args: SetDerivedFrom) -> Outcome:
    if (args.page_id is None) == (args.fact_id is None):
        raise ToolError("request.invalid", _ONE_TARGET)
    mirrors = await derivations.mirror_ids(call.session, args.source_ids)
    sources = [mirrors.get(source, source) for source in args.source_ids]
    if args.page_id is not None:
        item = await _page_mirror(call, args.page_id)
        await derivations.set_sources(call.session, call.principal, item, sources, agent=True)
        target_type, target, what = "page", args.page_id, "the page"
    else:
        assert args.fact_id is not None
        item = await _fact(call, args.fact_id)
        await memory.set_evidence(call.session, call.principal, item, sources)
        target_type, target, what = "memory_item", args.fact_id, "the fact"
    await _audit_write(
        call, workspace_id=item.workspace_id, target_type=target_type, target_id=target
    )
    return await _outcome(call, item, f"Set the sources of {what}", str(target))


@tool(
    "flag_needs_redo",
    FlagNeedsRedo,
    target="memory_item",
    writes=True,
    description=(
        "Flag a page or a fact you can edit as needing a redo: it contradicts its source, a "
        "count is wrong, it is out of date. Every reader sees the flag, and Ask cites it as "
        "unverified and possibly outdated, until it is rewritten or a person confirms it. A "
        "signal only: it never verifies nor approves anything. Flagging again replaces the note."
    ),
)
async def flag_needs_redo(call: Call, args: FlagNeedsRedo) -> Outcome:
    if (args.page_id is None) == (args.fact_id is None):
        raise ToolError("request.invalid", _ONE_TARGET)
    if args.page_id is not None:
        item = await _page_mirror(call, args.page_id)
        target_type, target = "page", args.page_id
    else:
        assert args.fact_id is not None
        item = await _fact(call, args.fact_id)
        target_type, target = "memory_item", args.fact_id
    derivations.request_redo(item, call.principal, args.note, agent=True)
    await call.session.flush()
    await _audit_write(
        call, workspace_id=item.workspace_id, target_type=target_type, target_id=target
    )
    return await _outcome(call, item, "Flagged as needing a redo", str(target))
