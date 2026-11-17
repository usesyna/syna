"""A whiteboard as a source: its memory mirror is described as a whiteboard, never as a page.

Wherever a mirrored source is described (citations of pages and of messages, search hits
and suggestions, the sources of an answer, the agent server) ``whiteboard_id`` carries the
id of the whiteboard and ``page_id`` stays null: a client opening ``page_id`` would look
for a page that does not exist.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.whiteboards import tasks

from .ask_support import FakeChat, ask, install_models
from .conftest import Api, World
from .mcp_support import connect, ok
from .messaging import create_channel, post
from .search_support import run_jobs, search
from .test_mcp import token
from .test_page_memory import create as create_page
from .test_page_memory import mirror_of as page_mirror
from .test_page_memory import settle
from .test_whiteboards import create, label, mirror_of, put_scene

NEST = "The falcon nests on the north tower of the castle."
QUESTION = "Where does the falcon nest?"


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    return install_models(monkeypatch)


@pytest.fixture
async def board(db: AsyncSession, world: World, fake: FakeChat) -> dict:
    board = await create(world.owner, world.general, "Aviary plan", level_rank=0)
    assert (await put_scene(world.owner, board, [label("t1", NEST)])).status_code == 200
    await tasks.mirror.func(whiteboard_id=board["id"])
    await run_jobs()
    return board | {"mirror": str((await mirror_of(db, board)).id)}


def is_the_board(described: dict, board: dict) -> bool:
    return (described["page_id"], described["whiteboard_id"]) == (None, board["id"])


async def test_citations_of_pages_and_messages_name_the_whiteboard(
    db: AsyncSession, world: World, board: dict
) -> None:
    other = await create_page(world.owner, world.general, "Castle", level_rank=0)
    await settle(other["id"])
    other_mirror = str((await page_mirror(db, other["id"])).id)
    page = await create_page(world.owner, world.general, "Birds", level_rank=0)
    await settle(page["id"], [("cite", board["mirror"]), ("cite", other_mirror)])

    response = await world.viewer.client.get(f"/pages/{page['id']}/references")
    cited = {citation["item_id"]: citation for citation in response.json()["citations"]}
    assert is_the_board(cited[board["mirror"]], board)
    # The mirror of a page is still described as that page.
    assert cited[other_mirror]["page_id"] == other["id"]
    assert cited[other_mirror]["whiteboard_id"] is None

    channel = await create_channel(world.editor, world.general, "birds")
    message = await post(
        world.editor, channel, f"See [[memory:{board['mirror']}]] and [[memory:{other_mirror}]]"
    )
    response = await world.editor.client.get(f"/messages/{message['id']}/references")
    assert response.status_code == 200, response.text
    cited = {citation["item_id"]: citation for citation in response.json()["citations"]}
    assert is_the_board(cited[board["mirror"]], board)
    assert cited[other_mirror]["page_id"] == other["id"]
    assert cited[other_mirror]["whiteboard_id"] is None


async def test_search_hits_and_suggestions_name_the_whiteboard(world: World, board: dict) -> None:
    [hit] = (await search(world.viewer.client, "falcon north tower"))["hits"]
    assert hit["item_id"] == board["mirror"]
    assert is_the_board(hit, board)
    response = await world.viewer.client.get("/search/suggest", params={"q": "Aviary"})
    [suggestion] = response.json()["items"]
    assert is_the_board(suggestion, board)


async def test_the_sources_of_an_answer_name_the_whiteboard(
    world: World, fake: FakeChat, board: dict
) -> None:
    fake.reply = "On the north tower [1]."
    turn = await ask(world.viewer.client, QUESTION, workspace_id=world.acme)
    [source] = turn["sources"]
    assert source["item_id"] == board["mirror"]
    assert is_the_board(source, board)
    # Read again later, from what was saved.
    saved = await world.viewer.client.get(f"/ask/conversations/{turn['conversation_id']}")
    [source] = saved.json()["turns"][-1]["sources"]
    assert is_the_board(source, board)
    suggestions = await world.viewer.client.get(f"/projects/{world.general}/ask/suggestions")
    assert suggestions.status_code == 200, suggestions.text
    [suggestion] = [s for s in suggestions.json()["items"] if s["item_id"] == board["mirror"]]
    assert is_the_board(suggestion, board)


async def test_the_agent_server_names_the_whiteboard(
    api: Api, world: World, fake: FakeChat, board: dict
) -> None:
    fake.reply = "On the north tower [1]."
    async with connect(await token(api, world.viewer, read_only=True)) as client:
        [hit] = (await ok(client, "search", query="falcon north tower")).data["hits"]
        read = (await ok(client, "get_memory_item", id=board["mirror"])).data["item"]
        [source] = (await ok(client, "ask", question=QUESTION)).data["sources"]
    for described in (hit, read, source):
        assert is_the_board(described, board)
        # Not the short link of a page: there is no page with this id.
        assert described["link"].endswith(f"/memory/{board['mirror']}")


async def test_the_references_of_a_page_of_messages_name_the_whiteboard(
    world: World, board: dict
) -> None:
    channel = await create_channel(world.editor, world.general, "birds")
    message = await post(world.editor, channel, f"See [[memory:{board['mirror']}]]")
    response = await world.editor.client.post(
        "/message-references", json={"message_ids": [message["id"]]}
    )
    assert response.status_code == 200, response.text
    [reference] = response.json()["references"]
    assert (reference["type"], reference["id"]) == ("memory", board["mirror"])
    assert is_the_board(reference, board)
