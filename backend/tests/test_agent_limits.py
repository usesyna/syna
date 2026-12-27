"""The limits of an agent hold whatever happens at the same time."""

import asyncio
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import get_args

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import llm, permissions
from syna.agents import credential, runner, service, triggers, words, writing
from syna.agents.models import Agent, AgentPersonSpending, AgentRun, AgentSpending
from syna.agents.schemas import AgentCreate, RunReason
from syna.agents.service import spent_this_month
from syna.auth.models import PersonalAccessToken, User
from syna.db import SessionLocal
from syna.mcp import invoke
from syna.pages.models import Page, PageKind

from .agents_support import (
    after,
    call,
    create_agent,
    queue_run,
    run_detail,
    run_jobs,
    run_now,
    setup,
)
from .conftest import Actor, World
from .database_support import create_database, get_row
from .messaging import create_channel, post
from .test_agent_writes import text_now
from .test_ask_agent import ScriptedAgent, agent  # noqa: F401
from .test_database_dependencies import _chain, _day, _plan
from .test_workspace_agents import (  # noqa: F401
    _has,
    falcon,
    model,
    notes,
    replies,
    talkative,
)


async def working(session: AsyncSession, world: World, created: dict, run: dict):
    """A run as its worker holds it, before its first call."""
    await session.execute(
        update(AgentRun).where(AgentRun.id == uuid.UUID(run["id"])).values(status="running")
    )
    await session.commit()
    found = await session.get_one(Agent, uuid.UUID(created["id"]))
    reach = await credential.reach_of(session, found, None)
    session.expunge_all()
    return runner.AgentWork(
        session=session,
        principal=world.owner.principal,
        question="",
        workspace_id=uuid.UUID(world.acme),
        project_id=None,
        conversation_id=uuid.uuid4(),
        conversation_exists=False,
        actor=writing.Actor(found.id, uuid.UUID(run["id"]), found.user_id, "Keeper"),
        reach=reach,
        agent_id=found.id,
        language=found.language,
        run_id=uuid.UUID(run["id"]),
        asked_by_id=None,
        instructions=found.instructions,
        abilities=found.abilities,
        max_actions=found.max_actions,
        slot=found.model,
    )


# --- Money ------------------------------------------------------------------------------------


async def test_a_run_of_last_month_spends_from_the_month_it_calls_in(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
) -> None:
    created = await create_agent(world.owner, world)
    queued = await queue_run(world.owner, created)
    await db.execute(update(AgentRun).values(created_at=datetime.now(UTC) - timedelta(days=40)))
    await db.commit()
    model.script = ["I did nothing [note]"]
    await run_jobs()
    run = await run_detail(world.owner, queued)
    assert Decimal(run["cost_usd"]) > 0, run
    assert await spent_this_month(db, uuid.UUID(created["id"])) == Decimal(run["cost_usd"])


