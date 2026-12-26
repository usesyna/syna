"""What an agent writes starts no rule and sends nothing out; what people write still does."""

import uuid

import pytest

from syna.automations import triggers
from syna.pages import document
from syna.pages.markdown import markdown_to_page_content
from syna.pages.realtime import rooms

from .agents_support import call, create_agent, run_now
from .automation_support import run_due
from .conftest import World
from .messaging import create_channel, post
from .test_agent_writes import before_write, text_now, undo  # noqa: F401
from .test_ask_agent import ScriptedAgent, agent  # noqa: F401
from .test_automations_webhooks import (  # noqa: F401
    Receiver,
    create_webhook,
    deliveries,
    public_dns,
    receiver,
)
from .test_workspace_agents import falcon, model, talkative  # noqa: F401


@pytest.fixture
def heard(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the rules of the workspace were asked to look at."""
    looked: list[str] = []

    async def none(session, workspace_id, *types, database_id=None):
        looked.append(types[0])
        return []

    monkeypatch.setattr(triggers, "_rules", none)
    return looked


async def test_an_edit_waiting_in_the_room_is_still_news_when_an_agent_writes(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    before_write,  # noqa: F811
    heard: list[str],
) -> None:
    created = await create_agent(world.owner, world)
    page_id = uuid.UUID(falcon["id"])

    async with rooms.open(page_id) as room:

        async def types() -> None:
            def add(doc) -> bool:
                document.append_content(doc, markdown_to_page_content("Typed by a person."))
                return True

            async with room.lock:
                room.apply_measured(add)
                room.note_editor(world.owner.id)
                room.dirty = True

        add = call("update_page", id=falcon["id"], markdown="It nests up north [1].", mode="append")
        model.script = [call("get_page", id=falcon["id"]), add, "Added [1]."]
        run = await run_now(world.owner, created)
        assert len(run["changes"]) == 1, run
        assert heard == []

        # Undo stores what waits in the room first: a change since, which refuses it.
        await types()
        assert (await undo(world.owner, run)).status_code == 409
        assert "Typed by a person." in await text_now(falcon["id"])
        assert heard == ["page"]

        # So does a write, refused for the same reason.
        heard.clear()
        before_write(types)
        model.script = [call("get_page", id=falcon["id"]), add, "Not added [1]."]
        run = await run_now(world.owner, created)
        assert run["changes"] == [], run
        assert (await text_now(falcon["id"])).count("Typed by a person.") == 2
        assert heard == ["page"]


async def test_what_an_agent_posts_is_no_news_and_what_a_person_posts_is(
    world: World,
    model: ScriptedAgent,  # noqa: F811
    falcon: dict,  # noqa: F811
    heard: list[str],
) -> None:
    channel = await create_channel(world.owner, world.general, "birds", level_rank=0)
    created = await create_agent(
        world.owner, world, abilities=["pages", "conversations", "post_messages"]
    )
    added = await world.owner.client.put(f"/conversations/{channel['id']}/bots/{created['bot_id']}")
    assert added.status_code == 200, added.text
    asked = await post(world.owner, channel, "Where does the falcon nest?")
    await run_due()
    assert "memory_item" in heard
    heard.clear()
    model.script = [
        call("get_page", id=falcon["id"]),
        call(
            "post_message",
            conversation_id=channel["id"],
            thread_root_id=asked["id"],
            text="It nests on the tower [1].",
        ),
        "Posted [1].",
    ]
    run = await run_now(world.owner, created)
    assert len(run["changes"]) == 1, run
    await run_due()
    assert "memory_item" not in heard
    await post(world.owner, channel, "Seen it myself.")
    await run_due()
    assert "memory_item" in heard
