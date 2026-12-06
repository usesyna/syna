"""The pages a person created or edited (``list_my_pages``), within what they can open."""

from .conftest import Api, World
from .mcp_support import connect, ok
from .test_pages import create, write


async def test_my_pages_are_the_ones_i_created_or_edited_and_can_open(
    api: Api, world: World
) -> None:
    mine = await create(world.editor, world.general, "Written by me")
    edited = await create(world.owner, world.general, "Edited by me")
    await write(world.editor, edited, "A line of mine.")
    await create(world.owner, world.general, "Not touched")
    hidden = await create(world.editor, world.general, "Raised above me")
    raised = await world.owner.client.put(f"/pages/{hidden['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text
    await create(world.admin, world.general, "Admin page")

    _, token = await api.token(world.editor, read_only=True)
    async with connect(token["token"]) as client:
        result = await ok(client, "list_my_pages")
        found = {page["title"]: page for page in result.data["pages"]}
        assert set(found) == {"Written by me", "Edited by me"}
        assert found["Written by me"]["created_by_you"] is True
        assert found["Edited by me"]["created_by_you"] is False
        assert "Raised above me" not in result.dump()
        assert "Not touched" not in result.dump()

        first = await ok(client, "list_my_pages", limit=1)
        rest = await ok(client, "list_my_pages", limit=1, offset=1)
        assert [page["title"] for page in first.data["pages"]] == ["Edited by me"]
        assert first.data["has_more"] is True
        assert [page["title"] for page in rest.data["pages"]] == ["Written by me"]
        assert rest.data["has_more"] is False

        other = await ok(client, "list_my_pages", workspace_id=world.other)
        assert other.data["pages"] == []
    assert mine["id"] in {page["id"] for page in result.data["pages"]}

    _, token = await api.token(world.owner, read_only=True)
    async with connect(token["token"]) as client:
        theirs = await ok(client, "list_my_pages")
        assert "Written by me" not in theirs.dump()
        assert "Admin page" not in theirs.dump()
