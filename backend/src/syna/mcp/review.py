"""The review inbox tools of the MCP server: the facts that wait for a person to approve them.

Each tool does what the memory API lets the same token do, through ``syna.memory`` and its
checks: the inbox is that of ``GET /memory/review`` (the facts of the projects the token's
person edits, within the token's limits), and approving or rejecting needs a read-write
token and the editor role in the fact's project. A project decides with its
``fact_review_mode`` whether facts wait for review at all (``queue``) or are saved approved
(``auto``): only a fact that waits can be decided here, so nothing already approved or
rejected by a person is overturned. An approval through MCP never verifies: ``verified``
stays false, since only a person at a browser confirms a fact.
"""

from pydantic import Field

from syna import permissions
from syna.mcp.tools import (
    Arguments,
    Call,
    Id,
    Names,
    Outcome,
    ToolError,
    _audit_write,
    _item_line,
    _item_summary,
    _lines,
    tool,
)
from syna.memory import access as memory_access
from syna.memory import service as memory
from syna.memory.access import ReferenceState
from syna.memory.content import excerpt
from syna.memory.models import MemoryItem, MemoryKind, ReviewStatus
from syna.memory.router import _page, _review_inbox
from syna.memory.service import ReviewDecision

# --- Reading ---------------------------------------------------------------------


class ListReviewItems(Arguments):
    workspace_id: Id | None = Field(
        default=None, description="Only the facts of this workspace. Omit for all of them."
    )
    project_id: Id | None = Field(default=None, description="Only the facts of this project.")
    limit: int = Field(default=20, ge=1, le=50)
    cursor: str | None = Field(default=None, description="next_cursor of the previous call.")


@tool(
    "list_review_items",
    ListReviewItems,
    target="project",
    description=(
        "List the facts waiting for approval in the projects where you can edit, newest first, "
        "each with its text and the sources it rests on (title, excerpt, whether the source "
        "changed since). Projects with the review mode 'queue' keep the facts agents and "
        "extraction write here until a person or an agent with the editor role approves or "
        "rejects them (approve_fact, reject_fact). A project where you cannot edit has "
        "nothing in this list, and neither does a read-only token."
    ),
)
async def list_review_items(call: Call, args: ListReviewItems) -> Outcome:
    if args.workspace_id is not None:
        await permissions.require_workspace_access(call.session, call.principal, args.workspace_id)
    if args.project_id is not None:
        await permissions.require_project_access(call.session, call.principal, args.project_id)
    inbox, raised_at = _review_inbox(call.principal, args.workspace_id, args.project_id)
    pending = inbox.where(
        MemoryItem.kind == MemoryKind.FACT, MemoryItem.review_status == ReviewStatus.PENDING
    )
    facts, next_cursor = await _page(call.session, pending, raised_at, args.cursor, args.limit)
    evidence = await memory_access.evidence_of(call.session, call.principal, [f.id for f in facts])
    shown = [
        reference.item
        for entries in evidence.values()
        for entry in entries
        if (reference := entry.reference).state is ReferenceState.AVAILABLE and reference.item
    ]
    everything = [*facts, *shown]
    names = await Names.load(
        call.session,
        {item.workspace_id for item in everything},
        {item.project_id for item in everything},
    )
    out, lines = [], []
    for fact in facts:
        sources = []
        for entry in evidence[fact.id]:
            reference = entry.reference
            if reference.state is ReferenceState.AVAILABLE and reference.item is not None:
                sources.append(
                    {
                        **_item_summary(reference.item, names),
                        "excerpt": excerpt(reference.item.body),
                        "changed": entry.changed,
                    }
                )
            else:
                sources.append({"state": reference.state})
        out.append(
            {
                **_item_summary(fact, names),
                "body": fact.body,
                "review_status": fact.review_status,
                "review_revision": fact.review_revision,
                "sources": sources,
            }
        )
        lines.append(
            f"- {_item_line(fact, names)}\n  Review revision: {fact.review_revision}\n  {fact.body}"
            + "".join(
                f"\n  source: {_item_line(entry.reference.item, names)}"
                for entry in evidence[fact.id]
                if entry.reference.state is ReferenceState.AVAILABLE and entry.reference.item
            )
        )
    if next_cursor:
        lines.append(f"More: call list_review_items again with cursor={next_cursor}")
    return Outcome(
        {"items": out, "next_cursor": next_cursor},
        _lines("Facts waiting for review:", lines, "No fact is waiting for review."),
    )


# --- Deciding ----------------------------------------------------------------------


class DecideFact(Arguments):
    id: Id = Field(description="The id of a fact listed by list_review_items.")


class ApproveFact(DecideFact):
    review_revision: str = Field(description="The review_revision of the fact you read.")


async def _decide(
    call: Call, fact_id: Id, decision: ReviewDecision, review_revision: str | None = None
) -> Outcome:
    # Loaded and locked first, as the service does: one that cannot be reached answers
    # like one that does not exist, and a fact that was decided already is left alone.
    fact, _ = await memory_access.get_manageable(call.session, call.principal, fact_id)
    if fact.kind is MemoryKind.FACT and fact.review_status is not ReviewStatus.PENDING:
        raise ToolError(
            "fact.not_pending",
            "This fact is not waiting for review: it was decided already, or its project "
            "saves facts approved.",
        )
    fact = await memory.review_fact(
        call.session, call.principal, fact_id, decision, review_revision=review_revision
    )
    await _audit_write(
        call,
        workspace_id=fact.workspace_id,
        target_type="memory_item",
        target_id=fact.id,
        decision=decision.value,
    )
    names = await Names.load(call.session, [fact.workspace_id], [fact.project_id])
    verb = "Approved" if decision is ReviewDecision.APPROVE else "Rejected"
    return Outcome(
        {"item": {**_item_summary(fact, names), "review_status": fact.review_status}},
        f"{verb} the fact: {_item_line(fact, names)}"
        + (
            " It is not verified: only a person verifies a fact."
            if fact.review_status == "approved"
            else ""
        ),
    )


@tool(
    "approve_fact",
    ApproveFact,
    target="memory_item",
    writes=True,
    description=(
        "Approve a fact that waits for review in a project where you can edit: from then on "
        "search, chat and agents can see it, at its level. Pass the review_revision you read "
        "in list_review_items. Read a changed fact again before approving it. It stays "
        "unverified until a person verifies it in Syna. A fact that was decided already answers "
        "fact.not_pending. Approving a fact written by this token or by another agent "
        "acting for the same person answers fact.self_review."
    ),
)
async def approve_fact(call: Call, args: ApproveFact) -> Outcome:
    return await _decide(call, args.id, ReviewDecision.APPROVE, args.review_revision)


@tool(
    "reject_fact",
    DecideFact,
    target="memory_item",
    writes=True,
    description=(
        "Reject a fact that waits for review in a project where you can edit: it stays out "
        "of search, chat and agents, and out of this list. A fact that was decided already "
        "answers fact.not_pending."
    ),
)
async def reject_fact(call: Call, args: DecideFact) -> Outcome:
    return await _decide(call, args.id, ReviewDecision.REJECT)
