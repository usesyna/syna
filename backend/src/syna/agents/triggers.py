"""What starts an agent: the schedule, an event, a mention, or a person by hand.

The subscribers run inside the transaction of the change (``syna.events``) and only queue a
run. One run of an agent goes on at a time (``uq_agent_runs_running``); the others wait. The
runs of a schedule or an event are one while they wait, however many changes started them.

Loops
-----
An agent never starts from what an agent or a rule wrote: writes of agents and of rules are
made inside ``automations.origin.rule_writes``; a change made with a token has it in the
event; and a page or a row whose last change was made by an agent says so itself, also when
the change reaches the subscriber later from another process. A mention counts only when a
person at the browser wrote it. Whatever gets through is held by the rates below.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs
from syna.agents import credential
from syna.agents.models import Agent, AgentRun
from syna.agents.runner import TIME_LIMIT, _close, _say, unavailable
from syna.agents.schemas import AgentSchedule
from syna.automations.gradual import large_import
from syna.automations.origin import imported_echo, written_by_rule
from syna.comments.models import Comment
from syna.memory.models import MemoryItem
from syna.messaging import messages
from syna.messaging import mirror as conversations
from syna.messaging.models import AuthorKind, Conversation, Message
from syna.messaging.references import mentioned_users
from syna.pages.models import Page

logger = logging.getLogger(__name__)

RUN_TASK = "agents.run"
# Runs that may wait for an agent, and how many may start in an hour.
MAX_WAITING = 10
RUNS_PER_HOUR = 12
WORKSPACE_RUNS_PER_HOUR = 60
# Mentions of one person in ten minutes.
ASKS_PER_PERSON = 6
ASKS_WINDOW = timedelta(minutes=10)
# Runs going on at the same time on the server: the worker has other work to do.
MAX_RUNNING = 2
BUSY_DELAY = timedelta(seconds=20)
# A page someone is writing changes many times: the run waits for them.
EVENT_DELAY = timedelta(minutes=2)
MAX_EVENT_IDS = 20
STALE = timedelta(seconds=TIME_LIMIT + 300)

_WAITING = ("queued", "running")


async def _enqueue(session: AsyncSession, run_id: uuid.UUID, delay: timedelta | None) -> None:
    await jobs.enqueue(
        session, RUN_TASK, idempotency_key=f"agents.run:{run_id}", delay=delay, run_id=run_id
    )


async def _over_rate(
    session: AsyncSession,
    agent: Agent,
    asked_by_id: uuid.UUID | None,
    *,
    mention: bool,
    starting: bool = False,
) -> bool:
    """Whether one more run is above a rate: counting those accepted when it is queued, which
    refuses most of them early, and those started when it starts (``starting``), which is
    what holds: two accepted at the same time do not see each other."""
    at = AgentRun.started_at if starting else AgentRun.created_at
    hour = func.now() - timedelta(hours=1)

    async def reached(most: int, *where: ColumnElement[bool]) -> bool:
        counted = select(func.count()).select_from(AgentRun)
        found = await session.scalar(
            counted.where(*where, AgentRun.reason.is_distinct_from("rate"))
        )
        return (found or 0) >= most

    if await reached(RUNS_PER_HOUR, AgentRun.agent_id == agent.id, at > hour):
        return True
    if await reached(
        WORKSPACE_RUNS_PER_HOUR, AgentRun.workspace_id == agent.workspace_id, at > hour
    ):
        return True
    if mention and await reached(
        ASKS_PER_PERSON,
        AgentRun.asked_by_id == asked_by_id,
        AgentRun.trigger == "mention",
        at > func.now() - ASKS_WINDOW,
    ):
        return True
    if starting:
        return False
    return await reached(MAX_WAITING, AgentRun.agent_id == agent.id, AgentRun.status == "queued")


async def queue(
    session: AsyncSession,
    agent: Agent,
    trigger: str,
    *,
    source: dict[str, Any] | None = None,
    asked_by_id: uuid.UUID | None = None,
    delay: timedelta | None = None,
) -> AgentRun | None:
    """A run of the agent, waiting for its turn; the caller commits. None when one that
    waits covers it already. Past a rate the run is kept as ``limited`` and never starts."""
    await session.refresh(agent, with_for_update=True)
    alone = trigger in ("schedule", "event")
    if alone:
        waiting = await session.scalar(
            select(AgentRun)
            .where(
                AgentRun.agent_id == agent.id,
                AgentRun.status == "queued",
                AgentRun.trigger == trigger,
            )
            .order_by(AgentRun.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if waiting is not None:
            if source and waiting.source.get("what") == source["what"]:
                ids = list(dict.fromkeys([*waiting.source["ids"], *source["ids"]]))
                waiting.source = {**waiting.source, "ids": ids[:MAX_EVENT_IDS]}
            return None
    run = AgentRun(
        workspace_id=agent.workspace_id,
        agent_id=agent.id,
        trigger=trigger,
        source=source or {},
        asked_by_id=asked_by_id,
        status="queued",
    )
    if await _over_rate(session, agent, asked_by_id, mention=trigger == "mention"):
        latest = await session.scalar(
            select(AgentRun.reason)
            .where(AgentRun.agent_id == agent.id)
            .order_by(AgentRun.created_at.desc())
            .limit(1)
        )
        if alone and latest == "rate":
            # Said once: a burst of changes must not fill the log.
            return None
        run.status, run.reason, run.finished_at = "limited", "rate", datetime.now(UTC)
    session.add(run)
    await session.flush()
    if run.status == "queued" or trigger == "mention":
        # A mention past the rate is still told so, by the job.
        await _enqueue(session, run.id, delay)
    return run


async def claim(session: AsyncSession, run_id: uuid.UUID) -> uuid.UUID | None:
    """Start a waiting run, when its agent is free and the server has room; commits."""
    agent_id = await session.scalar(select(AgentRun.agent_id).where(AgentRun.id == run_id))
    if agent_id is None:
        return None
    agent = await session.get_one(Agent, agent_id, with_for_update=True, populate_existing=True)
    run = await session.get_one(AgentRun, run_id, with_for_update=True, populate_existing=True)
    if run.status == "limited" and run.reason == "rate" and run.trigger == "mention":
        session.expunge_all()
        await session.rollback()
        await _say(run, agent, "rate")
        return None
    if run.status != "queued":
        return None
    if not agent.enabled:
        run.status, run.reason, run.finished_at = "stopped", "stopped", datetime.now(UTC)
        await session.commit()
        return None
    # One place counts the runs of the server at a time.
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtext("agents.claim"))))
    if await session.scalar(
        select(exists().where(AgentRun.agent_id == agent_id, AgentRun.status == "running"))
    ):
        # The run that goes on starts the next one when it ends.
        return None
    mention = run.trigger == "mention"
    if await _over_rate(session, agent, run.asked_by_id, mention=mention, starting=True):
        run.status, run.reason, run.finished_at = "limited", "rate", datetime.now(UTC)
        await session.commit()
        if mention:
            session.expunge_all()
            await _say(run, agent, "rate")
        return None
    running = await session.scalar(
        select(func.count()).select_from(AgentRun).where(AgentRun.status == "running")
    )
    if (running or 0) >= MAX_RUNNING:
        await _enqueue(session, run_id, BUSY_DELAY)
        await session.commit()
        return None
    run.status, run.started_at = "running", datetime.now(UTC)
    await session.commit()
    return run.id


async def start_next(agent_id: uuid.UUID) -> None:
    """Have the oldest run that waits for the agent start."""
    from syna.db import SessionLocal

    async with SessionLocal() as session:
        waiting = await session.scalar(
            select(AgentRun.id)
            .where(AgentRun.agent_id == agent_id, AgentRun.status == "queued")
            .order_by(AgentRun.created_at)
            .limit(1)
        )
        if waiting is not None:
            await _enqueue(session, waiting, None)
            await session.commit()


async def stop(session: AsyncSession, run_ids: list[uuid.UUID], reason: str = "stopped") -> None:
    """Stop these runs at once, those that wait and those going on; the caller commits."""
    if not run_ids:
        return
    await session.execute(
        update(AgentRun)
        .where(AgentRun.id.in_(run_ids), AgentRun.status.in_(_WAITING))
        .values(status="stopped", reason=reason, finished_at=func.now())
        .execution_options(synchronize_session=False)
    )
    await credential.revoke(session, run_ids)


async def stop_agent(session: AsyncSession, agent_id: uuid.UUID, reason: str = "stopped") -> None:
    ids = await session.scalars(
        select(AgentRun.id).where(AgentRun.agent_id == agent_id, AgentRun.status.in_(_WAITING))
    )
    await stop(session, list(ids), reason)


# --- The schedule -----------------------------------------------------------------------------


async def queue_due(session: AsyncSession) -> int:
    """Queue the agents whose time has come; the caller commits. A time missed while the
    server was down starts one run."""
    now = datetime.now(UTC)
    due = await session.scalars(
        select(Agent)
        .where(Agent.next_run_at <= now, Agent.enabled)
        .order_by(Agent.next_run_at)
        .limit(200)
        .with_for_update(skip_locked=True)
    )
    count = 0
    for agent in list(due):
        if agent.schedule is None:
            agent.next_run_at = None
            continue
        agent.next_run_at = AgentSchedule.model_validate(agent.schedule).next_after(now)
        await session.flush()
        if await unavailable(session, agent) is None:
            await queue(session, agent, "schedule")
            count += 1
    return count


async def sweep(session: AsyncSession) -> int:
    """Close the runs whose worker is gone, and start again those that lost their job."""
    now = datetime.now(UTC)
    stale = list(
        await session.scalars(
            select(AgentRun.id).where(
                AgentRun.status == "running", AgentRun.started_at < now - STALE
            )
        )
    )
    for run_id in stale:
        await _close(session, run_id, "failed", "interrupted")
    waiting = await session.scalars(
        select(AgentRun.id)
        .where(AgentRun.status == "queued", AgentRun.created_at < now - timedelta(minutes=5))
        .order_by(AgentRun.created_at)
        .limit(200)
    )
    waiting = list(waiting)
    for run_id in waiting:
        await _enqueue(session, run_id, None)
    return len(stale) + len(waiting)


# --- Events -----------------------------------------------------------------------------------


_NOBODY = "agents_nobody_listens"


async def _listening(session: AsyncSession, workspace_id: uuid.UUID, *kinds: str) -> list[Agent]:
    # That there is none holds for the transaction: an import makes thousands of rows in one.
    transaction = session.sync_session.get_transaction()
    known, nobody = session.info.get(_NOBODY, (None, frozenset()))
    if known is not transaction:
        nobody = frozenset()
    if (workspace_id, kinds) in nobody:
        return []
    agents = list(
        await session.scalars(
            select(Agent)
            .where(
                Agent.workspace_id == workspace_id,
                Agent.enabled,
                Agent.event["type"].astext.in_(kinds),
            )
            .order_by(Agent.id)
        )
    )
    if not agents:
        transaction = session.sync_session.get_transaction()
        session.info[_NOBODY] = (transaction, nobody | {(workspace_id, kinds)})
    return agents


def _by_a_person(event: events.Event) -> bool:
    return (
        not written_by_rule()
        and event.actor_token_id is None
        and event.workspace_id is not None
        and event.target_id is not None
    )


async def _people_wrote(session: AsyncSession, page_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    """The pages or rows whose last change is not an agent's."""
    found = set(
        await session.scalars(
            select(Page.id).where(Page.id.in_(page_ids), Page.updated_by_agent.is_(None))
        )
    )
    return [page_id for page_id in page_ids if page_id in found]


