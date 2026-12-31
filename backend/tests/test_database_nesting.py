"""Boards with lanes and tables of items and sub-items."""

from .conftest import World
from .test_database_groups_by_value import add, database_with


async def titles(world: World, url: str, **query) -> list[str]:
    found = await world.owner.client.post(f"{url}/query", json=query)
    assert found.is_success, found.text
    rows = [row["title"] for row in found.json()["rows"]]
    assert found.json()["total"] == len(rows)
    return sorted(rows)


async def nested(world: World) -> tuple[str, str, str]:
    url, _ = await database_with(world, ("City", "text"))
    made = await world.owner.client.post(
        f"{url}/properties",
        json={
            "name": "Parent",
            "type": "relation",
            "config": {
                "database_id": url.split("/")[-1],
                "two_way": True,
                "single": True,
                "related_property_name": "Sub-items",
            },
        },
    )
    assert made.is_success, made.text
    props = {p["name"]: p for p in (await world.owner.client.get(url)).json()["properties"]}
    assert props["Parent"]["config"]["related_property_id"] == props["Sub-items"]["id"]
    return url, props["Parent"]["id"], props["City"]["id"]


async def test_items_come_first_and_sub_items_under_them(world: World) -> None:
    url, parent, city = await nested(world)
    trip = await add(world, url, "trip", {city: "Turin"})
    hotel = await add(world, url, "hotel", {parent: [trip], city: "Turin"})
    await add(world, url, "room", {parent: [hotel], city: "Rome"})
    await add(world, url, "alone", {city: "Rome"})
    assert await titles(world, url, roots_by=parent) == ["alone", "trip"]
    assert await titles(world, url, within={"property": parent, "key": trip}) == ["hotel"]
    # A sub-item whose parent the filter leaves out stands on its own: nothing goes missing.
    rome = {"property": city, "operator": "equals", "value": "Rome"}
    assert await titles(world, url, roots_by=parent, filter=rome) == ["alone", "room"]
    refused = await world.owner.client.post(f"{url}/query", json={"roots_by": city})
    assert refused.status_code == 422

    async def save(config: dict) -> int:
        made = await world.owner.client.post(
            f"{url}/views", json={"name": "Tree", "layout": "table", "config": config}
        )
        return made.status_code

    assert await save({"nest_by": parent}) == 201
    assert await save({"nest_by": city}) == 422


async def test_the_copy_of_an_item_leaves_its_sub_items_where_they_are(world: World) -> None:
    url, parent, _ = await nested(world)
    trip = await add(world, url, "trip", {})
    hotel = await add(world, url, "hotel", {parent: [trip]})
    room = await add(world, url, "room", {parent: [hotel]})
    copied = await world.owner.client.post(f"/database-rows/{hotel}/duplicate", json={})
    assert copied.status_code == 201, copied.text
    copy = copied.json()["id"]
    assert sorted(await titles(world, url, within={"property": parent, "key": trip})) == [
        "hotel",
        copied.json()["title"],
    ]
    assert await titles(world, url, within={"property": parent, "key": copy}) == []
    inside = (await world.owner.client.get(f"/database-rows/{room}")).json()["values"][parent]
    assert [one["id"] for one in inside] == [hotel]


async def test_a_lane_counts_only_its_rows(world: World) -> None:
    url, props = await database_with(world, ("City", "text"), ("Done", "checkbox"))
    city, done = props["City"], props["Done"]
    for title, place, state in (("a", "Rome", True), ("b", "Rome", False), ("c", "Turin", True)):
        await add(world, url, title, {city: place, done: state})
    lane = {"property": city, "key": "Rome"}
    result = await world.owner.client.post(f"{url}/query", json={"group_by": done, "within": lane})
    counts = {group["key"]: group["count"] for group in result.json()["groups"]}
    assert counts == {"true": 1, "false": 1}
    summed = await world.owner.client.post(
        f"{url}/calculations", json={"within": lane, "calculations": {city: "count"}}
    )
    assert summed.json()["total"] == 2
    view = await world.owner.client.post(
        f"{url}/views",
        json={"name": "L", "layout": "board", "config": {"group_by": done, "subgroup_by": city}},
    )
    assert view.json()["config"]["subgroup_by"] == city
    assert (await world.owner.client.delete(f"{url}/properties/{city}")).is_success
    kept = (await world.owner.client.get(f"/database-views/{view.json()['id']}")).json()
    assert kept["config"]["subgroup_by"] is None
