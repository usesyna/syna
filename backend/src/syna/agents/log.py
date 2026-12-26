"""The runs of an agent, for those who may read what it read.

A run tells what it read, wrote and answered only to who reaches every project it worked in
and reads all of it now (``AgentRun.provenance``), what it changed included. An admin of the
workspace who does not is told that it ran, when, how it ended and what it cost; anyone else
is not told of it at all.

When something is deleted for good, or a message expires, the runs that read it, answered it
or wrote it lose their texts.
"""

import itertools
import uuid
from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any, Literal

from fastapi import status
from sqlalchemy import and_, exists, false, func, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.agents import writing
from syna.agents.models import Agent, AgentRun, AgentRunChange
from syna.agents.schemas import (
    AgentChangeOut,
    AgentNamed,
    AgentRunDetail,
    AgentRunOut,
    AgentRunPage,
    AgentSource,
    AgentStepOut,
    AgentTarget,
    AgentVerification,
)
from syna.ask.conversations import tool_source
from syna.ask.provenance import (
    LOOKUP_BATCH,
    ContentRow,
    Provenance,
    SourceKind,
    readable_by_id,
    recheck,
    recorded_sources_readable,
)
from syna.auth.models import User
from syna.errors import ApiError
from syna.memory import access as memory_access
from syna.memory.models import MemoryItem
from syna.messaging.models import Conversation, Message
from syna.pages import dependencies
from syna.pages.models import Page
from syna.permissions import Principal, Role, WorkspaceAccess
from syna.retention import copies
from syna.storage.models import Attachment
from syna.whiteboards.models import Whiteboard

PAGE_SIZE = 20
MAX_READ = 50

# What the caller may be told of a run: ``all`` of it; its ``outline``, without its texts, when
# messages it read are no longer in the item it read them in; or only that it ran, because
# something it read is out of the caller's reach (``no_access``) or no longer exists (``gone``).
type Seen = Literal["all", "outline", "no_access", "gone"]


def _not_found() -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, "agent_run.not_found", "Run not found")


async def _seen(
    session: AsyncSession, principal: Principal, run: AgentRun, reached: set[uuid.UUID]
) -> Seen:
    if not run.project_ids:
        # It never got to work: there is nothing of it to read.
        return "no_access"
    if not set(run.project_ids) <= reached:
        return "no_access"
    # Where each source was when it was read, and where it is now.
    if not await recorded_sources_readable(session, principal, run.provenance):
        return "no_access"
    held = Provenance.load(run.provenance)
    unread = (await recheck(session, principal, held, in_trash=True)).unreadable
    # Where it wrote right before its worker died is known from its changes alone.
    known = {source.id for source in held.sources.values()}
    others = {
        row_id
        for change in await _changes(session, run.id)
        for row_id in writing.ids_of(change.data)
    } - known
    others -= (await readable_by_id(session, principal, others, in_trash=True)).keys()
    lost = {row_id for _, row_id in unread} | others
    if not lost:
        return "all"
    if await _still_there(session, lost):
        return "no_access"
    # The messages of a conversation change item in the memory as people reply: who reads the
    # conversation reads them wherever they are now.
    moved = {
        row_id: held.sources[kind, row_id].conversation_id
        for kind, row_id in unread
        if kind is SourceKind.ITEM
    }
    conversations = {place for place in moved.values() if place is not None}
    readable = await readable_by_id(session, principal, conversations)
    if await _still_there(session, conversations - readable.keys()):
        return "no_access"
    return "outline" if all(moved.get(row_id) in readable for row_id in lost) else "gone"


async def _still_there(session: AsyncSession, ids: Collection[uuid.UUID]) -> bool:
    """Whether any of these rows still exists, whoever reads it."""
    for batch in itertools.batched(ids, LOOKUP_BATCH):
        for model, there in (
            (MemoryItem, memory_access.shown()),
            (Page, true()),
            (Whiteboard, true()),
            (Conversation, true()),
            (Message, Message.deleted_at.is_(None)),
            (Attachment, Attachment.trashed_at.is_(None)),
        ):
            if await session.scalar(select(exists().where(model.id.in_(batch), there))):
                return True
    return False


async def _changes(session: AsyncSession, run_id: uuid.UUID) -> list[AgentRunChange]:
    found = await session.scalars(
        select(AgentRunChange)
        .where(AgentRunChange.run_id == run_id)
        .order_by(AgentRunChange.position)
        .execution_options(populate_existing=True)
    )
    return list(found)


