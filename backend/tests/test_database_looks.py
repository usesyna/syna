"""How a view and its cells look: bars, frozen columns, colors, and relations to one row."""

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .test_database_groups_by_value import add, database_with


async def rows_of(world: World, url: str, view: str) -> dict[str, dict]:
    result = await world.owner.client.post(f"{url}/query", json={"view_id": view})
    assert result.is_success, result.text
    return {row["title"]: row for row in result.json()["rows"]}


async def test_numbers_can_be_drawn_against_a_target(world: World) -> None:
    url, props = await database_with(world, ("Done", "number"))
    path = f"{url}/properties/{props['Done']}"

    async def set_config(config: dict) -> tuple[int, dict]:
        answer = await world.owner.client.patch(path, json={"config": config})
        schema = (await world.owner.client.get(url)).json()["properties"]
        return answer.status_code, next(p["config"] for p in schema if p["id"] == props["Done"])

    status, config = await set_config({"show_as": "bar"})
    assert (status, config["show_as"], config["target"]) == (200, "bar", 100)
    status, config = await set_config({"show_as": "ring", "target": 40})
    assert (status, config["show_as"], config["target"]) == (200, "ring", 40)
    assert (await set_config({"target": 0}))[0] == 422
    assert (await set_config({"show_as": "pie"}))[0] == 422
    status, config = await set_config({"show_as": "number"})
    assert status == 200
    assert not {"show_as", "target"} & config.keys()


async def test_calculated_numbers_are_drawn_against_a_target_too(api: Api, world: World) -> None:
    url, _ = await database_with(world, ("Done", "number"))
    database = url.rsplit("/", 1)[1]
    made = await world.owner.client.post(
        f"{url}/properties",
        json={"name": "Share", "type": "formula", "config": {"expression": 'prop("Done") * 2'}},
    )
    assert made.is_success, made.text

    async def share() -> dict:
        schema = (await world.owner.client.get(url)).json()["properties"]
        return next(p["config"] for p in schema if p["name"] == "Share")

    async with connect((await api.token(world.owner))[1]["token"]) as client:
        await ok(
            client,
            "update_property",
            database_id=database,
            property="Share",
            config={"show_as": "bar", "target": 50},
        )
        saved = await share()
        assert (saved["show_as"], saved["target"]) == ("bar", 50)
        assert saved["expression"]
        # A setting that would not be kept is refused, never answered with an "ok".
        for name, config in (("Done", {"look": "bar"}), ("Share", {"format": "percent"})):
            refused = await call(
                client, "update_property", database_id=database, property=name, config=config
            )
            assert refused.error is not None
    assert await share() == saved


async def test_rows_and_cells_take_the_first_color_that_matches(world: World) -> None:
    url, props = await database_with(world, ("Amount", "number"), ("Note", "text"))
    amount, note = props["Amount"], props["Note"]
    await add(world, url, "big", {amount: 100})
    await add(world, url, "mid", {amount: 20, note: "ask"})
    await add(world, url, "none", {})
    colors = [
        {"property": amount, "operator": "greater_than", "value": 50, "color": "red"},
        {"property": amount, "operator": "greater_than", "value": 10, "color": "yellow"},
        {"property": note, "operator": "is_not_empty", "color": "blue", "target": note},
    ]
    made = await world.owner.client.post(
        f"{url}/views",
        json={"name": "Hot", "layout": "table", "config": {"colors": colors, "frozen": amount}},
    )
    assert made.is_success, made.text
    view = made.json()
    assert view["config"]["frozen"] == amount
    rows = await rows_of(world, url, view["id"])
    assert rows["big"]["colors"] == {"row": "red"}
    assert rows["mid"]["colors"] == {"row": "yellow", note: "blue"}
    assert rows["none"]["colors"] is None

    for wrong in (
        {"color": "teal"},
        {"color": "default"},
        {"operator": "contains"},
        {"target": "nothing"},
    ):
        refused = await world.owner.client.patch(
            f"/database-views/{view['id']}", json={"config": {"colors": [{**colors[0], **wrong}]}}
        )
        assert refused.status_code == 422, wrong

    # What the view says of a deleted property waits for it to come back.
    assert (await world.owner.client.delete(f"{url}/properties/{amount}")).is_success
    rows = await rows_of(world, url, view["id"])
    assert rows["big"]["colors"] is None
    assert rows["mid"]["colors"] == {note: "blue"}


async def test_colors_follow_formulas_and_never_name_related_rows(world: World) -> None:
    url, props = await database_with(world, ("Amount", "number"))
    formula = await world.owner.client.post(
        f"{url}/properties",
        json={"name": "Twice", "type": "formula", "config": {"expression": 'prop("Amount") * 2'}},
    )
    assert formula.is_success, formula.text
    linked = await world.owner.client.post(
        f"{url}/properties",
        json={"name": "Next", "type": "relation", "config": {"database_id": url.split("/")[-1]}},
    )
    assert linked.is_success, linked.text
    schema = {p["name"]: p["id"] for p in (await world.owner.client.get(url)).json()["properties"]}
    row = await add(world, url, "a", {props["Amount"]: 30})
    rule = {"property": schema["Twice"], "operator": "equals", "value": 60, "color": "green"}
    view = await world.owner.client.post(
        f"{url}/views", json={"name": "F", "layout": "table", "config": {"colors": [rule]}}
    )
    assert view.is_success, view.text
    assert (await rows_of(world, url, view.json()["id"]))["a"]["colors"] == {"row": "green"}
    naming = {"property": schema["Next"], "operator": "contains", "value": row, "color": "green"}
    refused = await world.owner.client.patch(
        f"/database-views/{view.json()['id']}", json={"config": {"colors": [naming]}}
    )
    assert refused.status_code == 422


async def test_a_relation_can_take_one_row_only(world: World) -> None:
    jobs, _ = await database_with(world, ("Amount", "number"))
    clients, _ = await database_with(world, ("Amount", "number"))
    made = await world.owner.client.post(
        f"{jobs}/properties",
        json={
            "name": "Client",
            "type": "relation",
            "config": {
                "database_id": clients.split("/")[-1],
                "two_way": True,
                "single": True,
                "related_property_name": "Jobs",
            },
        },
    )
    assert made.is_success, made.text
    client = {p["name"]: p for p in (await world.owner.client.get(jobs)).json()["properties"]}[
        "Client"
    ]
    assert client["config"]["single"] is True
    back = client["config"]["related_property_id"]
    acme = await add(world, clients, "acme", {})
    beta = await add(world, clients, "beta", {})
    two = await world.owner.client.post(
        f"{jobs}/rows", json={"title": "x", "values": {client["id"]: [acme, beta]}}
    )
    assert two.status_code == 422
    job = await add(world, jobs, "job", {client["id"]: [acme]})

    async def link(row: str, value: list[str]) -> int:
        version = (await world.owner.client.get(f"/database-rows/{row}")).json()["version"]
        answer = await world.owner.client.patch(
            f"/database-rows/{row}", json={"base_version": version, "values": {back: value}}
        )
        return answer.status_code

    # From the other side too: the job already has its client.
    assert await link(beta, [job]) == 422
    assert await link(acme, []) == 200
    assert await link(beta, [job]) == 200
