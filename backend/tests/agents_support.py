"""Helpers of the tests of agents: an agent set up by an admin, and its runs."""

import json
from collections.abc import Callable

from .conftest import Actor, World
from .search_support import run_jobs
from .test_ask_agent import Reply, ScriptedAgent, tool_results

VERIFIED = json.dumps({"follows_instructions": True, "unverified": []})


def setup(world: World, **fields) -> dict:
    return {
        "name": "Keeper",
        "description": "Keeps things in step",
        "avatar": "🧭",
        "instructions": "Keep the page about the falcon up to date.",
        "read_project_ids": [world.general],
        "write_project_ids": [world.general],
        "max_level_rank": 10,
        "abilities": ["pages", "databases", "write_pages", "write_rows"],
        **fields,
    }


async def create_agent(actor: Actor, world: World, *, on: bool = True, **fields) -> dict:
    response = await actor.client.post(
        f"/workspaces/{world.acme}/agents", json=setup(world, **fields)
    )
    assert response.status_code == 201, response.text
    created = response.json()
    if on:
        response = await actor.client.put(
            f"/agents/{created['id']}/enabled", json={"enabled": True}
        )
        assert response.status_code == 200, response.text
        created = response.json()
    return created


async def queue_run(actor: Actor, agent: dict) -> dict:
    response = await actor.client.post(f"/agents/{agent['id']}/runs")
    assert response.status_code == 202, response.text
    return response.json()


async def run_detail(actor: Actor, run: dict) -> dict:
    response = await actor.client.get(f"/agent-runs/{run['id']}")
    assert response.status_code == 200, response.text
    return response.json()


async def run_now(actor: Actor, agent: dict) -> dict:
    run = await queue_run(actor, agent)
    await run_jobs()
    return await run_detail(actor, run)


async def runs_of(actor: Actor, agent: dict) -> list[dict]:
    response = await actor.client.get(f"/agents/{agent['id']}/runs")
    assert response.status_code == 200, response.text
    return response.json()["runs"]


def call(name: str, **arguments) -> Reply:
    return "", [(name, arguments)]


def after(check: Callable[[str], None], reply: Reply) -> Callable[[dict], Reply]:
    """Look at what the last tool returned, then reply."""

    def step(body: dict) -> Reply:
        check("\n".join(tool_results(body)))
        return reply

    return step


__all__ = ["ScriptedAgent"]
