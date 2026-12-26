"""The second somebody leaves a group, or a day ends, while something of theirs is going on:
nothing of what the group opened comes out any more. The job that works out ends never runs
here where it says so: a job that stands still closes."""

import asyncio
import dataclasses
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import llm, realtime
from syna.agents.models import AgentRun
from syna.auth.models import PersonalAccessToken
from syna.db import SessionLocal
from syna.mcp import tools
from syna.memory.models import MemoryItem
from syna.pages import realtime as pages_realtime
from syna.search import service as search

from .agents_support import call as calls
from .agents_support import run_detail, runs_of
from .ask_support import FakeChat, ask, install_models
from .automation_support import create_rule, install_model, only_defaults, run_due
from .conftest import Actor, Api, Streams, World
from .mcp_support import call, connect, ok
from .messaging import create_channel, post
from .search_support import note, run_jobs
from .test_access import reach
from .test_agent_interrupted import SINCE, meanwhile
from .test_ask_agent import ScriptedAgent
from .test_exports import build, download, request
from .test_groups import change, groups_of, new_group, opens, person
from .test_pages import create as create_page
from .test_pages_realtime import Collaborator, Server, server  # noqa: F401
from .test_workspace_agents import agent, model, talkative  # noqa: F401

SECRET = "The falcon nests at gate 4471."
Lose = Callable[[], Awaitable[None]]


async def _group(world: World, member: Actor, role: str = "viewer") -> dict:
    group = await new_group(world, "Falconers", member)
    return await change(world, group, projects=[opens(world.secret, role)])


@pytest.fixture(params=["left", "ended"])
async def lose(request: pytest.FixtureRequest, world: World) -> tuple[str, Lose]:
    """Take the editor out of their group, or have their last day in it pass."""

    async def left() -> None:
        [group] = await groups_of(world, world.owner)
        await change(world, group, people=[])

    async def ended() -> None:
        from syna.workspaces.models import GroupMember, ProjectMember

        past = datetime.now(UTC) - timedelta(seconds=1)
        async with SessionLocal() as session:
            await session.execute(update(GroupMember).values(ends_at=past))
            await session.execute(
                update(ProjectMember)
                .where(ProjectMember.project_id == uuid.UUID(world.secret))
                .values(valid_until=past)
            )
            await session.commit()

    return request.param, left if request.param == "left" else ended


async def _until_tomorrow(world: World, how: str) -> None:
    """The end has to be there before it comes."""
    if how == "ended":
        [group] = await groups_of(world, world.owner)
        day = (datetime.now(UTC) + timedelta(days=2)).date().isoformat()
        await change(world, group, people=[person(world.editor, ends_on=day)])


async def test_an_answer_that_is_being_written_says_nothing_of_it(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, world: World, lose: tuple[str, Lose]
) -> None:
    fake: FakeChat = install_models(monkeypatch)
    how, act = lose
    await _group(world, world.editor)
    await _until_tomorrow(world, how)
    await note(db, world.owner, world.secret, "Falcon", SECRET, level_rank=0)
    await run_jobs()
    turn = await ask(world.editor.client, "where does the falcon nest?", workspace_id=world.acme)
    assert turn["sources"], turn
    fake.requests.clear()
    original, done = search.retrieve, []

    async def retrieve(*args, **kwargs):
        passages = await original(*args, **kwargs)
        if not done:
            done.append(True)
            await act()
        return passages

    monkeypatch.setattr(search, "retrieve", retrieve)
    turn = await ask(world.editor.client, "where does the falcon nest?", workspace_id=world.acme)
    assert done
    assert "4471" not in str(turn)
    assert not any("4471" in str(sent) for sent in fake.requests)
    # Nor the answer of before, opened again.
    kept = await world.editor.client.get("/ask/conversations", params={"workspace_id": world.acme})
    for conversation in kept.json()["items"]:
        again = await world.editor.client.get(f"/ask/conversations/{conversation['id']}")
        assert "4471" not in again.text