async def on_page(session: AsyncSession, event: events.Event) -> None:
    if not _by_a_person(event) or not event.payload.get("text_changed", True):
        return
    assert event.workspace_id is not None
    assert event.target_id is not None
    agents = [
        agent
        for agent in await _listening(session, event.workspace_id, "page_changed")
        if agent.event and agent.event["page_id"] == event.target_id
    ]
    if not agents or not await _people_wrote(session, [uuid.UUID(event.target_id)]):
        return
    source = {"kind": "page", "ids": [event.target_id], "what": "page was changed"}
    for agent in agents:
        await queue(session, agent, "event", source=source, delay=EVENT_DELAY)


async def on_row(session: AsyncSession, event: events.Event) -> None:
    if not _by_a_person(event):
        return
    assert event.workspace_id is not None
    payload = event.payload
    created = event.action == "database_row.create"
    agents = [
        agent
        for agent in await _listening(session, event.workspace_id, "row_created", "row_changed")
        if agent.event
        and agent.event["database_id"] == str(payload["database_id"])
        and (agent.event["type"] == "row_created") == created
    ]
    if not agents:
        return
    row_ids = [uuid.UUID(str(row)) for row in payload.get("row_ids", [event.target_id])]
    row_ids = await _people_wrote(session, row_ids)
    for agent in agents:
        assert agent.event is not None
        wanted = agent.event.get("property")
        ids = [
            str(row_id)
            for row_id in row_ids
            if wanted is None
            or wanted in payload.get("next_values", {}).get(str(row_id), payload.get("values", {}))
        ]
        if ids:
            what = "row was added" if created else "row was changed"
            source = {"kind": "page", "ids": ids[:MAX_EVENT_IDS], "what": what}
            await queue(session, agent, "event", source=source, delay=EVENT_DELAY)


