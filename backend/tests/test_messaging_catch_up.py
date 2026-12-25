"""What a person missed: written for them alone, within the ceiling, from messages they read."""

import json

import pytest

from syna import limits
from syna.messaging import catch_up

from .ask_support import FakeChat, install_models
from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, post
from .test_guests import invite_guest
from .test_llm import set_ceiling
from .test_pages import create as create_page


async def ask(actor: Actor, conversation: dict, since: dict, status: int = 200, **fields) -> dict:
    response = await actor.client.post(
        f"/global-messages/conversations/{conversation['id']}/catch-up",
        json={"since": since["id"], **fields},
    )
    assert response.status_code == status, response.text
    return response.json()


def sent(fake: FakeChat) -> list[dict]:
    return json.loads(fake.requests[-1]["messages"][-1]["content"])["messages"]


def answer(fake: FakeChat, *sentences: dict) -> None:
    fake._text = lambda body: json.dumps({"sentences": sentences})  # type: ignore[method-assign]


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    catch_up._requests.clear()
    return install_models(monkeypatch)


async def test_it_sums_up_what_was_said_since_a_message_with_the_way_back(
    world: World, model: FakeChat
) -> None:
    channel = await create_channel(world.owner, world.general, "launch")
    await add_member(world.owner, channel, world.editor)
    page = await create_page(world.owner, world.general, "Secret title")
    await post(world.owner, channel, "Read long ago")
    first = await post(world.owner, channel, f"We ship on **Monday**, see [[page:{page['id']}]]")
    await post(world.owner, channel, f"[Private roadmap](/pages/{page['id']}) is ready")
    asked = await post(world.owner, channel, f"[[user:{world.editor.id}]] can you check the copy?")
    reply = await post(world.owner, channel, "Only the banner", thread_root_id=asked["id"])
    answer(
        model,
        {"text": "They ship on Monday [1].", "cites": [1], "for_you": False},
        {"text": "You are asked to check the banner.", "cites": [3, 4], "for_you": True},
        {"text": "Made up.", "cites": [9], "for_you": False},
    )
    found = await ask(world.editor, channel, first, language="it")
    assert (found["state"], found["messages"]) == ("ready", 4)
    # What is asked of the reader comes first; a sentence about nothing it was given is dropped.
    assert [(point["text"], point["for_you"]) for point in found["points"]] == [
        ("You are asked to check the banner.", True),
        ("They ship on Monday.", False),
    ]
    assert found["points"][0]["cites"] == [
        {"message_id": asked["id"], "conversation_id": channel["id"], "thread_root_id": None},
        {
            "message_id": reply["id"],
            "conversation_id": channel["id"],
            "thread_root_id": asked["id"],
        },
    ]
    lines = sent(model)
    assert lines[0]["text"] == "We ship on Monday, see"
    assert lines[3]["in_thread"] is True
    assert not model.sent("Read long ago")
    # The level of a page is not the conversation's: its title stays here.
    assert not model.sent("Secret title")
    assert not model.sent("Private roadmap")
    assert "Italian" in json.dumps(model.requests[-1])


async def test_nothing_leaves_above_the_ceiling_or_without_a_model(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = await create_channel(world.owner, world.general, "board", level_rank=20)
    first = await post(world.owner, channel, "Numbers")
    assert (await ask(world.owner, channel, first))["state"] == "no_model"
    model = install_models(monkeypatch)
    await set_ceiling(world, 10)
    assert (await ask(world.owner, channel, first))["state"] == "limited"
    assert model.requests == []
    await set_ceiling(world, 20)
    model._text = lambda body: "not json"  # type: ignore[method-assign]
    assert (await ask(world.owner, channel, first))["state"] == "failed"


async def test_only_who_reads_the_conversation_asks_and_guests_never(
    api: Api, world: World, model: FakeChat, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = await create_channel(world.owner, world.general, "launch", level_rank=0)
    other = await create_channel(world.owner, world.general, "elsewhere", level_rank=0)
    first = await post(world.owner, channel, "Hello")
    elsewhere = await post(world.owner, other, "Hello")
    await ask(world.outsider, channel, first, status=404)
    await ask(world.owner, channel, elsewhere, status=404)
    guest = await invite_guest(api, world.owner, world.acme, "visitor@example.com", channel)
    await ask(guest, channel, first, status=403)
    assert model.requests == []

    answer(model, {"text": "Someone said hello.", "cites": [1], "for_you": False})
    monkeypatch.setattr(catch_up._requests, "limit", 1)
    assert (await ask(world.owner, channel, first))["state"] == "ready"
    await ask(world.owner, channel, first, status=429)
    assert limits.CATCH_UPS_PER_PERSON_PER_HOUR > 1
