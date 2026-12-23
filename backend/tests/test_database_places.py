"""Places: how they are written, looked up and put on a map."""

import httpx
import pytest

from syna.config import get_settings
from syna.databases import places
from syna.databases.properties import Property, PropertyType, clean_value, split_place

from .conftest import Api, World
from .database_support import add_property, create_database, create_row, get_row, run_query, titles
from .mcp_support import connect, ok
from .test_llm import set_ceiling

PLACE = Property("p", "Where", PropertyType.PLACE)


@pytest.mark.parametrize(
    ("written", "stored"),
    [
        ("  Torino ", "Torino"),
        ("Torino (45.0703, 7.6869)", "Torino (45.07030, 7.68690)"),
        ("Caffè (centro) (45.07,7.68)", "Caffè (centro) (45.07000, 7.68000)"),
        ("45.07, 7.68", "(45.07000, 7.68000)"),
        ("Via Roma 12, 10121", "Via Roma 12, 10121"),
        ("Santiago (-33.45, -70.66)", "Santiago (-33.45000, -70.66000)"),
        (" ", None),
    ],
)
def test_a_place_is_text_with_its_coordinates(written: str, stored: str | None) -> None:
    assert clean_value(PLACE, written) == stored
    if stored:
        # Written again as it is read, it stays the same.
        assert clean_value(PLACE, stored) == stored


@pytest.mark.parametrize("written", ["Nowhere (91.0, 0.0)", "Nowhere (0.0, 181.0)", "x" * 301, 7])
def test_a_place_off_the_earth_is_refused(written) -> None:
    with pytest.raises(Exception, match=r"Where|latitude"):
        clean_value(PLACE, written)


def test_the_name_and_the_coordinates_are_told_apart() -> None:
    assert split_place("Caffè (45.07000, 7.68000)") == ("Caffè", 45.07, 7.68)
    assert split_place("Caffè (centro)") == ("Caffè (centro)", None, None)


@pytest.fixture
def geocoder(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    asked: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        if request.url.params["q"] == "broken":
            return httpx.Response(500)
        return httpx.Response(
            200,
            json=[
                {"lat": "45.0703", "lon": "7.6869", "display_name": "Torino, Italia"},
                {"lat": "not a number", "lon": "7", "display_name": "Nowhere"},
            ],
        )

    monkeypatch.setattr(get_settings(), "geocoder_url", "https://geocoder.test/search")
    monkeypatch.setattr(places, "transport", httpx.MockTransport(answer))
    places._cache.clear()
    places.throttle.clear()
    return asked


async def test_an_address_is_looked_up_once(world: World, geocoder: list[httpx.Request]) -> None:
    sites = await create_database(world.editor, world.general, "Sites")
    url = f"/databases/{sites['id']}/places"
    for _ in range(2):
        found = await world.editor.client.get(url, params={"query": "Torino", "language": "it"})
        assert found.status_code == 200, found.text
        assert found.json() == [{"name": "Torino, Italia", "lat": 45.0703, "lng": 7.6869}]
    [request] = geocoder
    assert request.headers["accept-language"] == "it"
    assert world.editor.id.hex not in str(request.url) + str(request.headers)
    assert (await world.editor.client.get(url, params={"query": "broken"})).status_code == 502
    refused = await world.viewer.client.get(url, params={"query": "Torino"})
    assert refused.status_code in (403, 404)


async def test_the_ceiling_and_the_operator_can_keep_addresses_in(
    world: World, geocoder: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    sites = await create_database(world.editor, world.general, "Sites")
    url = f"/databases/{sites['id']}/places"
    await set_ceiling(world, 0)
    assert (await world.editor.client.get(url, params={"query": "Torino"})).status_code == 403
    monkeypatch.setattr(get_settings(), "geocoder_url", "")
    assert (await world.editor.client.get(url, params={"query": "Torino"})).status_code == 409
    assert (await world.editor.client.get("/instance")).json()["maps"]["search"] is False
    monkeypatch.setattr(get_settings(), "map_tiles_url", "")
    assert (await world.editor.client.get("/instance")).json()["maps"] is None
    assert not geocoder


async def test_a_map_view_and_its_place_through_an_agent(
    api: Api, world: World, geocoder: list[httpx.Request]
) -> None:
    editor = world.editor
    sites = await create_database(editor, world.general, "Sites")
    where = await add_property(editor, sites, "Where", "place")
    await create_row(editor, sites, "Rome", values={where["id"]: "Roma"})
    async with connect((await api.token(editor))[1]["token"]) as client:
        found = await ok(client, "find_place", database_id=sites["id"], query="Torino")
        [value] = found.data["places"]
        await ok(
            client,
            "create_rows",
            database_id=sites["id"],
            rows=[{"title": "Office", "values": {"Where": value}}],
        )
        view = await ok(
            client,
            "create_view",
            database_id=sites["id"],
            name="Map",
            layout="map",
            config={"place_property": "Where"},
        )
    assert view.data["view"]["config"]["place_property"] == where["id"]
    office = next(
        row for row in (await run_query(editor, sites))["rows"] if row["title"] == "Office"
    )
    assert (await get_row(editor, office))["values"][where["id"]] == (
        "Torino, Italia (45.07030, 7.68690)"
    )
    matching = {"property": where["id"], "operator": "contains", "value": "torino"}
    assert await titles(editor, sites, filter={"and": [matching]}) == ["Office"]
    # Turned into text and back, a place keeps its coordinates.
    url = f"/databases/{sites['id']}/properties/{where['id']}/convert"
    for kind in ("text", "place"):
        turned = await editor.client.post(url, json={"type": kind})
        assert turned.status_code == 200, turned.text
    assert (await get_row(editor, office))["values"][where["id"]].endswith("(45.07030, 7.68690)")
