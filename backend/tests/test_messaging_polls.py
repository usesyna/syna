"""Polls in a conversation: asked, voted and closed by the people who read it."""

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .messaging import create_channel, history, post
from .test_mcp_conversations import token


async def _poll(actor, channel: dict, **fields) -> dict:
    body = {"question": "Where do we eat?", "options": ["Pizza", "Sushi", "Salad"], **fields}
    answer = await actor.client.post(f"/conversations/{channel['id']}/polls", json=body)
    assert answer.status_code == 201, answer.text
    return answer.json()


def _votes(message: dict) -> list[list[str]]:
    return [option["user_ids"] for option in message["poll"]["options"]]


async def test_a_vote_replaces_the_earlier_one_until_the_poll_closes(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "lunch", level_rank=0)
    asked = await _poll(world.editor, channel)
    assert asked["body"] == "Where do we eat?"
    assert _votes(asked) == [[], [], []]
    url = f"/messages/{asked['id']}"
    viewer, editor = str(world.viewer.id), str(world.editor.id)

    await world.viewer.client.put(f"{url}/vote", json={"options": [0]})
    await world.editor.client.put(f"{url}/vote", json={"options": [1]})
    moved = await world.viewer.client.put(f"{url}/vote", json={"options": [1]})
    assert _votes(moved.json()) == [[], [editor, viewer], []]
    back = await world.editor.client.put(f"{url}/vote", json={"options": []})
    assert _votes(back.json()) == [[], [viewer], []]
    for options in ([0, 1], [3], [-1]):
        refused = await world.viewer.client.put(f"{url}/vote", json={"options": options})
        assert (refused.status_code, refused.json()["code"]) == (422, "poll.invalid_choice")

    edited = await world.editor.client.patch(url, json={"body": "Where do we sleep?"})
    assert (edited.status_code, edited.json()["code"]) == (409, "poll.not_editable")
    stranger = await world.viewer.client.post(f"{url}/close-poll")
    assert (stranger.status_code, stranger.json()["code"]) == (403, "poll.close_not_allowed")
    closed = await world.editor.client.post(f"{url}/close-poll")
    assert closed.json()["poll"]["closed_at"] is not None
    late = await world.viewer.client.put(f"{url}/vote", json={"options": [2]})
    assert (late.status_code, late.json()["code"]) == (409, "poll.closed")
    [shown] = (await history(world.viewer, channel))["items"]
    assert _votes(shown) == [[], [viewer], []]


async def test_a_poll_allows_several_choices_and_goes_with_its_message(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "lunch", level_rank=0)
    asked = await _poll(world.editor, channel, multiple=True)
    voted = await world.viewer.client.put(f"/messages/{asked['id']}/vote", json={"options": [0, 2]})
    viewer = str(world.viewer.id)
    assert _votes(voted.json()) == [[viewer], [], [viewer]]
    assert (await world.editor.client.delete(f"/messages/{asked['id']}")).status_code == 204
    gone = await world.viewer.client.put(f"/messages/{asked['id']}/vote", json={"options": [0]})
    assert gone.status_code == 404 or gone.json()["code"] == "message.deleted"

    plain = await post(world.editor, channel, "No question here")
    refused = await world.viewer.client.put(f"/messages/{plain['id']}/vote", json={"options": [0]})
    assert (refused.status_code, refused.json()["code"]) == (404, "poll.not_found")
    for options in (["Only one"], ["Same", "same "], ["", "x"], [str(n) for n in range(11)]):
        invalid = await world.editor.client.post(
            f"/conversations/{channel['id']}/polls", json={"question": "?", "options": options}
        )
        assert invalid.status_code == 422, options


async def test_agents_ask_vote_and_close(api: Api, world: World) -> None:
    channel = await create_channel(world.editor, world.general, "lunch", level_rank=0)
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        asked = await ok(
            client,
            "create_poll",
            conversation_id=channel["id"],
            question="When?",
            options=["Monday", "Friday"],
        )
        message_id = str(asked.data["message"]["id"])
        voted = await ok(client, "vote_in_poll", message_id=message_id, options=[1])
        assert voted.data["message"]["poll"] == {
            "options": [
                {"option": 0, "text": "Monday", "votes": 0, "mine": False},
                {"option": 1, "text": "Friday", "votes": 1, "mine": True},
            ],
            "multiple": False,
            "closed": False,
        }
        assert "[poll: 0: Monday 0, 1: Friday 1*]" in voted.text
        await ok(client, "close_poll", message_id=message_id)
        late = await call(client, "vote_in_poll", message_id=message_id, options=[0])
        assert late.error["code"] == "poll.closed"