async def test_the_run_of_an_agent_they_asked_for_stops(
    monkeypatch: pytest.MonkeyPatch,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    lose: tuple[str, Lose],
) -> None:
    how, act = lose
    await _group(world, world.editor)
    await _until_tomorrow(world, how)
    page = await create_page(world.owner, world.secret, "Falcon 4471", level_rank=0)
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created = await talkative(
        world, world.owner, channel, read_project_ids=[world.general, world.secret]
    )
    model.script = [
        calls("recent_changes", since=SINCE),
        calls("get_page", id=page["id"]),
        "It is Falcon 4471 [1].",
    ]
    credentials = []

    async def token() -> uuid.UUID | None:
        async with SessionLocal() as session:
            return await session.scalar(
                select(PersonalAccessToken.id)
                .join(AgentRun, AgentRun.token_id == PersonalAccessToken.id)
                .where(AgentRun.status == "running")
            )

    async def act_and_look() -> None:
        credentials.append(await token())
        await act()
        credentials.append(await token())

    meanwhile(monkeypatch, act_and_look)
    asked = await post(world.editor, channel, f"[[user:{created['user_id']}]] the falcon?")
    await run_jobs()
    [run] = await runs_of(world.owner, created)
    assert (run["status"], run["reason"]) == ("stopped", "access_changed"), run
    assert credentials[0] is not None
    if how == "left":
        # Taken back in the change itself, not at the next step of the run.
        assert credentials[1] is None
    thread = await world.editor.client.get(f"/messages/{asked['id']}/thread")
    assert "4471" not in thread.text
    assert "4471" not in str((await run_detail(world.owner, run))["answer"])


