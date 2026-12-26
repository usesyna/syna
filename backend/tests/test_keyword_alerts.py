"""Words a person follows: who is notified of a message that holds one, and when not."""

import pytest

from syna.notifications import keywords

from .conftest import Actor, Api, World
from .messaging import create_channel, join, mention, open_direct, post
from .test_messaging_reads import kinds, prefer
from .test_pages import create as create_page

URL = "/notifications/settings"


async def follow(actor: Actor, *words: str) -> list[str]:
    response = await actor.client.patch(URL, json={"keywords": list(words)})
    assert response.status_code == 200, response.text
    return response.json()["keywords"]


@pytest.mark.parametrize(
    ("text", "word", "found"),
    [
        ("The Rossi file.", "rossi", True),
        ("ROSSÌ, again", "rossi", True),
        ("rossi", "Rossì", True),
        ("arrossire", "rossi", False),
        ("Rossi2", "rossi", False),
        ("c++ and more", "C++", True),
        ("the price   list is out", "Price list", True),
        ("price of the list", "price list", False),
        ("straße", "STRASSE", True),
        ("ask [[user:rossi]]", "rossi", False),
        ("(rossi)", "rossi", True),
    ],
)
def test_a_word_is_found_whole_in_any_case_and_accent(text: str, word: str, found: bool) -> None:
    assert keywords.holds(keywords.prepared(text), [word]) is found


async def test_words_are_kept_as_written_and_once(world: World) -> None:
    assert await follow(world.editor, " Rossi ", "ROSSÌ", "price   list", "") == [
        "Rossi",
        "price list",
    ]
    for wrong in (["a"], ["x" * 61], ["--"], [f"word {n}" for n in range(51)]):
        refused = await world.editor.client.patch(URL, json={"keywords": wrong})
        assert refused.status_code == 422, wrong
    assert (await world.editor.client.get(URL)).json()["keywords"] == ["Rossi", "price list"]
    # Another change leaves them.
    await world.editor.client.patch(URL, json={"email_enabled": False})
    assert (await world.editor.client.get(URL)).json()["keywords"] == ["Rossi", "price list"]
    assert await follow(world.editor) == []


async def test_a_followed_word_notifies_the_members_of_the_conversation(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(world.admin, channel)
    await follow(world.admin, "rossi")
    await follow(world.editor, "rossi")
    await follow(world.owner, "rossi")  # reads the channel, is not in it

    await post(world.editor, channel, "nothing here")
    await post(world.editor, channel, "News from Rossì!")
    assert await kinds(world.admin) == [("keyword", "News from Rossì!")]
    assert await kinds(world.editor) == []  # never one's own messages
    assert await kinds(world.owner) == []


async def test_a_mention_with_a_followed_word_notifies_once(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(world.admin, channel)
    await follow(world.admin, "rossi")
    body = f"{mention(world.admin)} call Rossi"
    await post(world.editor, channel, body)
    assert await kinds(world.admin) == [("mention", body)]
    # Nor twice when every message notifies.
    await prefer(world.admin, channel, notify="all")
    await post(world.editor, channel, "Rossi called")
    assert (await kinds(world.admin))[0] == ("keyword", "Rossi called")
    assert len(await kinds(world.admin)) == 2


async def test_a_muted_conversation_stays_silent(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(world.admin, channel)
    await follow(world.admin, "rossi")
    await prefer(world.admin, channel, muted=True)
    await post(world.editor, channel, "Rossi one")
    await prefer(world.admin, channel, muted=False, notify="nothing")
    await post(world.editor, channel, "Rossi two")
    assert await kinds(world.admin) == []


async def test_a_reply_in_a_thread_and_a_group_conversation_count_too(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(world.admin, channel)
    await follow(world.admin, "rossi")
    root = await post(world.editor, channel, "root")
    await post(world.editor, channel, "about Rossi", thread_root_id=root["id"])
    assert await kinds(world.admin) == [("keyword", "about Rossi")]

    group = await open_direct(world.editor, world.acme, world.admin, world.viewer)
    await prefer(world.admin, group, notify="mentions")
    await post(world.editor, group, "plain")
    await post(world.editor, group, "Rossi again")
    assert (await kinds(world.admin))[0] == ("keyword", "Rossi again")
    assert len(await kinds(world.admin)) == 2


async def test_someone_who_left_the_channel_hears_nothing(world: World, api: Api) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(world.admin, channel)
    await follow(world.admin, "rossi")
    left = await world.admin.client.post(f"/conversations/{channel['id']}/leave")
    assert left.is_success, left.text
    await post(world.editor, channel, "Rossi left")
    assert await kinds(world.admin) == []


async def test_the_label_of_a_link_to_a_page_is_no_word_of_the_message(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(world.admin, channel)
    await follow(world.admin, "bluebird")
    page = await create_page(world.editor, world.general, "Bluebird")
    link = f"/pages/{page['id']}"
    await post(world.editor, channel, f"See [Project Bluebird]({link}) and ![bluebird]({link})")
    await post(world.editor, channel, f'See [the plan][1]\n\n[1]: {link} "Bluebird"')
    assert await kinds(world.admin) == []
    await post(world.editor, channel, f"[Plan]({link}) of Bluebird")
    assert len(await kinds(world.admin)) == 1


async def test_a_token_changes_no_followed_word_and_a_limited_one_reads_none(
    world: World, api: Api
) -> None:
    await follow(world.editor, "rossi")
    for limits, seen in (
        ({}, ["rossi"]),
        ({"workspace_id": world.acme}, []),
        ({"project_ids": [world.general]}, []),
    ):
        client, _ = await api.token(world.editor, **limits)
        assert (await client.get(URL)).json()["keywords"] == seen
        refused = await client.patch(URL, json={"keywords": []})
        assert (refused.status_code, refused.json()["code"]) == (403, "auth.session_required")
        # What a change of something else answers says no more.
        changed = await client.patch(URL, json={"email_delay_minutes": 20})
        assert (changed.status_code, changed.json()["keywords"]) == (200, seen)
    assert (await world.editor.client.get(URL)).json()["keywords"] == ["rossi"]