async def test_what_a_call_gives_back_goes_to_the_month_it_was_taken_from(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = await create_agent(world.owner, world)
    run = await queue_run(world.owner, created)
    work = await working(db, world, created, run)
    monkeypatch.setattr(runner, "this_month", lambda: date(2026, 12, 1))
    reserved = await work._reserve([llm.Message("user", "hello")], "", [], 100)
    monkeypatch.setattr(runner, "this_month", lambda: date(2027, 1, 1))
    await work._settle(reserved, llm.Completion("hi", "chat-model", 10, 1, "end"))
    spent = dict((await db.execute(select(AgentSpending.month, AgentSpending.cost_usd))).all())
    assert list(spent) == [date(2026, 12, 1)]
    assert 0 < spent[date(2026, 12, 1)] < reserved.amount


async def test_two_calls_never_take_the_same_money(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    created = await create_agent(world.owner, world)
    run = await queue_run(world.owner, created)
    async with SessionLocal() as other:
        works = [
            await working(db, world, created, run),
            await working(other, world, created, run),
        ]
        ask = [llm.Message("user", "hello")]
        first = await works[0]._reserve(ask, "", [], 1000)
        await db.execute(update(Agent).values(monthly_budget_usd=first.amount * Decimal("2.5")))
        await db.commit()
        taken = await asyncio.gather(
            *(work._reserve(ask, "", [], 1000) for work in works), return_exceptions=True
        )
    [refused] = [found for found in taken if isinstance(found, runner.Halt)]
    assert (refused.status, refused.reason) == ("limited", "budget")
    assert await spent_this_month(db, uuid.UUID(created["id"])) == first.amount * 2


async def test_a_stopped_run_takes_nothing_more(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    created = await create_agent(world.owner, world)
    run = await queue_run(world.owner, created)
    work = await working(db, world, created, run)
    await db.execute(update(AgentRun).values(status="stopped"))
    await db.commit()
    with pytest.raises(runner.Halt) as stopped:
        await work._reserve([llm.Message("user", "hello")], "", [], 1000)
    assert stopped.value.status is None
    assert await spent_this_month(db, uuid.UUID(created["id"])) == 0


def test_the_most_a_request_can_be_counts_every_byte_and_what_is_around_it() -> None:
    crowd = "\U0001f9ed" * 100
    messages = [
        llm.Message("user", crowd),
        llm.Message("assistant", [llm.ToolUse("1", "search", {"query": crowd})]),
        llm.Message("user", [llm.ToolResult("1", crowd)]),
    ]
    tools = [llm.ToolDefinition("search", crowd, {"type": "object"})]
    most = runner.most_tokens(messages, crowd, tools, {"title": crowd})
    # Six texts of 400 bytes, each of which may be a token of its own.
    assert most > 6 * 400 + 1000


async def test_a_call_that_does_not_say_what_it_used_costs_the_most_it_can(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = await create_agent(world.owner, world)
    model.script = ["I did nothing [note]"]
    said = Decimal((await run_now(world.owner, created))["cost_usd"])
    original = runner.llm.stream

    async def silent(*args, **kwargs):
        found = await original(*args, **kwargs)

        class Silent:
            completion = None

            async def __aiter__(self):
                async for delta in found:
                    yield delta
                self.completion = llm.Completion(
                    found.completion.text, found.completion.model, 0, 0, "end"
                )

            async def aclose(self) -> None:
                await found.aclose()

        return Silent()

    monkeypatch.setattr(runner.llm, "stream", silent)
    model.script = ["I did nothing [note]"]
    unsaid = Decimal((await run_now(world.owner, created))["cost_usd"])
    assert unsaid > said * 10


# --- Rates ------------------------------------------------------------------------------------


async def test_runs_accepted_at_the_same_time_do_not_start_beyond_the_rate(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(triggers, "WORKSPACE_RUNS_PER_HOUR", 3)
    agents = [await create_agent(world.owner, world, name=f"Keeper {n}") for n in range(2)]
    for _ in range(2):
        assert (await run_now(world.owner, agents[0]))["status"] == "succeeded"
    async with SessionLocal() as one, SessionLocal() as two:
        # Neither sees the run of the other.
        queued = [
            await triggers.queue(
                session, await session.get_one(Agent, uuid.UUID(found["id"])), "manual"
            )
            for session, found in zip((one, two), agents, strict=True)
        ]
        ids = [run.id for run in queued if run is not None]
        assert [run.status for run in queued if run is not None] == ["queued", "queued"]
        await asyncio.gather(one.commit(), two.commit())
        started = await asyncio.gather(
            *(triggers.claim(session, key) for session, key in zip((one, two), ids, strict=True))
        )
    assert len([key for key in started if key is not None]) == 1
    states = (
        await db.execute(select(AgentRun.status, AgentRun.reason).where(AgentRun.id.in_(ids)))
    ).all()
    assert sorted(map(tuple, states)) == [("limited", "rate"), ("running", None)]


async def test_a_person_who_asks_two_agents_at_once_is_held_and_told(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(triggers, "ASKS_PER_PERSON", 1)
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    agents = [await talkative(world, world.owner, channel, name=f"Keeper {n}") for n in range(2)]
    asked = [await post(world.viewer, channel, f"Question {n}") for n in range(2)]
    async with SessionLocal() as one, SessionLocal() as two:
        queued = [
            await triggers.queue(
                session,
                await session.get_one(Agent, uuid.UUID(found["id"])),
                "mention",
                source={"message_id": message["id"], "conversation_id": channel["id"]},
                asked_by_id=world.viewer.id,
            )
            for session, found, message in zip((one, two), agents, asked, strict=True)
        ]
        ids = [run.id for run in queued if run is not None]
        await asyncio.gather(one.commit(), two.commit())
        started = [
            await triggers.claim(session, key) for session, key in zip((one, two), ids, strict=True)
        ]
    assert started == [ids[0], None]
    [told] = await replies(world.viewer, asked[1])
    assert "too many times" in told["body"]
    assert await replies(world.viewer, asked[0]) == []


# --- Changes ----------------------------------------------------------------------------------


async def test_every_row_it_adds_is_a_change(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
) -> None:
    database = await create_database(world.owner, world.general, "Birds", level_rank=0)
    created = await create_agent(world.owner, world, max_actions=3)

    def add(count: int):
        rows = [{"title": f"Bird {number}"} for number in range(count)]
        return call("create_rows", database_id=database["id"], rows=rows)

    model.script = [
        add(4),
        after(lambda told: _has(told, "agent.too_many_changes", "3 more"), add(2)),
        add(2),
        after(lambda told: _has(told, "agent.too_many_changes", "1 more"), add(1)),
        add(1),
        "I added three birds [note]",
    ]
    run = await run_now(world.owner, created)
    assert (run["status"], run["reason"], run["actions"]) == ("limited", "actions", 3), run
    assert await db.scalar(select(func.count()).where(Page.kind == PageKind.ROW)) == 3


async def test_the_rows_a_date_moves_are_changes(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
) -> None:
    tasks, when, waits = await _plan(world)
    chain = await _chain(world, tasks, when, waits)
    created = await create_agent(world.owner, world, max_actions=2)
    first = await get_row(world.owner, chain[0])
    model.script = [
        call("get_row", id=first["id"]),
        call(
            "update_row",
            row_id=first["id"],
            base_version=first["version"],
            values={"When": _day("2026-12-01", "2026-12-04")},
        ),
        after(lambda told: _has(told, "agent.too_many_changes"), "I moved nothing [note]"),
    ]
    run = await run_now(world.owner, created)
    assert run["changes"] == [], run
    assert await get_row(world.owner, chain[0]) == first


# --- Time -------------------------------------------------------------------------------------


@pytest.fixture
def short(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "TIME_LIMIT", 4.0)
    monkeypatch.setattr(runner, "LAST_TURN", 0.0)
    monkeypatch.setattr(runner, "WRITE_GRACE", 2.0)


@pytest.mark.usefixtures("short")
@pytest.mark.parametrize("tool", ["get_page", "update_page"])
async def test_a_tool_that_waits_does_not_keep_the_run_beyond_its_time(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
) -> None:
    created = await create_agent(world.owner, world)
    original = invoke.invoke

    async def waits(principal, actor, name, *args, **kwargs):
        if name == tool and len(model.requests) == 2:
            await asyncio.sleep(60)
        return await original(principal, actor, name, *args, **kwargs)

    monkeypatch.setattr(invoke, "invoke", waits)
    write = call("update_page", id=falcon["id"], markdown="It nests [1].", mode="append")
    model.script = [
        call("get_page", id=falcon["id"]),
        write if tool == "update_page" else call("get_page", id=falcon["id"]),
    ]
    started = time.monotonic()
    run = await run_now(world.owner, created)
    assert time.monotonic() - started < 30
    assert (run["status"], run["reason"]) == ("limited", "time"), run
    assert run["changes"] == []


@pytest.mark.usefixtures("short")
@pytest.mark.parametrize("tool", ["create_page", "update_page"])
async def test_nothing_is_committed_after_the_time_is_over(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
) -> None:
    created = await create_agent(world.owner, world)
    before = await text_now(falcon["id"])
    original = writing.Record._left

    async def slow(self, session, data):
        await asyncio.sleep(max(5.2 - (time.monotonic() - started), 0))
        return await original(self, session, data)

    monkeypatch.setattr(writing.Record, "_left", slow)
    model.script = [
        call("get_page", id=falcon["id"]),
        notes(falcon)
        if tool == "create_page"
        else call("update_page", id=falcon["id"], markdown="It nests [1].", mode="append"),
    ]
    started = time.monotonic()
    run = await run_now(world.owner, created)
    assert (run["status"], run["reason"]) == ("limited", "time"), run
    assert run["changes"] == []
    assert await text_now(falcon["id"]) == before
    assert await db.scalar(select(Page.id).where(Page.title == "Where falcons nest")) is None


async def test_the_credential_ends_with_the_time_of_the_run(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = await create_agent(world.owner, world)
    left: list[float] = []
    original = credential.issue

    async def issue(session, *args, **kwargs):
        principal = await original(session, *args, **kwargs)
        token = await session.get_one(PersonalAccessToken, principal.token_id)
        left.append((token.expires_at - datetime.now(UTC)).total_seconds())
        return principal

    monkeypatch.setattr(credential, "issue", issue)
    await run_now(world.owner, created)
    assert 0 < left[0] <= runner.TIME_LIMIT


# --- The second pass --------------------------------------------------------------------------


async def test_what_was_not_compared_with_anything_is_not_called_verified(
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    created = await create_agent(world.owner, world)
    model.script = ["There was nothing to do [note]"]
    run = await run_now(world.owner, created)
    assert run["status"] == "succeeded"
    assert run["verification"] == {
        "done": False,
        "follows_instructions": None,
        "unverified": [],
    }


# --- Languages --------------------------------------------------------------------------------


async def test_the_fixed_texts_are_in_the_language_of_who_made_it(
    db: AsyncSession,
    world: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    await db.execute(update(User).where(User.id == world.owner.id).values(language="it"))
    await db.commit()
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created = await talkative(world, world.owner, channel)
    asked = await post(world.viewer, channel, f"[[user:{created['user_id']}]] dov'è il nido?")
    model.script = [""]
    await run_jobs()
    [told] = await replies(world.viewer, asked)
    assert "Non ho trovato niente che possa affermare con una fonte." in told["body"]
    assert "I found nothing" not in told["body"]


async def test_the_examples_are_in_english_and_in_italian(world: World) -> None:
    url = f"/workspaces/{world.acme}/agent-templates"
    english = (await world.owner.client.get(url)).json()
    italian = (await world.owner.client.get(url, params={"language": "it"})).json()
    texts = ("name", "description", "instructions")
    assert [one["key"] for one in italian] == [one["key"] for one in english]
    for one, other in zip(english, italian, strict=True):
        assert all(one[text] != other[text] for text in texts)
        assert {k: v for k, v in one.items() if k not in texts} == {
            k: v for k, v in other.items() if k not in texts
        }


def test_every_reason_to_stop_has_its_words() -> None:
    for reason in get_args(RunReason):
        if reason != "nothing_to_do":
            assert words.said("en", reason) != words.said("it", reason)


# --- The agents of who does not administer the workspace -----------------------------------------


@pytest.fixture
async def members(world: World) -> World:
    """A workspace where who writes may have agents."""
    changed = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"create_agents": "editors"}
    )
    assert changed.status_code == 200, changed.text
    return world


async def limit(world: World, dollars: int, actor: Actor | None = None) -> int:
    response = await (actor or world.owner).client.patch(
        f"/workspaces/{world.acme}/settings", json={"agents_monthly_usd": dollars}
    )
    return response.status_code


async def test_the_agent_of_a_member_works_only_where_they_write(
    db: AsyncSession,
    members: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    world = members
    mine = await create_agent(world.editor, world)
    assert mine["setup"]["sponsor"]["id"] == str(world.editor.id)
    model.script = ["Nothing to do [note]"]
    assert (await run_now(world.editor, mine))["status"] == "succeeded"
    # They still read the project, and no longer write in it.
    lowered = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "viewer"}
    )
    assert lowered.status_code == 200, lowered.text
    asked = len(model.requests)
    assert (await world.editor.client.post(f"/agents/{mine['id']}/runs")).status_code == 403
    run = await queue_run(world.owner, mine)
    await run_jobs()
    assert len(model.requests) == asked
    assert (await run_detail(world.owner, run))["status"] == "stopped"


async def test_a_member_gives_an_agent_no_project_they_only_read(members: World) -> None:
    world = members
    added = await world.owner.client.post(
        f"/projects/{world.secret}/members",
        json={"user_id": str(world.editor.id), "role": "viewer"},
    )
    assert added.status_code in (200, 201, 204), added.text
    fields = {"read_project_ids": [world.general, world.secret]}
    refused = await world.editor.client.post(
        f"/workspaces/{world.acme}/agents", json=setup(world, **fields)
    )
    assert refused.status_code == 422
    assert refused.json()["code"] == "agent.project_not_reached"


async def test_the_agents_of_a_member_share_one_limit_that_removing_them_does_not_reset(
    db: AsyncSession,
    members: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    world = members
    first = await create_agent(world.editor, world, monthly_budget_usd=50)
    model.script = ["Nothing to do [note]"]
    done = await run_now(world.editor, first)
    listed = (await world.editor.client.get(f"/workspaces/{world.acme}/agents")).json()
    assert Decimal(listed["yours"]["spent_this_month_usd"]) == Decimal(done["cost_usd"]) > 0
    assert Decimal(listed["yours"]["monthly_budget_usd"]) == 5
    of_admin = (await world.owner.client.get(f"/workspaces/{world.acme}/agents")).json()
    assert of_admin["yours"] is None

    await db.execute(update(AgentPersonSpending).values(cost_usd="4.9999"))
    await db.commit()
    assert (await world.editor.client.delete(f"/agents/{first['id']}")).status_code == 204
    second = await create_agent(world.editor, world, name="Second", monthly_budget_usd=50)
    asked = len(model.requests)
    ended = await run_now(world.editor, second)
    assert (ended["status"], ended["reason"]) == ("limited", "person_budget")
    assert len(model.requests) == asked
    # Nothing of an attempt that was refused is counted.
    assert await db.scalar(select(AgentPersonSpending.cost_usd)) == Decimal("4.9999")
    assert await spent_this_month(db, uuid.UUID(second["id"])) == 0

    assert await limit(world, 20, world.editor) == 403
    assert await limit(world, 20) == 200
    model.script = ["Nothing to do [note]"]
    assert (await run_now(world.editor, second))["status"] == "succeeded"
    # The agents of who administers are not limited together.
    assert await limit(world, 0) == 200
    of_owner = await create_agent(world.owner, world, name="Of the owner")
    model.script = ["Nothing to do [note]"]
    assert (await run_now(world.owner, of_owner))["status"] == "succeeded"


async def test_an_agent_an_admin_stopped_is_not_started_again_by_who_made_it(
    members: World,
    model: ScriptedAgent,  # noqa: F811
) -> None:
    world = members
    mine = await create_agent(world.editor, world)
    url = f"/agents/{mine['id']}/enabled"
    # Their own pause is theirs to end.
    for on in (False, True):
        assert (await world.editor.client.put(url, json={"enabled": on})).status_code == 200
    stopped = await world.admin.client.put(url, json={"enabled": False})
    assert (stopped.json()["enabled"], stopped.json()["pause_reason"]) == (False, "stopped")
    refused = await world.editor.client.put(url, json={"enabled": True})
    assert (refused.status_code, refused.json()["code"]) == (403, "agent.stopped_by_admin")
    # Turned on by an admin, it keeps the access of who made it.
    started = await world.admin.client.put(url, json={"enabled": True})
    assert started.json()["setup"]["sponsor"]["id"] == str(world.editor.id)


async def test_one_member_has_so_many_agents(
    members: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "MAX_OF_ONE", 1)
    await create_agent(members.editor, members, on=False)
    refused = await members.editor.client.post(
        f"/workspaces/{members.acme}/agents", json=setup(members, name="Second")
    )
    assert (refused.status_code, refused.json()["params"]) == (409, {"max": 1})
    await create_agent(members.owner, members, name="Of the owner", on=False)


async def test_two_agents_made_at_once_do_not_pass_the_limit(
    members: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "MAX_OF_ONE", 1)
    editor = members.editor
    async with SessionLocal() as session:
        access = await permissions.require_workspace_access(
            session, editor.principal, uuid.UUID(members.acme)
        )
        first = AgentCreate.model_validate(setup(members, name="First"))
        await service.create(session, editor.principal, access, first)
        path = f"/workspaces/{members.acme}/agents"
        second = asyncio.create_task(editor.client.post(path, json=setup(members, name="Second")))
        await asyncio.sleep(0.5)
        await session.commit()
    refused = await asyncio.wait_for(second, 10)
    assert (refused.status_code, refused.json()["params"]) == (409, {"max": 1})