async def on_item(session: AsyncSession, event: events.Event) -> None:
    metadata = event.metadata
    if (
        not _by_a_person(event)
        # Pages and rows have their own event; messages, answers and rules are not news.
        or metadata.get("kind") in ("page", "message", "conversation")
        or metadata.get("source_type") in ("automation", "mcp", "ask", conversations.SOURCE_TYPE)
        or conversations.writing_no_news()
        # Hundreds of old files are not news either.
        or large_import() is not None
    ):
        return
    assert event.workspace_id is not None
    assert event.target_id is not None
    agents = [
        agent
        for agent in await _listening(session, event.workspace_id, "item_added")
        if agent.event and agent.event["project_id"] == str(metadata.get("project_id"))
    ]
    if not agents:
        return
    item = await session.get(MemoryItem, uuid.UUID(event.target_id))
    if item is None or await imported_echo(session, item):
        # What a rule wrote in a connected source, imported back.
        return
    source = {
        "kind": "memory_item",
        "ids": [event.target_id],
        "what": "item was added to the memory",
    }
    for agent in agents:
        await queue(session, agent, "event", source=source, delay=EVENT_DELAY)


events.subscribe(on_page, actions=["page.change_content"])
events.subscribe(
    on_row, actions=["database_row.create", "database_row.update", "database_row.bulk_update"]
)
events.subscribe(on_item, actions=["memory_item.create"])


