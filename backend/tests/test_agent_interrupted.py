"""A run whose sources change while it works: messages only move, or access is really lost."""

from collections.abc import Awaitable, Callable

import pytest

from syna.agents import runner

from .agents_support import call, run_detail, runs_of
from .conftest import World
from .messaging import add_member, create_channel, post
from .search_support import run_jobs
from .test_ask_agent import ScriptedAgent
from .test_messaging_memory import mirror_now
from .test_pages import create as create_page
from .test_workspace_agents import agent, model, replies, talkative  # noqa: F401

SINCE = "2020-01-01T00:00:00Z"


def meanwhile(monkeypatch: pytest.MonkeyPatch, act: Callable[[], Awaitable[None]]) -> None:
    """Do something right after the run read what is recent."""
    original = runner.AgentWork._use

    async def use(self, tool, allowed):
        result = await original(self, tool, allowed)
        if tool.name == "recent_changes":
            await act()
        return result

    monkeypatch.setattr(runner.AgentWork, "_use", use)


async def asked_in(world: World, model: ScriptedAgent, channel: dict) -> tuple[dict, dict]:  # noqa: F811
    created = await talkative(world, world.owner, channel)
    asked = await post(
        world.owner, channel, f"[[user:{created['user_id']}]] when is the falcon count?"
    )
    await mirror_now(channel)
    model.script = [
        call("read_thread", message_id=asked["id"]),
        call("recent_changes", since=SINCE),
        "Somebody asked when the falcon count is [2].",
    ]
    return created, asked


@pytest.mark.parametrize("how", ["reply", "message"])
async def test_new_messages_do_not_stop_the_run_that_read_the_day(
    monkeypatch: pytest.MonkeyPatch,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    how: str,
) -> None:
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created, asked = await asked_in(world, model, channel)

    async def write() -> None:
        thread = {"thread_root_id": asked["id"]} if how == "reply" else {}
        await post(world.viewer, channel, "On Monday, I think", **thread)
        await mirror_now(channel)

    meanwhile(monkeypatch, write)
    await run_jobs()
    [run] = await runs_of(world.owner, created)
    assert (run["status"], run["reason"]) == ("succeeded", None), run
    said = [reply["body"] for reply in await replies(world.owner, asked)]
    assert "when the falcon count is" in said[-1], said
    detail = await run_detail(world.owner, run)
    assert detail["restricted"] is False


async def test_the_reply_stays_when_it_moves_what_it_was_written_from(
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    _, asked = await asked_in(world, model, channel)
    await run_jobs()
    [reply] = await replies(world.owner, asked)
    assert "when the falcon count is" in reply["body"], reply
    await mirror_now(channel)
    [reply] = await replies(world.owner, asked)
    assert "when the falcon count is" in reply["body"], reply


@pytest.mark.parametrize(
    "how",
    [
        "removed from the channel",
        "channel made private",
        "channel raised",
        "message deleted",
        "message edited",
        "page made private",
        "page raised",
        "page trashed",
        "page deleted",
    ],
)
async def test_a_source_that_is_lost_stops_the_run(
    monkeypatch: pytest.MonkeyPatch,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    how: str,
) -> None:
    closed = how == "removed from the channel"
    channel = await create_channel(
        world.owner, world.general, "birds", level_rank=0, is_private=closed
    )
    if closed:
        assert (await add_member(world.owner, channel, world.admin)).is_success
    page = await create_page(world.owner, world.general, "Falcon", level_rank=0)
    # It works with the access of the admin; the owner asks.
    created = await talkative(world, world.admin, channel)
    asked = await post(world.owner, channel, f"[[user:{created['user_id']}]] what is new?")
    await mirror_now(channel)
    owner = world.owner.client
    reached = []

    async def lose() -> None:
        place, message = f"/conversations/{channel['id']}", f"/messages/{asked['id']}"
        match how:
            case "removed from the channel":
                done = await owner.delete(f"{place}/members/{world.admin.id}")
            case "channel made private":
                done = await owner.patch(place, json={"is_private": True})
            case "channel raised":
                done = await owner.patch(place, json={"level_rank": 20})
            case "message deleted":
                done = await owner.delete(message)
            case "message edited":
                done = await owner.patch(message, json={"body": "Never mind"})
            case "page made private":
                done = await owner.put(
                    f"/pages/{page['id']}/privacy", json={"mode": "self", "confirm": True}
                )
            case "page raised":
                done = await owner.put(f"/pages/{page['id']}/level", json={"level_rank": 20})
            case _:
                done = await owner.delete(f"/pages/{page['id']}")
                if how == "page deleted":
                    assert done.is_success, done.text
                    done = await owner.post(f"/pages/{page['id']}/purge")
        assert done.is_success, done.text
        await mirror_now(channel)
        reached.append(how)

    meanwhile(monkeypatch, lose)
    model.script = [call("recent_changes", since=SINCE), "Much is new [1]."]
    await run_jobs()
    assert reached == [how]
    [run] = await runs_of(world.owner, created)
    assert (run["status"], run["reason"]) == ("stopped", "access_changed"), run
    # The model was not called again with what it may no longer read.
    assert len(model.requests) == 1
