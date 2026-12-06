"""Suggestions for what waits, and rules worth adding, from where similar items went."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from .conftest import World
from .connection_fakes import Scenario, install, item
from .search_support import run_jobs
from .test_connections_engine import sync
from .test_connections_routing import add_rule, create_instance, held


def _infra(n: int, repository: str = "acme/infra"):
    return item(n, metadata={"repository": repository})


async def _waiting(client, connection_id: uuid.UUID) -> dict[str, dict]:
    response = await client.get(f"/connections/{connection_id}/unrouted-items")
    assert response.status_code == 200, response.text
    return {row["external_id"]: row for row in response.json()}


async def _file(client, row: dict, project_id: str, level_rank: int | None = None) -> None:
    response = await client.post(
        f"/unrouted-items/{row['id']}/file",
        json={"project_id": project_id, "level_rank": level_rank},
    )
    assert response.status_code == 200, response.text


async def test_what_waits_is_suggested_where_items_of_the_same_field_went(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1), _infra(2), _infra(3), _infra(4, "acme/web")]]))
    connection_id = await create_instance(world)
    await sync(connection_id)

    waiting = await _waiting(world.owner.client, connection_id)
    assert waiting["1"]["fields"] == {"repository": "acme/infra"}
    # Nothing of that repository is anywhere yet: no suggestion.
    assert (waiting["1"]["suggestion"], waiting["1"]["manageable"]) == (None, True)

    await _file(world.owner.client, waiting["1"], world.secret, 20)
    await _file(world.owner.client, waiting["2"], world.secret, 20)

    waiting = await _waiting(world.owner.client, connection_id)
    suggestion = waiting["3"]["suggestion"]
    assert suggestion == {
        "workspace_id": world.acme,
        "project_id": world.secret,
        # Never below the level the others have there.
        "level_rank": 20,
        "field": "repository",
        "value": "acme/infra",
        "count": 2,
    }
    assert waiting["4"]["suggestion"] is None
    # A suggestion files nothing.
    assert set(await held(db)) == {"3", "4"}


async def test_a_suggestion_never_goes_below_the_project_level(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1), _infra(2)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    waiting = await _waiting(world.owner.client, connection_id)
    await _file(world.owner.client, waiting["1"], world.general, 10)
    response = await world.owner.client.patch(
        f"/projects/{world.general}", json={"default_level_rank": 20}
    )
    assert response.status_code == 200, response.text

    suggestion = (await _waiting(world.owner.client, connection_id))["2"]["suggestion"]

    assert (suggestion["project_id"], suggestion["level_rank"]) == (world.general, 20)


async def test_rules_are_suggested_from_what_waits_until_one_takes_it(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[_infra(1), _infra(2), _infra(3), _infra(4, "acme/web")]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    url = f"/connections/{connection_id}/routing-rules/suggestions"
    assert (await world.owner.client.get(url)).json() == []
    waiting = await _waiting(world.owner.client, connection_id)
    await _file(world.owner.client, waiting["1"], world.secret, 20)

    suggested = (await world.owner.client.get(url)).json()

    assert [(found["conditions"]["fields"], found["waiting"]) for found in suggested] == [
        ({"repository": ["acme/infra"]}, 2)
    ]
    found = suggested[0]
    assert (found["suggestion"]["project_id"], found["suggestion"]["level_rank"]) == (
        world.secret,
        20,
    )
    # Only who manages the connection sees them.
    assert (await world.admin.client.get(url)).status_code == 404

    rule = await add_rule(
        world.owner,
        connection_id,
        conditions=found["conditions"],
        project_id=found["suggestion"]["project_id"],
        level_rank=found["suggestion"]["level_rank"],
    )
    assert rule["state"] == "active"
    await run_jobs()

    assert set(await held(db)) == {"4"}
    assert (await world.owner.client.get(url)).json() == []
