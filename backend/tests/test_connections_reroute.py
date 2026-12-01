"""Re-routing what a connection already imported after its rules change."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.connections.models import RouteState

from .conftest import World
from .connection_fakes import Scenario, install, item, items_of
from .test_connections_engine import connect, sync
from .test_connections_routing import add_rule, set_state


async def plan(actor, connection_id) -> dict:
    response = await actor.client.get(f"/connections/{connection_id}/reroute")
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_changed_rule_proposes_moving_what_it_now_takes_in_the_same_workspace(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(
        monkeypatch,
        Scenario(
            pages=[
                [
                    item(1, labels=("ops",)),
                    item(2, type="comment", labels=("ops",), parent_external_id="1"),
                    item(3, labels=("web",)),
                    item(4),
                ]
            ]
        ),
    )
    connection_id = await connect(db, world)
    await sync(connection_id)
    before = await items_of(db, connection_id)
    assert {str(stored.project_id) for stored in before.values()} == {world.general}
    assert (await plan(world.owner, connection_id))["groups"] == []

    await add_rule(
        world.owner,
        connection_id,
        conditions={"labels": ["ops"]},
        project_id=world.secret,
        level_rank=20,
    )
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["web"]}, project_id=world.other_general
    )

    proposed = await plan(world.owner, connection_id)

    # The comment follows its issue: only top-level items are proposed.
    assert proposed["checked"] == 3
    assert proposed["elsewhere"] == 1
    assert (proposed["more"], proposed["kept"]) == (0, 0)
    [group] = proposed["groups"]
    assert (group["source_project_id"], group["target_project_id"]) == (
        world.general,
        world.secret,
    )
    assert (group["workspace_id"], group["level_rank"]) == (world.acme, 20)
    assert group["item_ids"] == [str(before["1"].id)]
    assert group["examples"] == ["Item 1"]

    # Moved with the move of imported items, its tree and its audit entry.
    response = await world.owner.client.post(
        f"/projects/{group['source_project_id']}/memory/items/move",
        json={
            "item_ids": group["item_ids"],
            "target_project_id": group["target_project_id"],
            "level_rank": group["level_rank"],
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"moved": 2}
    after = await items_of(db, connection_id)
    for external_id in ("1", "2"):
        assert (str(after[external_id].project_id), after[external_id].level_rank) == (
            world.secret,
            20,
        )
    assert str(after["3"].project_id) == world.general
    event = await db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "project.moved_imported_items",
            AuditEvent.target_id == world.general,
        )
    )
    assert event is not None
    assert (event.details["moved"], event.details["level_rank"]) == (2, 20)

    assert (await plan(world.owner, connection_id))["groups"] == []


async def test_what_no_rule_takes_any_more_goes_back_to_the_connections_project(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",)), item(2)]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )
    await sync(connection_id)
    stored = await items_of(db, connection_id)
    assert str(stored["1"].project_id) == world.secret

    response = await world.owner.client.patch(
        f"/connections/{connection_id}/routing-rules/{rule['id']}",
        json={"conditions": {"labels": ["infra"]}},
    )
    assert response.status_code == 200, response.text

    [group] = (await plan(world.owner, connection_id))["groups"]
    assert (group["source_project_id"], group["target_project_id"]) == (
        world.secret,
        world.general,
    )
    assert (group["item_ids"], group["level_rank"]) == ([str(stored["1"].id)], 10)


async def test_what_a_rule_that_cannot_file_takes_stays_where_it_is(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    await sync(connection_id)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )
    for state in (RouteState.PENDING, RouteState.PAUSED):
        await set_state(db, rule, state)

        proposed = await plan(world.owner, connection_id)

        assert (proposed["groups"], proposed["kept"]) == ([], 1)


async def test_only_what_the_caller_may_move_is_proposed(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    await sync(connection_id)
    await add_rule(
        world.owner,
        connection_id,
        conditions={"labels": ["ops"]},
        project_id=world.secret,
        level_rank=30,
    )

    # The admin of Acme reads the item but is cleared up to 20 only.
    assert len((await plan(world.owner, connection_id))["groups"]) == 1
    proposed = await plan(world.admin, connection_id)
    assert (proposed["checked"], proposed["groups"], proposed["kept"]) == (1, [], 1)


async def test_the_plan_is_for_who_manages_the_connection(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await connect(db, world)

    response = await world.editor.client.get(f"/connections/{connection_id}/reroute")

    assert response.status_code == 403, response.text
