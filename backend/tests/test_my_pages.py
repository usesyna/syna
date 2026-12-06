"""The pages a person created or edited (``list_my_pages``), within what they can open."""

import uuid

from syna.db import SessionLocal
from syna.pages import document
from syna.pages import service as pages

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


async def test_who_wrote_in_a_page_together_stays_known_after_a_later_save(
    api: Api, world: World
) -> None:
    """A collaborative save keeps one author at most, and no checkpoint may fall between it
    and the next save: each of its editors is still one who wrote in the page."""
    page = await create(world.owner, world.general, "Written together")
    doc = document.load(None)
    document.replace_content(doc, document.from_text("Written together."))
    text, snapshot = document.derive(doc)
    async with SessionLocal() as session:
        await pages.store_content(
            session,
            uuid.UUID(page["id"]),
            state=doc.get_update(),
            text=text,
            snapshot=snapshot,
            editor_id=world.admin.id,
            content_author_known=False,
            editor_ids={world.editor.id, world.admin.id},
        )
        await session.commit()
    await write(world.owner, page, "A later line by someone else.")

    for actor in (world.editor, world.admin):
        _, token = await api.token(actor, read_only=True)
        async with connect(token["token"]) as client:
            result = await ok(client, "list_my_pages")
            assert [found["title"] for found in result.data["pages"]] == ["Written together"]
    _, token = await api.token(world.viewer, read_only=True)
    async with connect(token["token"]) as client:
        assert (await ok(client, "list_my_pages")).data["pages"] == []


async def test_writing_known_only_above_a_token_cap_is_left_out(api: Api, world: World) -> None:
    """The page is lowered since; that the person wrote in it is kept at the level it had."""
    page = await create(world.owner, world.general, "Lowered", level_rank=20)
    await write(world.admin, page, "Written while it was confidential.")
    lowered = await world.owner.client.put(
        f"/pages/{page['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    await write(world.owner, page, "Rewritten by the owner.")

    _, capped = await api.token(world.admin, read_only=True, max_level_rank=10)
    async with connect(capped["token"]) as client:
        assert (await ok(client, "list_my_pages")).data["pages"] == []
    _, token = await api.token(world.admin, read_only=True)
    async with connect(token["token"]) as client:
        found = (await ok(client, "list_my_pages")).data["pages"]
        assert [page["title"] for page in found] == ["Lowered"]