async def test_the_credential_of_a_run_lasts_no_longer_than_who_asked(
    monkeypatch: pytest.MonkeyPatch,
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    from syna.workspaces.models import ProjectMember

    await _group(world, world.editor)
    await _until_tomorrow(world, "ended")
    soon = datetime.now(UTC) + timedelta(seconds=20)
    async with SessionLocal() as session:
        await session.execute(
            update(ProjectMember)
            .where(ProjectMember.project_id == uuid.UUID(world.secret))
            .values(valid_until=soon)
        )
        await session.commit()
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created = await talkative(
        world, world.owner, channel, read_project_ids=[world.general, world.secret]
    )
    model.script = [calls("recent_changes", since=SINCE), "Nothing [1]."]
    lasts = []

    async def look() -> None:
        async with SessionLocal() as session:
            lasts.append(
                await session.scalar(
                    select(PersonalAccessToken.expires_at).join(
                        AgentRun, AgentRun.token_id == PersonalAccessToken.id
                    )
                )
            )
            # As it was given, for the check after the test.
            from syna.workspaces import access

            await access.settle(session, uuid.UUID(world.acme), [world.editor.id], reason="group")
            await session.commit()

    meanwhile(monkeypatch, look)
    await post(world.editor, channel, f"[[user:{created['user_id']}]] anything?")
    await run_jobs()
    assert lasts == [soon]


async def test_a_call_of_a_connected_client_answers_nothing(
    api: Api, monkeypatch: pytest.MonkeyPatch, world: World, lose: tuple[str, Lose]
) -> None:
    how, act = lose
    await _group(world, world.editor)
    await _until_tomorrow(world, how)
    page = await create_page(world.owner, world.secret, "Falcon 4471", level_rank=0)
    _, created = await api.token(world.editor)
    spec = tools.TOOLS["get_page"]

    async def then_lost(context, args):
        outcome = await spec.handler(context, args)
        await act()
        return outcome

    async with connect(created["token"]) as client:
        assert "4471" in (await ok(client, "get_page", id=page["id"])).dump()
        monkeypatch.setitem(tools.TOOLS, "get_page", dataclasses.replace(spec, handler=then_lost))
        late = await call(client, "get_page", id=page["id"])
        assert late.is_error
        assert "4471" not in late.dump()
        monkeypatch.setitem(tools.TOOLS, "get_page", spec)
        assert (await call(client, "get_page", id=page["id"])).is_error
        assert "4471" not in (await call(client, "search", query="falcon")).dump()


async def test_an_open_page_closes(
    world: World,
    server: Server,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    lose: tuple[str, Lose],
) -> None:
    how, act = lose
    await _group(world, world.editor, "editor")
    await _until_tomorrow(world, how)
    if how == "left":
        # Without the periodic check: the change itself closes it.
        monkeypatch.setattr(pages_realtime, "ACCESS_RECHECK_SECONDS", 3600)
    page = await create_page(world.owner, world.secret, "Falcon")
    editor = await Collaborator.join(server, world.editor, page)
    owner = await Collaborator.join(server, world.owner, page)
    await editor.synced.wait()
    await owner.synced.wait()
    await act()
    assert await asyncio.wait_for(editor.closed(), 10) == 4403
    await owner.type("After")
    assert "After" not in editor.text
    await owner.leave()


async def test_an_open_websocket_hears_nothing_more_of_the_project(
    streams: Streams, db: AsyncSession, world: World, lose: tuple[str, Lose]
) -> None:
    how, act = lose
    await _group(world, world.editor)
    await _until_tomorrow(world, how)
    stream = await streams.connect(world.editor)
    project = realtime.to_project(uuid.UUID(world.acme), uuid.UUID(world.secret), 0)

    async def publish(name: str, recipients: realtime.Recipients) -> None:
        await realtime.publish(db, name, {}, recipients)
        await db.commit()

    await publish("test.before", project)
    await stream.expect("test.before")
    await act()
    if how == "left":
        # The sidebar and what is on the screen are read again at once.
        assert (await stream.expect("access.changed"))["data"] == {"workspace_id": world.acme}
    await publish("test.after", project)
    await publish("test.end", realtime.to_workspace(uuid.UUID(world.acme)))
    seen = []
    while not seen or seen[-1] != "test.end":
        seen.append((await stream.next())["type"])
    assert "test.after" not in seen


async def test_an_export_that_was_built_is_no_longer_downloaded(
    world: World, lose: tuple[str, Lose]
) -> None:
    how, act = lose
    await _group(world, world.editor, "admin")
    await _until_tomorrow(world, how)
    await create_page(world.owner, world.secret, "Falcon", level_rank=0)
    export = await build(await request(world.editor, world.acme, project_id=world.secret))
    await download(world.editor, export)
    await act()
    refused = await world.editor.client.get(f"/exports/{export['id']}/download")
    assert refused.status_code in (403, 404, 409)
    assert world.secret not in await reach(world, world.editor)


@pytest.mark.parametrize("answering", [False, True])
async def test_a_rule_of_theirs_writes_nothing_more_there(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    world: World,
    lose: tuple[str, Lose],
    answering: bool,
) -> None:
    """Before it runs, and while the model writes what the rule asked for."""
    fake = install_model(monkeypatch)
    how, act = lose
    await only_defaults(world.acme)
    await _group(world, world.editor, "editor")
    await _until_tomorrow(world, how)
    rule = await create_rule(
        world.editor,
        world.acme,
        name="Summaries",
        project_id=world.secret,
        trigger={"type": "memory_item", "debounce_seconds": 0},
        action={"type": "summarise", "min_chars": 10},
    )
    if answering:
        original = llm.complete

        async def complete(*args, **kwargs):
            completion = await original(*args, **kwargs)
            await act()
            return completion

        monkeypatch.setattr(llm, "complete", complete)
    else:
        await act()
    item = await note(db, world.owner, world.secret, "Falcon", SECRET * 9, level_rank=0)
    await run_due()
    assert len(fake.bodies) == int(answering)
    async with SessionLocal() as session:
        assert (await session.get_one(MemoryItem, item.id)).summary is None
    kept = await world.owner.client.get(f"/automation-rules/{rule['id']}")
    if not answering:
        assert kept.json()["pause_code"] == "owner_lost_access"