# --- Mentions ---------------------------------------------------------------------------------


async def _mentioned(
    session: AsyncSession, workspace_id: uuid.UUID, user_ids: set[uuid.UUID]
) -> list[Agent]:
    if not user_ids:
        return []
    return list(
        await session.scalars(
            select(Agent)
            .where(
                Agent.workspace_id == workspace_id,
                Agent.user_id.in_(user_ids),
                Agent.enabled,
                Agent.on_mention,
            )
            .order_by(Agent.id)
        )
    )


async def on_message(session: AsyncSession, event: events.Event) -> None:
    if not event.payload.get("wakes_assistant") or event.target_id is None:
        return
    message = await session.get(Message, uuid.UUID(event.target_id))
    if message is None or message.author_kind is not AuthorKind.PERSON or not message.author_id:
        return
    conversation = await session.get_one(Conversation, message.conversation_id)
    known = await messages.agents_in(session, conversation, mentioned_users(message.mentions))
    for agent in await _mentioned(session, conversation.workspace_id, known):
        await queue(
            session,
            agent,
            "mention",
            source={"message_id": str(message.id), "conversation_id": str(conversation.id)},
            asked_by_id=message.author_id,
        )


async def on_comment(session: AsyncSession, event: events.Event) -> None:
    if not _by_a_person(event):
        return
    comment_id = event.payload.get("comment_id") or event.metadata.get("comment_id")
    comment = await session.get(Comment, uuid.UUID(str(comment_id))) if comment_id else None
    if comment is None or comment.agent is not None or comment.author_id is None:
        return
    assert event.workspace_id is not None
    for agent in await _mentioned(session, event.workspace_id, set(comment.mentioned_user_ids)):
        await queue(
            session,
            agent,
            "mention",
            source={"comment_id": str(comment.id), "thread_id": str(comment.thread_id)},
            asked_by_id=comment.author_id,
        )


events.subscribe(on_message, actions=["message.create"])
events.subscribe(on_comment, actions=["comment_thread.create", "comment.reply"])


# --- The switch -------------------------------------------------------------------------------


async def on_settings(session: AsyncSession, event: events.Event) -> None:
    """Switched off for the server: every run stops with it."""
    if event.metadata.get("changes", {}).get("agents_enabled") is not False:
        return
    ids = await session.scalars(select(AgentRun.id).where(AgentRun.status.in_(_WAITING)))
    await stop(session, list(ids), "switched_off")


events.subscribe(on_settings, actions=["instance.change_settings"])
