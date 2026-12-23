"""Who opened a page and when."""

from datetime import timedelta

from sqlalchemy import update

from syna.db import SessionLocal
from syna.pages.models import PageVisit

from .conftest import Api, World
from .mcp_support import connect, ok
from .test_whiteboards_nesting import page


async def test_editors_see_who_opened_the_page(api: Api, world: World) -> None:
    opened = (await page(world.editor, world.general, "Handbook", level_rank=0))["id"]
    url = f"/pages/{opened}/visits"
    for _ in range(2):
        # Coming back at once is the same visit.
        assert (await world.viewer.client.post(url)).status_code == 204
    assert (await world.viewer.client.get(url)).status_code == 403
    seen = (await world.editor.client.get(url)).json()
    assert (seen["people"], seen["visits"]) == (1, 1)

    async with SessionLocal() as session:
        await session.execute(
            update(PageVisit).values(last_at=PageVisit.last_at - timedelta(hours=1))
        )
        await session.commit()
    assert (await world.viewer.client.post(url)).status_code == 204
    async with connect((await api.token(world.editor))[1]["token"]) as client:
        listed = await ok(client, "list_page_visits", id=opened)
    assert listed.data["visits"] == 2
    assert [str(item["user_id"]) for item in listed.data["visitors"]] == [str(world.viewer.id)]


async def test_a_page_out_of_reach_is_not_visited(world: World) -> None:
    hidden = (await page(world.owner, world.general, "Secret", level_rank=30))["id"]
    assert (await world.viewer.client.post(f"/pages/{hidden}/visits")).status_code == 404
