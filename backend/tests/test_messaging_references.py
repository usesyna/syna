"""References in messages resolved for the reader: per message and in one batch."""

from .conftest import World
from .messaging import create_channel, post
from .test_comments import page


async def test_the_pages_a_message_links_to_resolve_for_the_reader(world: World) -> None:
    open_page = await page(world.editor, world.general, "Roadmap")
    channel = await create_channel(world.editor, world.general, "launch")
    message = await post(world.editor, channel, f"see [[page:{open_page['id']}]]")

    response = await world.editor.client.get(f"/messages/{message['id']}/references")

    assert response.status_code == 200, response.text
    [mention] = response.json()["pages"]
    assert (mention["state"], mention["title"]) == ("available", "Roadmap")
