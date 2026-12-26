"""What the log of an agent says of a run once what it read moved or is gone."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.agents import runner
from syna.agents.models import AgentRun
from syna.agents.said import hold_messages
from syna.ask.provenance import Provenance
from syna.memory.models import MemoryItem

from .agents_support import call, create_agent, run_detail, run_now, runs_of
from .conftest import Api, World
from .mcp_support import connect, ok
from .messaging import create_channel, post
from .search_support import run_jobs
from .test_ask_agent import ScriptedAgent
from .test_messaging_memory import mirror_now
from .test_pages import create as create_page
from .test_workspace_agents import agent, falcon, model, talkative  # noqa: F401

SINCE = "2020-01-01T00:00:00Z"


async def _limited_mention(
    monkeypatch: pytest.MonkeyPatch,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    channel: dict,
) -> dict:
    """The owner mentions their agent, which reads what is recent and is out of budget."""
    created = await talkative(world, world.owner, channel)

    def spent(body: dict) -> tuple:
        # The next call costs more than what is left.
        monkeypatch.setattr(runner, "price_of", lambda _: (Decimal(10**6), Decimal(10**6)))
        return "", [("recent_changes", {"since": SINCE})]

    asked = await post(world.owner, channel, f"[[user:{created['user_id']}]] what is new?")
    # The message is in the memory, with those of its day nobody replied to.
    await mirror_now(channel)
    model.script = [call("read_thread", message_id=asked["id"]), spent]
    await run_jobs()
    return created


async def test_who_asked_in_a_channel_sees_the_run_after_the_reply(
    monkeypatch: pytest.MonkeyPatch,
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created = await _limited_mention(monkeypatch, world, model, channel)
    [run] = await runs_of(world.owner, created)
    assert (run["status"], run["reason"], run["restricted"]) == ("limited", "budget", False), run
    # Its reply moves the message from the item of the day to the one of its thread.
    await mirror_now(channel)
    [run] = await runs_of(world.owner, created)
    assert run["restricted"] is False, run
    detail = await run_detail(world.owner, run)
    assert [step["tool"] for step in detail["steps"]] == ["read_thread", "recent_changes"]
    assert detail["restricted_because"] is None
    assert detail["started_from"]["title"] == "birds"


async def test_messages_that_moved_are_hidden_from_who_cannot_open_the_channel(
    monkeypatch: pytest.MonkeyPatch,
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created = await _limited_mention(monkeypatch, world, model, channel)
    await mirror_now(channel)
    assert [run["restricted"] for run in await runs_of(world.viewer, created)] == [False]
    raised = await world.owner.client.patch(
        f"/conversations/{channel['id']}", json={"level_rank": 30}
    )
    assert raised.is_success, raised.text
    [run] = await runs_of(world.owner, created)
    assert run["restricted"] is False
    [run] = await runs_of(world.admin, created)
    assert (run["restricted"], run["restricted_because"]) == (True, "no_access")
    assert await runs_of(world.viewer, created) == []


async def test_the_log_keeps_the_answer_until_a_message_it_read_is_deleted(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created = await talkative(world, world.owner, channel)
    said = await post(world.owner, channel, "The nest is on the south tower.")
    await mirror_now(channel)
    model.script = [call("recent_changes", since=SINCE), "It is on the south tower [1]."]
    run = await run_now(world.owner, created)
    await post(world.viewer, channel, "Thank you", thread_root_id=said["id"])
    await mirror_now(channel)
    shown = await run_detail(world.owner, run)
    assert (shown["restricted"], shown["answer"]) == (False, "It is on the south tower [1].")
    assert [source["title"] for source in shown["sources"]] == ["birds"]
    assert (await world.owner.client.delete(f"/messages/{said['id']}")).is_success
    shown = await run_detail(world.owner, run)
    assert (shown["restricted_because"], shown["answer"]) == ("gone", None)
    stored = await db.get_one(AgentRun, uuid.UUID(run["id"]), populate_existing=True)
    assert (stored.answer, stored.sources) == (None, [])


async def test_a_run_holds_only_the_messages_it_read(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    """Of a day, not those that were in a thread already."""
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created = await talkative(world, world.owner, channel)
    elsewhere = await post(world.owner, channel, "Lunch is at noon.")
    await post(world.viewer, channel, "Thank you", thread_root_id=elsewhere["id"])
    said = await post(world.owner, channel, "The nest is on the south tower.")
    await mirror_now(channel)
    [day] = await db.scalars(select(MemoryItem).where(MemoryItem.external_id.like("day:%")))
    model.script = [call("get_memory_item", id=str(day.id)), "It is on the south tower [1]."]
    run = await run_now(world.owner, created)
    stored = await db.get_one(AgentRun, uuid.UUID(run["id"]), populate_existing=True)
    held = {entry["id"] for entry in stored.provenance if entry["kind"] == "message"}
    assert held == {said["id"]}
    for message, answer in ((elsewhere, "It is on the south tower [1]."), (said, None)):
        assert (await world.owner.client.delete(f"/messages/{message['id']}")).is_success
        assert (await run_detail(world.owner, run))["answer"] == answer


async def test_a_run_holds_a_message_that_left_what_it_read_meanwhile(
    db: AsyncSession, world: World
) -> None:
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    earlier = await post(world.owner, channel, "Long gone.")
    said = await post(world.owner, channel, "The nest is on the south tower.")
    await post(world.owner, channel, "Lunch is at noon.")
    await mirror_now(channel)
    item = await db.scalar(select(MemoryItem).where(MemoryItem.external_id.like("day:%")))
    assert item is not None
    began_at = datetime.now(UTC)
    for message in (earlier, said):
        await post(world.viewer, channel, "Thank you", thread_root_id=message["id"])
        await mirror_now(channel)
    await db.refresh(item)
    # It left before the run began.
    held = item.meta["held_messages"]
    assert held["left"].keys() == {earlier["id"], said["id"]}
    held["left"][earlier["id"]] = (began_at - timedelta(minutes=5)).isoformat()
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == item.id)
        .values(meta={**item.meta, "held_messages": held})
    )
    provenance, read_at = Provenance(), {}
    provenance.add(item)
    await hold_messages(db, world.owner.principal, provenance, [], read_at, began_at)
    assert uuid.UUID(said["id"]) in read_at
    assert (len(read_at), uuid.UUID(earlier["id"]) in read_at) == (2, False)


async def test_a_source_that_is_gone_is_not_called_closed(
    api: Api,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
) -> None:
    budget = await create_page(world.owner, world.general, "Budget", level_rank=10)
    created = await create_agent(world.owner, world)
    model.script = [
        call("get_page", id=falcon["id"]),
        call("get_page", id=budget["id"]),
        "It nests on the north tower [1].",
    ]
    run = await run_now(world.owner, created)
    assert (await world.owner.client.delete(f"/pages/{falcon['id']}")).is_success
    assert (await run_detail(world.owner, run))["restricted"] is False
    assert (await world.owner.client.post(f"/pages/{falcon['id']}/purge")).is_success
    shown = await run_detail(world.owner, run)
    assert (shown["restricted"], shown["restricted_because"]) == (True, "gone")
    assert (shown["answer"], shown["steps"], shown["changes"]) == (None, [], [])
    assert await runs_of(world.editor, created) == []
    _, token = await api.token(world.owner)
    async with connect(token["token"]) as reader:
        assert "no longer exists" in (await ok(reader, "get_agent_run", id=run["id"])).text

    # When something else it read is closed to them, that is what is said.
    raised = await world.owner.client.put(f"/pages/{budget['id']}/level", json={"level_rank": 30})
    assert raised.is_success, raised.text
    [shown] = await runs_of(world.admin, created)
    assert (shown["restricted"], shown["restricted_because"]) == (True, "no_access")
