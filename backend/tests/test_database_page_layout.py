"""Feed views and the layout of the pages of the rows."""

from .conftest import World
from .test_database_groups_by_value import database_with


async def test_a_database_lays_out_the_pages_of_its_rows(world: World) -> None:
    client = world.owner.client
    url, props = await database_with(world, ("City", "text"))
    assert (await client.get(url)).json()["page_layout"] == "stacked"
    changed = await client.patch(url, json={"page_layout": "tabs"})
    assert changed.is_success, changed.text
    assert (await client.get(url)).json()["page_layout"] == "tabs"
    assert (await client.patch(url, json={"page_layout": "sideways"})).status_code == 422

    city = props["City"]
    shown = await client.patch(f"{url}/properties/{city}", json={"on_page": "highlight"})
    assert shown.is_success, shown.text
    found = (await client.get(url)).json()["properties"]
    assert next(p for p in found if p["id"] == city)["on_page"] == "highlight"


async def test_a_feed_is_a_view_like_the_others(world: World) -> None:
    url, _ = await database_with(world, ("City", "text"))
    made = await world.owner.client.post(f"{url}/views", json={"name": "News", "layout": "feed"})
    assert made.is_success, made.text
    assert made.json()["layout"] == "feed"
