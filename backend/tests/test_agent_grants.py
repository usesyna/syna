"""Agents and the assistant on pages given to single people, or read outside the workspace."""

import json

import pytest

from .agents_support import call, create_agent, run_now, runs_of
from .conftest import Actor, World
from .messaging import create_channel
from .search_support import run_jobs
from .test_agent_writes import text_now
from .test_ask_agent import ScriptedAgent, agent  # noqa: F401
from .test_comments import reply
from .test_page_grants import _storage, give, grant_of, guest, opens  # noqa: F401
from .test_pages import create as create_page
from .test_pages import write as write_page
from .test_workspace_agents import model, talkative  # noqa: F401

SECRET = "The falcon nests on the north tower"


async def _discussion(world: World, guest: Actor) -> tuple[dict, str, str]:  # noqa: F811
    """A page given to a guest, who opened a discussion on it."""
    brief = await create_page(world.owner, world.general, "Brief", level_rank=0)
    await write_page(world.owner, brief, "Terms of the job.")
    await give(world.owner, brief["id"], guest, access="comment")
    grant = await grant_of(guest, brief["id"])
    url = f"/shared-pages/{grant}/pages/{brief['id']}/discussions"
    said = await guest.client.post(url, json={"text": "Where does it nest?"})
    assert said.status_code == 201, said.text
    return brief, url, said.json()[0]["id"]


async def _ask_there(world: World, thread_id: str) -> dict:
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created = await talkative(world, world.owner, channel)
    mention = {"type": "userMention", "attrs": {"userId": created["user_id"]}}
    await reply(world.owner, thread_id, [mention, {"type": "text", "text": " can you tell?"}])
    await run_jobs()
    return created


async def test_an_answer_from_other_pages_is_not_given_where_a_guest_reads_it(
    world: World,
    guest: Actor,  # noqa: F811
    model: ScriptedAgent,  # noqa: F811
) -> None:
    other = await create_page(world.owner, world.general, "Falcon", level_rank=0)
    await write_page(world.owner, other, f"{SECRET}.")
    _, url, thread_id = await _discussion(world, guest)
    model.script = [call("get_page", id=other["id"]), "It nests on the north tower [1]."]
    created = await _ask_there(world, thread_id)
    [run] = await runs_of(world.owner, created)
    assert run["trigger"] == "mention"
    team = await world.owner.client.get(f"/comment-threads/{thread_id}/comments")
    [_, _, told] = team.json()["items"]
    assert "not everyone here can read" in json.dumps(told["body"])
    assert "tower" not in team.text
    assert "tower" not in (await guest.client.get(url)).text


async def test_an_answer_from_the_page_itself_reaches_who_it_was_given_to(
    world: World,
    guest: Actor,  # noqa: F811
    model: ScriptedAgent,  # noqa: F811
) -> None:
    brief, url, thread_id = await _discussion(world, guest)
    model.script = [call("get_page", id=brief["id"]), "The terms are on the page [1]."]
    await _ask_there(world, thread_id)
    [discussion] = (await guest.client.get(url)).json()
    assert "The terms are on the page" in discussion["comments"][-1]["text"]


async def test_an_answer_made_before_a_page_was_given_stays_with_the_team(
    world: World,
    guest: Actor,  # noqa: F811
    model: ScriptedAgent,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from syna.grants import service

    other = await create_page(world.owner, world.general, "Falcon", level_rank=0)
    await write_page(world.owner, other, f"{SECRET}.")
    _, url, thread_id = await _discussion(world, guest)

    async def nobody(*_: object) -> list:
        return []

    monkeypatch.setattr(service, "given_to", nobody)
    model.script = [call("get_page", id=other["id"]), "It nests on the north tower [1]."]
    await _ask_there(world, thread_id)
    team = await world.owner.client.get(f"/comment-threads/{thread_id}/comments")
    assert "tower" in team.text
    [discussion] = (await guest.client.get(url)).json()
    assert [comment["mine"] for comment in discussion["comments"]] == [True, False]
    assert "tower" not in json.dumps(discussion)


async def test_what_was_given_to_somebody_is_proposed(
    world: World,
    guest: Actor,  # noqa: F811
    model: ScriptedAgent,  # noqa: F811
) -> None:
    other = await create_page(world.owner, world.general, "Falcon", level_rank=0)
    await write_page(world.owner, other, f"{SECRET}.")
    brief = await create_page(world.owner, world.general, "Brief", level_rank=0)
    await write_page(world.owner, brief, "Terms of the job.")
    inside = await create_page(
        world.owner, world.general, "Annex", level_rank=0, parent_id=brief["id"]
    )
    beside = await create_page(world.owner, world.general, "Beside", level_rank=0)
    await give(world.owner, brief["id"], guest, include_inside=True)
    created = await create_agent(world.owner, world)
    model.script = [
        call("get_page", id=other["id"]),
        *(
            call("update_page", id=page["id"], markdown="On the tower [1].", mode="append")
            for page in (brief, inside, beside)
        ),
        "Done [1].",
    ]
    run = await run_now(world.owner, created)
    assert [change["proposed"] for change in run["changes"]] == [True, True, False], run
    assert await text_now(brief["id"]) == "Terms of the job."
    assert await opens(guest, await grant_of(guest, brief["id"]))
