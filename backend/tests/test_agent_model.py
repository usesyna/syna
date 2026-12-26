"""The model an agent works with: every call of a run follows the choice of the admin."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.agents.models import AgentRun, AgentSpending
from syna.agents.runner import AgentWork
from syna.audit.models import AuditEvent
from syna.llm import config as llm_config
from syna.llm.models import LlmUsage
from syna.llm.pricing import PRICES

from . import test_ask_agent
from .agents_support import VERIFIED, call, create_agent, queue_run, run_now, runs_of, setup
from .ask_support import CHAT_MODEL, FAST_MODEL
from .conftest import Api, World
from .mcp_support import connect, ok
from .messaging import create_channel, post
from .search_support import run_jobs
from .test_ask_agent import ScriptedAgent
from .test_workspace_agents import agent, falcon, model, replies, talkative  # noqa: F401


@pytest.fixture
def small(monkeypatch: pytest.MonkeyPatch, model: ScriptedAgent) -> ScriptedAgent:  # noqa: F811
    """The script is followed by the smaller model; both have a known price."""
    monkeypatch.setattr(test_ask_agent, "CHAT_MODEL", FAST_MODEL)
    monkeypatch.setitem(PRICES, CHAT_MODEL, (Decimal(4), Decimal(20)))
    monkeypatch.setitem(PRICES, FAST_MODEL, (Decimal("0.1"), Decimal("0.5")))
    model.fake.rewrite = VERIFIED
    return model


async def _change(world: World, created: dict, **fields):
    return await world.owner.client.put(f"/agents/{created['id']}", json=setup(world, **fields))


async def _slot(world: World, name: str, *, tools: bool = True) -> None:
    changed = await world.owner.client.put(
        f"/workspaces/{world.acme}/models/fast",
        json={"provider": "openai_compatible", "model": name, "tools": tools},
    )
    assert changed.is_success, changed.text


async def _fast_slot(world: World, *, tools: bool) -> None:
    await _slot(world, FAST_MODEL, tools=tools)


async def test_every_call_of_a_run_goes_to_the_model_chosen(
    db: AsyncSession,
    api: Api,
    world: World,
    small: ScriptedAgent,
    falcon: dict,  # noqa: F811
) -> None:
    created = await create_agent(world.owner, world, model="fast")
    assert created["setup"]["model"] == "fast"
    small.script = [call("get_page", id=falcon["id"]), "It nests on the north tower [1]."]
    asked_before = len(small.fake.calls(CHAT_MODEL))
    run = await run_now(world.owner, created)
    assert (run["status"], run["model"]) == ("succeeded", FAST_MODEL), run
    assert run["verification"]["done"] is True
    assert len(small.requests) == 2
    assert len(small.fake.calls(CHAT_MODEL)) == asked_before

    # The ledger names it for the turns and for the check, and the run costs its price.
    used = (
        await db.execute(
            select(LlmUsage.feature, LlmUsage.model, LlmUsage.cost_usd).where(
                LlmUsage.feature.in_(("agents.run", "agents.verify"))
            )
        )
    ).all()
    assert sorted(row.feature for row in used) == ["agents.run", "agents.run", "agents.verify"]
    assert {row.model for row in used} == {FAST_MODEL}
    stored = await db.get_one(AgentRun, uuid.UUID(run["id"]))
    assert stored.cost_usd == sum(row.cost_usd for row in used)
    assert await db.scalar(select(AgentSpending.cost_usd)) == stored.cost_usd

    [listed] = await runs_of(world.owner, created)
    assert listed["model"] == FAST_MODEL
    _, token = await api.token(world.owner)
    async with connect(token["token"]) as reader:
        assert FAST_MODEL in (await ok(reader, "list_agent_runs", agent_id=created["id"])).text


async def test_the_budget_is_held_at_the_price_of_the_model_chosen(
    monkeypatch: pytest.MonkeyPatch,
    world: World,
    small: ScriptedAgent,
) -> None:
    monkeypatch.setitem(PRICES, CHAT_MODEL, (Decimal(10**6), Decimal(10**6)))
    small.default = "Nothing to do [note]"
    created = await create_agent(world.owner, world, model="fast", monthly_budget_usd="0.05")
    assert (await run_now(world.owner, created))["status"] == "succeeded"
    assert (await _change(world, created, model="chat", monthly_budget_usd="0.05")).is_success
    run = await run_now(world.owner, created)
    assert (run["status"], run["reason"]) == ("limited", "budget")


async def test_a_model_changed_after_the_money_is_taken_waits_for_the_next_call(
    monkeypatch: pytest.MonkeyPatch,
    db: AsyncSession,
    world: World,
    small: ScriptedAgent,
    falcon: dict,  # noqa: F811
) -> None:
    """The turns and the check go to the model whose price was taken."""
    small.script = [call("get_page", id=falcon["id"]), "It nests on the north tower [1]."]
    created = await create_agent(world.owner, world, model="fast", monthly_budget_usd="0.05")
    monkeypatch.setitem(PRICES, CHAT_MODEL, (Decimal(10**4), Decimal(10**4)))
    reserve, taken = AgentWork._reserve, []

    async def then_changed(self, *args, **kwargs):
        await _slot(world, FAST_MODEL)
        taken.append(await reserve(self, *args, **kwargs))
        await _slot(world, CHAT_MODEL)
        return taken[-1]

    monkeypatch.setattr(AgentWork, "_reserve", then_changed)
    run = await run_now(world.owner, created)
    assert (run["status"], run["verification"]["done"], len(taken)) == ("succeeded", True, 3), run
    used = await db.scalars(
        select(LlmUsage.model).where(LlmUsage.feature.in_(("agents.run", "agents.verify")))
    )
    assert set(used) == {FAST_MODEL}
    assert await db.scalar(select(AgentSpending.cost_usd)) <= Decimal("0.05")


async def test_the_choice_is_shown_kept_and_audited(
    db: AsyncSession, world: World, small: ScriptedAgent
) -> None:
    created = await create_agent(world.owner, world)
    assert created["setup"]["model"] == "chat"
    assert [
        (entry["model"], entry["name"], entry["unavailable"], float(entry["input_usd"]))
        for entry in created["setup"]["models"]
    ] == [("chat", CHAT_MODEL, None, 4.0), ("fast", FAST_MODEL, None, 0.1)]
    changed = await _change(world, created, model="fast")
    assert changed.json()["setup"]["model"] == "fast"
    # Who does not know of the choice does not undo it.
    kept = await _change(world, created, max_actions=3)
    assert (kept.json()["setup"]["model"], kept.json()["setup"]["max_actions"]) == ("fast", 3)
    assert (await _change(world, created, model="embedding")).status_code == 422
    updates = [
        event.details
        for event in await db.scalars(
            select(AuditEvent)
            .where(AuditEvent.action == "agent.update")
            .order_by(AuditEvent.created_at)
        )
    ]
    assert updates[0]["changed"] == ["model"]
    assert updates[0]["model"] == {"from": "chat", "to": "fast"}
    assert "model" not in updates[1]


async def test_an_agent_never_falls_back_on_the_other_model(
    db: AsyncSession, world: World, small: ScriptedAgent
) -> None:
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created = await talkative(world, world.owner, channel, model="fast")
    waiting = await queue_run(world.owner, created)
    await _fast_slot(world, tools=False)
    await run_jobs()
    [run] = await runs_of(world.owner, created)
    assert (run["id"], run["status"], run["reason"]) == (waiting["id"], "failed", "no_model")
    asked = await post(world.owner, channel, f"[[user:{created['user_id']}]] hello?")
    await run_jobs()
    [reply] = await replies(world.owner, asked)
    assert "takes no tools" in reply["body"]
    assert (small.requests, small.fake.calls(CHAT_MODEL)) == ([], [])

    # Its page says it, and it cannot be started; the other agents work.
    shown = (await world.owner.client.get(f"/agents/{created['id']}")).json()
    assert shown["unavailable"] == "no_tools"
    refused = await world.owner.client.post(f"/agents/{created['id']}/runs")
    assert (refused.status_code, refused.json()["code"]) == (409, "agent.unavailable")
    listed = (await world.owner.client.get(f"/workspaces/{world.acme}/agents")).json()
    assert (listed["unavailable"], listed["agents"][0]["unavailable"]) == (None, "no_tools")
    seen = (await world.viewer.client.get(f"/workspaces/{world.acme}/agents")).json()
    assert (seen["agents"], seen["unavailable"]) == ([], None)

    # It cannot be chosen so, and an agent that has it can still be changed.
    other = await create_agent(world.owner, world, name="Other")
    refused = await _change(world, other, name="Other", model="fast")
    assert (refused.status_code, refused.json()["code"]) == (422, "agent.model_unavailable")
    assert (await _change(world, created, model="fast", max_actions=1)).is_success


async def test_it_works_with_the_small_model_when_the_other_is_gone(
    monkeypatch: pytest.MonkeyPatch, world: World, small: ScriptedAgent
) -> None:
    small.default = "Nothing to do [note]"
    created = await create_agent(world.owner, world, model="fast")
    instance = llm_config.instance_config
    monkeypatch.setattr(
        llm_config, "instance_config", lambda slot: None if slot == "chat" else instance(slot)
    )
    run = await run_now(world.owner, created)
    assert (run["status"], run["model"]) == ("succeeded", FAST_MODEL), run