async def _reached(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> set[uuid.UUID]:
    found = await permissions.list_project_access(session, principal, workspace_id=workspace_id)
    return {access.project_id for access in found}


def _reads(seen: Seen) -> bool:
    return seen in ("all", "outline")


def _out(run: AgentRun, *, seen: Seen, admin: bool) -> dict[str, Any]:
    restricted = not _reads(seen) and bool(run.project_ids)
    return {
        "id": run.id,
        "agent_id": run.agent_id,
        "status": run.status,
        "trigger": run.trigger,
        "reason": run.reason,
        "restricted": restricted,
        "restricted_because": seen if restricted else None,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "actions": run.actions,
        "cost_usd": run.cost_usd if admin else None,
        "model": run.model,
        "unverified": len((run.verification or {}).get("unverified") or ()) if seen == "all" else 0,
    }


async def list_runs(
    session: AsyncSession,
    principal: Principal,
    agent: Agent,
    access: WorkspaceAccess,
    *,
    before: datetime | None = None,
    limit: int = PAGE_SIZE,
) -> AgentRunPage:
    """The runs the caller may know of, the latest first."""
    admin = access.role.at_least(Role.ADMIN)
    reached = await _reached(session, principal, agent.workspace_id)
    shown: list[AgentRunOut] = []
    while len(shown) <= limit:
        stmt = select(AgentRun).where(AgentRun.agent_id == agent.id)
        if before is not None:
            stmt = stmt.where(AgentRun.created_at < before)
        batch = list(
            await session.scalars(
                stmt.order_by(AgentRun.created_at.desc())
                .limit(limit + 1)
                .execution_options(populate_existing=True)
            )
        )
        for run in batch:
            seen = await _seen(session, principal, run, reached)
            if _reads(seen) or admin:
                shown.append(AgentRunOut(**_out(run, seen=seen, admin=admin)))
        if len(batch) <= limit:
            break
        before = batch[-1].created_at
    return AgentRunPage(runs=shown[:limit], has_more=len(shown) > limit)


async def find(
    session: AsyncSession, principal: Principal, run_id: uuid.UUID
) -> tuple[AgentRun, Seen, bool]:
    """``(run, what is told of it, administers it)``; 404 for who may not know of it."""
    run = await session.get(AgentRun, run_id, populate_existing=True)
    access = (
        await permissions.get_workspace_access(session, principal, run.workspace_id)
        if run
        else None
    )
    if run is None or access is None:
        raise _not_found()
    admin = access.role.at_least(Role.ADMIN)
    reached = await _reached(session, principal, run.workspace_id)
    seen = await _seen(session, principal, run, reached)
    if not (_reads(seen) or admin):
        raise _not_found()
    return run, seen, admin


def _target(row: ContentRow | None, kind: str, row_id: uuid.UUID) -> AgentTarget | None:
    if row is None:
        return None
    shown = tool_source(row)
    return AgentTarget(
        kind=kind,
        id=row_id,
        title=shown.title,
        page_id=shown.page_id or shown.whiteboard_id,
        conversation_id=shown.conversation_id,
    )


async def detail(
    session: AsyncSession, principal: Principal, run: AgentRun, *, seen: Seen, admin: bool
) -> AgentRunDetail:
    base = _out(run, seen=seen, admin=admin)
    if not _reads(seen):
        return AgentRunDetail(**base)
    texts = seen == "all"
    read_ids = [uuid.UUID(entry["id"]) for entry in run.provenance]
    source = run.source
    started = [
        uuid.UUID(value)
        for value in (*(source.get("ids") or ())[:1], source.get("conversation_id"))
        if value
    ]
    made = await _changes(session, run.id)
    wanted = {
        *read_ids[:MAX_READ],
        *started,
        *(uuid.UUID(entry["id"]) for entry in run.sources),
        *(row_id for change in made for row_id in writing.ids_of(change.data)),
    }
    rows = await readable_by_id(session, principal, wanted, in_trash=True)
    editable = {
        access.project_id
        for access in await permissions.list_project_access(
            session, principal, workspace_id=run.workspace_id
        )
        if access.role.at_least(Role.EDITOR)
    }
    changes = []
    for entry in made:
        change = entry.data
        ids = writing.ids_of(change)
        found = rows.get(ids[0]) if ids else None
        proposed = bool(change.get("proposal_id"))
        words = change["tool"] in ("post_message", writing.REPLY_TOOL)
        lost = entry.undone_at is not None or change.get("forgotten")
        may = admin if words else getattr(found, "project_id", None) in editable
        changes.append(
            AgentChangeOut(
                index=entry.position,
                tool=change["tool"],
                proposed=proposed,
                target=_target(found, change["kind"], ids[0]) if ids else None,
                count=len(ids) or 1,
                can_undo=bool(may and found is not None and not proposed and not lost)
                and principal.token_id is None,
                undone_at=entry.undone_at,
            )
        )
    asker = await session.get(User, run.asked_by_id) if run.asked_by_id else None
    agent = await session.get_one(Agent, run.agent_id)
    kinds = {uuid.UUID(entry["id"]): entry["kind"] for entry in run.provenance}
    return AgentRunDetail(
        **base,
        asked_by=AgentNamed(id=asker.id, name=asker.name) if asker else None,
        started_from=_target(rows.get(started[0]), source.get("kind", "conversation"), started[0])
        if started
        else None,
        answer=run.answer if texts else None,
        sources=[
            AgentSource(number=entry["number"], **target.model_dump())
            for entry in (run.sources if texts else ())
            if (
                target := _target(
                    rows.get(uuid.UUID(entry["id"])), entry["kind"], uuid.UUID(entry["id"])
                )
            )
        ],
        read=[
            target
            for row_id in read_ids[:MAX_READ]
            if row_id in rows
            and kinds[row_id] not in ("message", "attachment")
            and (target := _target(rows[row_id], kinds[row_id], row_id))
        ],
        read_total=len(read_ids),
        steps=[
            AgentStepOut(tool=step["tool"], label=step["label"], outcome=step["outcome"])
            for step in run.steps
        ],
        changes=changes,
        verification=AgentVerification.model_validate(run.verification)
        if run.verification and texts
        else None,
        conversation_id=run.conversation_id if agent.sponsor_id == principal.user_id else None,
    )


async def undo(session: AsyncSession, principal: Principal, run_id: uuid.UUID, index: int) -> None:
    """Undo one change of a run with the caller's own access; commits."""
    permissions.ensure_browser_session(principal)
    run, seen, admin = await find(session, principal, run_id)
    change = await session.scalar(
        select(AgentRunChange).where(
            AgentRunChange.run_id == run_id, AgentRunChange.position == index
        )
    )
    if not _reads(seen) or change is None:
        raise _not_found()
    if run.status == "running":
        raise ApiError(
            status.HTTP_409_CONFLICT, "agent_run.running", "Stop the run before undoing it"
        )

    async def mark(undoing: AsyncSession) -> None:
        marked = await undoing.scalar(
            update(AgentRunChange)
            .where(AgentRunChange.id == change.id, AgentRunChange.undone_at.is_(None))
            .values(undone_at=func.now())
            .returning(AgentRunChange.id)
            .execution_options(synchronize_session=False)
        )
        if marked is None:
            raise writing.gone()
        # What came from its sources is no longer there to be withdrawn with them.
        await dependencies.set_aside(
            undoing, [uuid.UUID(value) for value in change.data.get("dependencies", ())]
        )
        await events.emit(
            undoing,
            "agent.undo",
            workspace_id=run.workspace_id,
            target_type="agent",
            target_id=run.agent_id,
            metadata={"run_id": run.id, "tool": change.data["tool"]},
        )

    await writing.undo(session, principal, change, is_admin=admin, mark=mark)
    await session.commit()


# --- Purges -----------------------------------------------------------------------------------


async def forget(
    session: AsyncSession, ids: Sequence[str], workspace_id: uuid.UUID | None = None
) -> None:
    """Drop the texts of the runs that read something deleted for good, that answered it, a
    message of ``workspace_id``, or that wrote it. A legal hold keeps a copy."""
    for batch in itertools.batched(ids, 200):
        await _forget(session, batch, workspace_id)


async def _forget(
    session: AsyncSession, ids: Sequence[str], workspace_id: uuid.UUID | None
) -> None:
    changed = or_(
        *(AgentRunChange.data.contains({"id": item_id}) for item_id in ids),
        *(AgentRunChange.data.contains({"rows": [{"id": item_id}]}) for item_id in ids),
    )
    answered = and_(
        AgentRun.workspace_id == workspace_id, AgentRun.source["message_id"].astext.in_(ids)
    )
    runs = list(
        await session.scalars(
            select(AgentRun)
            .where(
                or_(
                    *(AgentRun.provenance.contains([{"id": item_id}]) for item_id in ids),
                    AgentRun.id.in_(select(AgentRunChange.run_id).where(changed)),
                    answered if workspace_id is not None else false(),
                )
            )
            .order_by(AgentRun.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if not runs:
        return
    for workspace, held in itertools.groupby(
        sorted(runs, key=lambda run: run.workspace_id), key=lambda run: run.workspace_id
    ):
        run_ids = [run.id for run in held]
        await copies.keep(
            session,
            workspace,
            (AgentRun, AgentRun.id.in_(run_ids)),
            (AgentRunChange, AgentRunChange.run_id.in_(run_ids)),
        )
    for run in runs:
        run.answer = None
        run.verification = None
        run.sources = []
    changes = await session.scalars(
        select(AgentRunChange)
        .where(changed)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    for change in changes:
        # What it was before goes too: the change can no longer be undone.
        change.data = {
            **{key: value for key, value in change.data.items() if key not in _TEXTS},
            **(
                {"rows": [{"id": row["id"]} for row in change.data["rows"]]}
                if "rows" in change.data
                else {}
            ),
            "forgotten": True,
        }
    await session.flush()


# What a change keeps of the content it changed.
_TEXTS = ("title", "title_left", "state")


async def _on_purge(session: AsyncSession, event: events.Event) -> None:
    ids = {str(value) for value in event.payload.get("page_ids") or ()}
    ids |= {str(value) for value in event.payload.get("whiteboard_ids") or ()}
    if event.target_id:
        ids.add(str(event.target_id))
    ids |= {str(value) for value in event.payload.get("source_ids") or ()}
    await forget(session, sorted(ids), event.workspace_id)


events.subscribe(
    _on_purge,
    actions=[
        "memory_item.purge",
        "page.purge",
        "whiteboard.purge",
        "message.delete",
        "message.expunge",
    ],
)
