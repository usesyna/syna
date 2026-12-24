"""Groups by the value of a property (dates, numbers, checkboxes, texts) and conditions on a
period, in the time zone of the workspace."""

from datetime import UTC, date, datetime

import pytest

from syna.databases.query import period_days

from .conftest import World
from .test_calls import set_calls


async def database_with(world: World, *properties: tuple[str, str]) -> tuple[str, dict[str, str]]:
    made = await world.owner.client.post(
        f"/projects/{world.general}/databases", json={"title": "Things", "level_rank": 0}
    )
    url = f"/databases/{made.json()['id']}"
    for name, kind in properties:
        added = await world.owner.client.post(
            f"{url}/properties", json={"name": name, "type": kind}
        )
        assert added.is_success, added.text
    found = (await world.owner.client.get(url)).json()
    return url, {prop["name"]: prop["id"] for prop in found["properties"]}


async def add(world: World, url: str, title: str, values: dict) -> str:
    row = await world.owner.client.post(f"{url}/rows", json={"title": title, "values": values})
    assert row.is_success, row.text
    return row.json()["id"]


async def groups(world: World, url: str, prop: str, **config) -> dict:
    """The titles in each group, which must agree with its count and its calculation."""
    view = await world.owner.client.post(
        f"{url}/views",
        json={"name": "By", "layout": "table", "config": {"group_by": prop, **config}},
    )
    assert view.is_success, view.text
    query = {"view_id": view.json()["id"]}
    listed = (await world.owner.client.post(f"{url}/query", json=query)).json()["groups"]
    counted = await world.owner.client.post(
        f"{url}/calculations", json={**query, "calculations": {prop: "count"}}
    )
    assert counted.is_success, counted.text
    found = {}
    for group, calculated in zip(listed, counted.json()["groups"], strict=True):
        rows = await world.owner.client.post(
            f"{url}/query", json={**query, "group": {"key": group["key"]}}
        )
        titles = [row["title"] for row in rows.json()["rows"]]
        assert len(titles) == group["count"] == calculated["results"][0]["value"]
        found[group["key"]] = titles
    return found


async def test_dates_are_grouped_by_the_days_of_the_workspace(world: World) -> None:
    await set_calls(world.owner, world.acme, time_zone="Europe/Rome")
    url, props = await database_with(world, ("When", "date"))
    when = props["When"]
    await add(world, url, "eve", {when: {"start": "2026-12-31"}})
    # Half past midnight of the first of January in Rome.
    await add(world, url, "new year", {when: {"start": "2026-12-31T23:30:00+00:00"}})
    await add(world, url, "never", {})
    assert await groups(world, url, when) == {
        None: ["never"],
        "2026-12": ["eve"],
        "2027-01": ["new year"],
    }
    assert set(await groups(world, url, when, group_dates_by="day")) == {
        None,
        "2026-12-31",
        "2027-01-01",
    }
    assert set(await groups(world, url, when, group_dates_by="week")) == {None, "2026-12-28"}
    assert set(await groups(world, url, when, group_dates_by="year")) == {None, "2026", "2027"}
    january = {"property": when, "operator": "equals", "value": "2027-01-01"}
    answer = await world.owner.client.post(f"{url}/query", json={"filter": january})
    assert [row["title"] for row in answer.json()["rows"]] == ["new year"]


async def test_numbers_texts_and_checkboxes_are_grouped_by_value(world: World) -> None:
    url, props = await database_with(
        world, ("Size", "number"), ("City", "text"), ("Paid", "checkbox"), ("Made", "created_time")
    )
    size, city, paid = props["Size"], props["City"], props["Paid"]
    await add(world, url, "a", {size: 10, city: "Turin", paid: True})
    await add(world, url, "b", {size: 2.5, city: " Turin "})
    await add(world, url, "c", {size: 10, city: "Aosta"})
    await add(world, url, "d", {})
    assert await groups(world, url, size) == {None: ["d"], "2.5": ["b"], "10": ["a", "c"]}
    assert await groups(world, url, city) == {None: ["d"], "Aosta": ["c"], "Turin": ["a", "b"]}
    assert await groups(world, url, paid) == {"false": ["b", "c", "d"], "true": ["a"]}
    made = await groups(world, url, props["Made"], group_dates_by="year")
    assert [titles for titles in made.values() if titles] == [["a", "b", "c", "d"]]


async def test_a_condition_on_a_period(world: World) -> None:
    url, props = await database_with(world, ("When", "date"))
    when = props["When"]
    today = datetime.now(UTC).date().isoformat()
    await add(world, url, "today", {when: {"start": today}})
    await add(world, url, "long ago", {when: {"start": "2001-05-05"}})
    for period, expected in (("this_year", ["today"]), ("past_7_days", ["today"])):
        leaf = {"property": when, "operator": "is_within", "value": period}
        answer = await world.owner.client.post(f"{url}/query", json={"filter": leaf})
        assert [row["title"] for row in answer.json()["rows"]] == expected
    for wrong in ("someday", "past_0_days", "2026-01-01", None):
        leaf = {"property": when, "operator": "is_within", "value": wrong}
        refused = await world.owner.client.post(f"{url}/query", json={"filter": leaf})
        assert refused.status_code == 422


@pytest.mark.parametrize(
    ("period", "first", "last"),
    [
        ("this_week", "2026-12-21", "2026-12-27"),
        ("next_week", "2026-12-28", "2027-01-03"),
        ("last_month", "2026-11-01", "2026-11-30"),
        ("next_month", "2027-01-01", "2027-01-31"),
        ("last_year", "2025-01-01", "2025-12-31"),
        ("past_30_days", "2026-11-24", "2026-12-23"),
        ("next_1_days", "2026-12-23", "2026-12-23"),
    ],
)
def test_the_days_of_a_period(period: str, first: str, last: str) -> None:
    days = period_days(period, date(2026, 12, 23))
    assert days == (date.fromisoformat(first), date.fromisoformat(last))


async def test_a_query_can_group_dates_unlike_its_view(world: World) -> None:
    url, props = await database_with(world, ("When", "date"))
    when = props["When"]
    await add(world, url, "march", {when: {"start": "2026-03-05"}})
    view = await world.owner.client.post(
        f"{url}/views", json={"name": "By", "layout": "table", "config": {"group_by": when}}
    )
    asked = {"view_id": view.json()["id"], "group_by": when, "group_dates_by": "year"}
    by_year = (
        await world.owner.client.post(f"{url}/query", json={**asked, "group": {"key": "2026"}})
    ).json()
    assert [row["title"] for row in by_year["rows"]] == ["march"]
    assert "2026" in [group["key"] for group in by_year["groups"]]
    counted = await world.owner.client.post(
        f"{url}/calculations", json={**asked, "calculations": {when: "count"}}
    )
    assert "2026" in [group["key"] for group in counted.json()["groups"]]
    wrong = await world.owner.client.post(f"{url}/query", json={**asked, "group_dates_by": "hour"})
    assert wrong.status_code == 422
