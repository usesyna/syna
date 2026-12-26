"""Routing rules: where the new items of a connection go, and who may decide it."""

import asyncio
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from httpx import Response
from pydantic import ValidationError
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk import ItemUpsert

from syna import permissions
from syna.audiences.models import AudienceMember
from syna.backup import alembic_config
from syna.connections import engine, service, tasks
from syna.connections.models import (
    Connection,
    ConnectionScope,
    ConnectionState,
    RestrictedItem,
    RestrictionState,
    RoutedItem,
    RouteState,
    RouteVia,
    RoutingRule,
    UnroutedItem,
)
from syna.connections.routing import Glob, Matcher, RouteConditions
from syna.memory.content import Author, SourceItem
from syna.memory.models import MemoryItem
from syna.workspaces import trash
from syna.workspaces.models import Role, Workspace, WorkspaceMember

from .conftest import Actor, World, wait_for_waiters
from .connection_fakes import TOKEN, Scenario, install, item, items_of, load
from .migration_support import run_migration
from .search_support import run_jobs
from .test_connections_engine import connect, sync

# --- Conditions -------------------------------------------------------------


@pytest.mark.parametrize(
    ("conditions", "matched"),
    [
        ({}, True),
        ({"labels": ["OPS"]}, True),
        ({"labels": ["infra"]}, False),
        ({"fields": {"repository": ["acme/syna-*"]}}, True),
        ({"fields": {"repository": ["acme/other"]}}, False),
        ({"fields": {"participants": ["ada*"]}}, True),
        ({"fields": {"private": ["false"]}}, True),
        ({"fields": {"missing": ["*"]}}, False),
        ({"authors": ["*@acme.com"]}, True),
        ({"authors": ["Grace"]}, False),
        ({"item_types": ["issue", "pull_request"]}, True),
        ({"text_contains": "the CACHE"}, True),
        ({"text_contains": "roll*"}, False),
        ({"labels": ["ops"], "fields": {"repository": ["acme/other"]}}, False),
    ],
)
def test_every_condition_must_hold_and_any_of_its_values_will_do(
    conditions: dict, matched: bool
) -> None:
    source = SourceItem(
        external_id="1",
        type="issue",
        title="Deploy notes",
        body="Rolled out the cache.",
        labels=("ops", "backend"),
        author=Author(name="Ada", external_id="ada@acme.com"),
        metadata={
            "repository": "Acme/Syna-Web",
            "participants": ["Ada Lovelace", "Bob"],
            "private": False,
        },
    )
    assert Matcher.of(conditions).matches(source) is matched


@pytest.mark.parametrize(
    ("pattern", "text", "matched"),
    [
        ("syna", "syna", True),
        ("syna", "synapse", False),
        ("syna-*", "syna-", True),
        ("syna-*", "syna-web", True),
        ("*-web", "syna-web", True),
        ("a*a", "a", False),
        ("a*a", "aa", True),
        ("*a*b*", "xxaxxbxx", True),
        ("*a*b*", "xxbxxaxx", False),
        ("a**b", "ab", True),
        ("*", "", True),
    ],
)
def test_a_wildcard_stands_for_any_text(pattern: str, text: str, matched: bool) -> None:
    assert Glob.of(pattern).fullmatch(text) is matched


def test_a_wildcard_pattern_never_backtracks() -> None:
    glob = Glob.of("*a" * 99 + "*b")
    started = time.perf_counter()
    assert not glob.fullmatch("a" * 100_000)
    assert time.perf_counter() - started < 1


def test_conditions_refuse_what_they_do_not_know() -> None:
    with pytest.raises(ValidationError):
        RouteConditions.model_validate({"label": ["ops"]})
    with pytest.raises(ValidationError):
        RouteConditions.model_validate({"fields": {"a.b": ["x"]}})


# --- Helpers ----------------------------------------------------------------


async def add_rule(actor: Actor, connection_id: uuid.UUID, **payload) -> dict:
    response = await actor.client.post(
        f"/connections/{connection_id}/routing-rules", json=_json(payload)
    )
    assert response.status_code == 201, response.text
    return response.json()


def _json(payload: dict) -> dict:
    return {
        key: str(value) if isinstance(value, uuid.UUID) else value for key, value in payload.items()
    }


async def held(db: AsyncSession) -> dict[str, UnroutedItem]:
    db.expire_all()
    return {row.external_id: row for row in await db.scalars(select(UnroutedItem))}


async def set_state(db: AsyncSession, rule: dict, state: RouteState) -> None:
    await db.execute(
        update(RoutingRule).where(RoutingRule.id == uuid.UUID(rule["id"])).values(state=state)
    )
    await db.commit()


async def seen(db: AsyncSession, rule: dict) -> dict[str, str]:
    """The revision of the rule as it is now: a decision on it names the one it saw."""
    updated_at = await db.scalar(
        select(RoutingRule.updated_at).where(RoutingRule.id == uuid.UUID(rule["id"]))
    )
    assert updated_at is not None
    return {"expected_updated_at": updated_at.isoformat()}


async def instance_connection(
    db: AsyncSession, world: World, workspace_id: str | None = None
) -> uuid.UUID:
    """An active instance connection with Acme as its fallback workspace and no project."""
    connection = Connection(
        workspace_id=uuid.UUID(workspace_id or world.acme),
        project_id=None,
        level_rank=None,
        scope=ConnectionScope.INSTANCE,
        created_by_id=world.owner.id,
        connector_key="fake",
        name="Fake",
        config={},
        hook_id=secrets.token_urlsafe(32),
        state=ConnectionState.ACTIVE,
        cursor={},
        secret_fields=[],
    )
    engine.write_secrets(connection, {"token": TOKEN})
    db.add(connection)
    await db.commit()
    return connection.id


async def create_instance(world: World, **payload) -> uuid.UUID:
    """An instance connection set up and activated through the API by the instance admin."""
    response = await world.owner.client.post(
        "/instance/connections",
        json=_json(
            {
                "connector": "fake",
                "name": "All",
                "workspace_id": world.acme,
                "secrets": {"token": TOKEN},
                **payload,
            }
        ),
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert (created["scope"], created["state"]) == ("instance", "draft")
    connection_id = created["id"]
    response = await world.owner.client.post(f"/connections/{connection_id}/check")
    assert response.json()["ok"] is True, response.text
    response = await world.owner.client.post(f"/connections/{connection_id}/activate")
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "active"
    return uuid.UUID(connection_id)


# --- Routing ----------------------------------------------------------------


async def test_a_connection_without_rules_writes_as_before(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)

    await sync(connection_id)

    stored = (await items_of(db, connection_id))["1"]
    assert (str(stored.project_id), stored.level_rank) == (world.general, 10)
    assert await db.scalar(select(func.count()).select_from(RoutedItem)) == 0


async def test_rules_choose_where_new_items_go_and_the_first_match_wins(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(
        monkeypatch,
        Scenario(
            pages=[
                [
                    item(1, labels=("ops",), metadata={"repository": "acme/syna-web"}),
                    item(2, labels=("ops",)),
                    item(3),
                ]
            ]
        ),
    )
    connection_id = await connect(db, world)
    first = await add_rule(
        world.owner,
        connection_id,
        conditions={"fields": {"repository": ["acme/syna-*"]}},
        project_id=world.secret,
        level_rank=20,
    )
    second = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    assert [first["state"], second["state"]] == ["active", "active"]
    assert [first["position"], second["position"]] == [0, 1]

    run = await sync(connection_id)

    assert (run.created, run.skipped) == (3, 0)
    stored = await items_of(db, connection_id)
    assert (str(stored["1"].project_id), stored["1"].level_rank) == (world.secret, 20)
    assert (str(stored["2"].workspace_id), str(stored["2"].project_id)) == (
        world.other,
        world.other_general,
    )
    assert stored["2"].level_rank == 10
    assert (str(stored["3"].project_id), stored["3"].level_rank) == (world.general, 10)
    log = {row.item_id: row for row in await db.scalars(select(RoutedItem))}
    assert (str(log[stored["1"].id].rule_id), log[stored["1"].id].via) == (
        first["id"],
        RouteVia.RULE,
    )
    assert str(log[stored["2"].id].rule_id) == second["id"]
    assert (log[stored["3"].id].rule_id, log[stored["3"].id].via) == (None, RouteVia.DEFAULT)


async def test_an_imported_item_keeps_its_place_and_children_follow_their_parent(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await connect(db, world)
    await sync(connection_id)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )

    scenario.pages.append(
        [
            item(1, labels=("ops",), title="Renamed"),
            item(2, labels=("ops",)),
            item(3, type="comment", parent_external_id="2"),
        ]
    )
    await sync(connection_id)

    stored = await items_of(db, connection_id)
    assert (stored["1"].title, str(stored["1"].project_id)) == ("Renamed", world.general)
    assert str(stored["2"].project_id) == world.secret
    # The comment matches no rule: it goes where its issue went, attached to it.
    assert str(stored["3"].project_id) == world.secret
    assert stored["3"].parent_id == stored["2"].id
    via = await db.scalar(select(RoutedItem.via).where(RoutedItem.item_id == stored["3"].id))
    assert via is RouteVia.PARENT


async def test_a_restricted_item_goes_to_the_top_level_of_the_workspace_of_its_connection(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",), restricted=True)]]))
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )

    await sync(connection_id)

    stored = (await items_of(db, connection_id))["1"]
    assert (str(stored.project_id), stored.level_rank) == (world.secret, 30)
    routed = await db.scalar(select(RoutedItem.level_rank).where(RoutedItem.item_id == stored.id))
    assert routed == 10


async def test_a_rule_never_takes_a_restricted_item_to_another_workspace(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    # The admin of Acme is cleared up to 20 there: the item is above what they read.
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",), restricted=True)]]))
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )

    await sync(connection_id)

    # It waits in the workspace of the connection for a person who reads it there.
    assert await items_of(db, connection_id) == {}
    waiting = (await held(db))["1"]
    assert (str(waiting.workspace_id), waiting.restricted) == (world.acme, True)

    # The source stops restricting it: it still waits, restricted, until someone decides.
    scenario.pages.append([item(1, labels=("ops",), title="Open now")])
    await sync(connection_id)
    assert await items_of(db, connection_id) == {}
    waiting = (await held(db))["1"]
    assert (waiting.restricted, waiting.item["title"]) == (True, "Open now")


async def test_what_the_source_restricts_later_never_reaches_a_copy_in_another_workspace(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    await sync(connection_id)
    scenario.pages.append([item(1, labels=("ops",), restricted=True, title="Secret plan")])

    run = await sync(connection_id)

    # The copy in Other keeps what it said, at the top level there.
    stored = (await items_of(db, connection_id))["1"]
    assert (str(stored.workspace_id), stored.title, stored.level_rank) == (
        world.other,
        "Item 1",
        30,
    )
    assert run.skipped == 1


async def test_a_restricted_child_never_follows_its_waiting_parent_to_another_workspace(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    # The comment comes first and waits for its issue, which then waits in Other.
    install(
        monkeypatch,
        Scenario(
            pages=[
                [item(2, type="comment", parent_external_id="1", restricted=True)],
                [item(1, labels=("ops",))],
            ]
        ),
    )
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    await set_state(db, rule, RouteState.PENDING)

    await sync(connection_id)

    waiting = await held(db)
    assert str(waiting["1"].workspace_id) == world.other
    assert (str(waiting["2"].workspace_id), waiting["2"].awaiting_parent) == (world.acme, False)


async def test_reordering_rules_changes_which_one_wins(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    secret = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )
    general = await add_rule(
        world.owner,
        connection_id,
        conditions={"labels": ["ops"]},
        project_id=world.general,
        level_rank=20,
    )
    url = f"/connections/{connection_id}/routing-rules/order"

    response = await world.admin.client.put(url, json={"rule_ids": [general["id"]]})
    assert response.status_code == 422
    response = await world.admin.client.put(url, json={"rule_ids": [general["id"], secret["id"]]})
    assert response.status_code == 200, response.text
    assert [rule["id"] for rule in response.json()] == [general["id"], secret["id"]]

    await sync(connection_id)

    stored = (await items_of(db, connection_id))["1"]
    assert (str(stored.project_id), stored.level_rank) == (world.general, 20)
    listed = await world.admin.client.get(f"/connections/{connection_id}/routing-rules")
    assert [rule["id"] for rule in listed.json()] == [general["id"], secret["id"]]


async def test_a_child_follows_its_parent_at_the_stricter_level_while_that_project_is_allowed(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",)), item(2)]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.admin, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    await sync(connection_id)
    # The connection rises to 20: a child of the item filed at 10 goes at 20.
    response = await world.admin.client.patch(
        f"/connections/{connection_id}", json={"level_rank": 20}
    )
    assert response.status_code == 200, response.text
    scenario.pages.append([item(3, type="comment", parent_external_id="2")])
    await sync(connection_id)
    stored = await items_of(db, connection_id)
    assert (stored["2"].level_rank, stored["3"].level_rank) == (10, 20)
    assert str(stored["3"].project_id) == world.general

    # The rule that filed the parent is paused now (below the level of the connection):
    # nothing the connection may still file with goes to General at its level... but
    # the default does, so a child of item 1 still follows it, at 20.
    scenario.pages.append([item(4, type="comment", parent_external_id="1")])
    await sync(connection_id)
    stored = await items_of(db, connection_id)
    assert (str(stored["4"].project_id), stored["4"].level_rank) == (world.general, 20)
    paused = await db.get(RoutingRule, uuid.UUID(rule["id"]), populate_existing=True)
    assert paused.state is RouteState.PAUSED


async def test_a_child_follows_its_parent_at_the_level_of_its_own_rule_in_another_workspace(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(
        monkeypatch,
        Scenario(
            pages=[[item(1, labels=("ops",)), item(2, type="comment", parent_external_id="1")]]
        ),
    )
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    await add_rule(
        world.owner,
        connection_id,
        conditions={"item_types": ["comment"]},
        project_id=world.other_general,
        level_rank=30,
    )

    await sync(connection_id)

    stored = await items_of(db, connection_id)
    assert (str(stored["1"].project_id), stored["1"].level_rank) == (world.general, 10)
    assert (str(stored["2"].project_id), stored["2"].level_rank) == (world.general, 30)


async def test_a_child_whose_own_rule_is_private_waits_rather_than_follow_a_shared_parent(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(
        monkeypatch,
        Scenario(
            pages=[[item(1, labels=("ops",)), item(2, type="comment", parent_external_id="1")]]
        ),
    )
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "fake",
            "name": "Mine",
            "scope": "personal",
            "private": False,
            "secrets": {"token": TOKEN},
        },
    )
    connection_id = uuid.UUID(response.json()["id"])
    await service.activate(db, world.owner.principal, connection_id)
    await db.commit()
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    await add_rule(
        world.owner,
        connection_id,
        conditions={"item_types": ["comment"]},
        project_id=world.other_general,
        private=True,
    )

    await sync(connection_id)

    assert set(await items_of(db, connection_id)) == {"1"}
    waiting = (await held(db))["2"]
    assert (str(waiting.workspace_id), waiting.private) == (world.acme, True)


async def test_a_child_waits_when_its_parent_went_where_nothing_files_any_more(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.admin, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )
    await sync(connection_id)
    assert str((await items_of(db, connection_id))["1"].project_id) == world.secret
    await db.execute(
        update(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == uuid.UUID(world.acme),
            WorkspaceMember.user_id == world.admin.id,
        )
        .values(role=Role.EDITOR, given_role=Role.EDITOR)
    )
    await db.commit()

    scenario.pages.append([item(2, type="comment", parent_external_id="1")])
    await sync(connection_id)

    # Not into Secret, which no rule may file into now, nor elsewhere: it waits.
    assert set(await items_of(db, connection_id)) == {"1"}
    waiting = (await held(db))["2"]
    assert (str(waiting.workspace_id), waiting.awaiting_parent) == (world.acme, False)
    paused = await db.get(RoutingRule, uuid.UUID(rule["id"]), populate_existing=True)
    assert paused.state is RouteState.PAUSED


async def test_a_child_sent_before_its_parent_waits_for_it_and_follows_it(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(
        monkeypatch,
        Scenario(
            pages=[
                [item(2, type="comment", parent_external_id="1")],
                [item(1, labels=("ops",))],
            ]
        ),
    )
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )
    hold = asyncio.Event()
    scenario.hold_at[1] = hold
    task = asyncio.create_task(sync(connection_id))
    await scenario.holding.wait()

    # The comment came first: it waits instead of landing in General.
    assert await items_of(db, connection_id) == {}
    assert (await held(db))["2"].awaiting_parent is True

    hold.set()
    await task

    stored = await items_of(db, connection_id)
    assert (str(stored["1"].project_id), str(stored["2"].project_id)) == (
        world.secret,
        world.secret,
    )
    assert stored["2"].parent_id == stored["1"].id
    assert await held(db) == {}


async def test_an_item_whose_parent_is_a_scope_of_the_source_goes_where_its_rules_say(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(
        monkeypatch,
        Scenario(
            pages=[
                [
                    item(
                        1, parent_external_id="7:repository", parent_is_scope=True, labels=("ops",)
                    ),
                    item(2, parent_external_id="7:repository", parent_is_scope=True),
                ]
            ]
        ),
    )
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )

    await sync(connection_id)

    # A scope is no item: nothing waits for it.
    stored = await items_of(db, connection_id)
    assert (str(stored["1"].project_id), str(stored["2"].project_id)) == (
        world.secret,
        world.general,
    )
    assert await held(db) == {}


async def test_a_child_whose_parent_is_late_waits_for_it_after_a_run_that_went_by(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(
        monkeypatch, Scenario(pages=[[item(2, type="comment", parent_external_id="1")]])
    )
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )

    run = await sync(connection_id)

    # Not in General: its issue may be confidential, and come with the next run.
    assert run.status.value == "succeeded"
    assert await items_of(db, connection_id) == {}
    assert (await held(db))["2"].awaiting_parent is True

    scenario.pages.append([item(1, labels=("ops",))])
    await sync(connection_id)

    stored = await items_of(db, connection_id)
    assert (str(stored["1"].project_id), str(stored["2"].project_id)) == (
        world.secret,
        world.secret,
    )
    assert await held(db) == {}


async def test_a_webhook_child_waits_for_its_parent_or_for_a_person_who_files_it(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch)
    connection_id = await instance_connection(db, world)
    await add_rule(world.owner, connection_id, project_id=world.general)
    connection = await load(db, connection_id)
    writer = await engine.Writer.of(db, connection, datetime.now(UTC))
    await writer.apply(db, ItemUpsert(item(2, type="comment", parent_external_id="1")))
    await db.commit()
    waiting = (await held(db))["2"]
    assert waiting.awaiting_parent is True

    # The sweeper leaves it be: only its parent, or a person, says where it goes.
    await db.execute(update(UnroutedItem).values(updated_at=datetime.now(UTC) - timedelta(days=1)))
    await db.commit()
    await tasks.sweep.func()
    await run_jobs()
    await engine.file_waiting(connection_id)
    assert await items_of(db, connection_id) == {}

    response = await world.owner.client.post(
        f"/unrouted-items/{waiting.id}/file", json={"project_id": world.general}
    )
    assert response.status_code == 200, response.text
    assert str((await items_of(db, connection_id))["2"].project_id) == world.general


async def test_without_rules_left_a_connection_that_routed_keeps_routing(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(
        monkeypatch, Scenario(pages=[[item(1, labels=("ops",)), item(2, labels=("infra",))]])
    )
    connection_id = await connect(db, world)
    other = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    pending = await add_rule(
        world.owner, connection_id, conditions={"labels": ["infra"]}, project_id=world.secret
    )
    await db.execute(
        update(RoutingRule)
        .where(RoutingRule.id == uuid.UUID(pending["id"]))
        .values(state=RouteState.PENDING)
    )
    await db.commit()
    await sync(connection_id)
    assert set(await held(db)) == {"2"}
    for rule in (other, pending):
        response = await world.owner.client.delete(
            f"/connections/{connection_id}/routing-rules/{rule['id']}", params=await seen(db, rule)
        )
        assert response.status_code == 204

    scenario.pages.append([item(1, labels=("ops",), restricted=True), "2"])
    await sync(connection_id)

    # Restricted where it is, in the other workspace, at the top level there.
    stored = (await items_of(db, connection_id))["1"]
    assert (str(stored.workspace_id), stored.level_rank) == (world.other, 30)
    # The source deleted what waited: it does not wait any more.
    assert await held(db) == {}


async def test_a_change_of_the_rules_stops_a_sync_that_runs_with_the_old_ones(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    hold = asyncio.Event()
    scenario = install(
        monkeypatch,
        Scenario(pages=[[item(1, labels=("ops",))], [item(2, labels=("ops",))]], hold_at={1: hold}),
    )
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    task = asyncio.create_task(sync(connection_id))
    await scenario.holding.wait()
    response = await world.owner.client.delete(
        f"/connections/{connection_id}/routing-rules/{rule['id']}", params=await seen(db, rule)
    )
    assert response.status_code == 204
    hold.set()

    run = await task

    assert run.status.value == "interrupted"
    assert set(await items_of(db, connection_id)) == {"1"}
    await sync(connection_id)
    stored = await items_of(db, connection_id)
    assert str(stored["2"].workspace_id) == world.acme


async def test_losing_a_grant_stops_a_sync_filing_through_the_rules_of_that_author(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    hold = asyncio.Event()
    scenario = install(
        monkeypatch,
        Scenario(pages=[[item(1, labels=("ops",))], [item(2, labels=("ops",))]], hold_at={1: hold}),
    )
    connection_id = await connect(db, world)
    await add_rule(
        world.admin,
        connection_id,
        conditions={"labels": ["ops"]},
        project_id=world.general,
        level_rank=20,
    )
    task = asyncio.create_task(sync(connection_id))
    await scenario.holding.wait()
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"role": "editor"}
    )
    assert response.status_code == 200, response.text
    hold.set()

    run = await task

    assert run.status.value == "interrupted"
    assert set(await items_of(db, connection_id)) == {"1"}


async def test_a_restriction_seen_while_an_item_waited_follows_it_into_the_memory(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    newer = datetime(2026, 4, 1, tzinfo=UTC)
    scenario = install(
        monkeypatch,
        Scenario(
            pages=[
                [item(1, labels=("ops",), restricted=True, updated_at=newer, title="Newer")],
                [item(1, labels=("ops",), title="Older")],
            ]
        ),
    )
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )
    await db.execute(
        update(RoutingRule)
        .where(RoutingRule.id == uuid.UUID(rule["id"]))
        .values(state=RouteState.PENDING)
    )
    await db.commit()

    await sync(connection_id)

    # An older version sent later replaces neither the content nor the restriction.
    waiting = (await held(db))["1"]
    assert (waiting.item["title"], waiting.restricted) == ("Newer", True)

    response = await world.owner.client.post(
        f"/connections/{connection_id}/routing-rules/{rule['id']}/accept",
        params=await seen(db, rule),
    )
    assert response.status_code == 200, response.text
    scenario.pages.append([item(1, labels=("ops",), updated_at=newer, title="Newer")])
    await sync(connection_id)

    # Filed restricted, at the top level, and offered for review since the source lifted it.
    stored = (await items_of(db, connection_id))["1"]
    assert (str(stored.project_id), stored.level_rank, stored.title) == (
        world.secret,
        30,
        "Newer",
    )
    state = await db.scalar(select(RestrictedItem.state).where(RestrictedItem.item_id == stored.id))
    assert state is RestrictionState.LIFTED


async def _cut_off(world: World, change: str):
    """Remove, suspend or deactivate the admin of Acme, the author of the rule."""
    url = f"/workspaces/{world.acme}/members/{world.admin.id}"
    if change == "remove":
        return await world.owner.client.delete(url)
    if change == "suspend":
        return await world.owner.client.patch(url, json={"status": "suspended"})
    return await world.owner.client.patch(
        f"/instance/users/{world.admin.id}", json={"is_active": False}
    )


@pytest.mark.parametrize("change", ["remove", "suspend", "deactivate"])
async def test_cutting_off_the_author_of_a_rule_stops_a_sync_filing_through_it(
    db: AsyncSession, world: World, monkeypatch, change: str
) -> None:
    hold = asyncio.Event()
    scenario = install(
        monkeypatch,
        Scenario(pages=[[item(1, labels=("ops",))], [item(2, labels=("ops",))]], hold_at={1: hold}),
    )
    connection_id = await connect(db, world)
    await add_rule(
        world.admin,
        connection_id,
        conditions={"labels": ["ops"]},
        project_id=world.general,
        level_rank=20,
    )
    task = asyncio.create_task(sync(connection_id))
    await scenario.holding.wait()
    response = await _cut_off(world, change)
    assert response.status_code in (200, 204), response.text
    hold.set()

    run = await task

    assert run.status.value == "interrupted"
    assert set(await items_of(db, connection_id)) == {"1"}


@pytest.mark.parametrize("change", ["remove", "suspend", "deactivate"])
async def test_cutting_off_the_author_of_a_rule_waits_for_a_writer_filing_through_it(
    db: AsyncSession, world: World, monkeypatch, change: str
) -> None:
    install(monkeypatch)
    connection_id = await connect(db, world)
    await add_rule(world.admin, connection_id, project_id=world.general, level_rank=20)
    async with engine.SessionLocal() as writer:
        # A webhook delivery writing with the rules as they are: it holds the connection.
        await writer.execute(
            select(Connection).where(Connection.id == connection_id).with_for_update(read=True)
        )
        task = asyncio.create_task(_cut_off(world, change))
        await wait_for_waiters(1)
        assert not task.done()
        await writer.rollback()

    response = await task

    assert response.status_code in (200, 204), response.text


async def test_an_older_unrestricted_version_never_lifts_a_newer_restricted_one_that_waits(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    newer = datetime(2026, 4, 1, tzinfo=UTC)
    scenario = install(
        monkeypatch,
        Scenario(pages=[[item(1, labels=("ops",), restricted=True, updated_at=newer)]]),
    )
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )
    await set_state(db, rule, RouteState.PENDING)
    await sync(connection_id)
    await set_state(db, rule, RouteState.ACTIVE)

    scenario.pages.append([item(1, labels=("ops",), title="Older")])
    await sync(connection_id)

    # Filed with the newer content, which the source restricts: nothing to review.
    stored = (await items_of(db, connection_id))["1"]
    assert (stored.title, stored.level_rank) == ("Item 1", 30)
    state = await db.scalar(select(RestrictedItem.state).where(RestrictedItem.item_id == stored.id))
    assert state is RestrictionState.RESTRICTED


async def test_an_item_lifted_while_it_waited_is_offered_for_review_once_filed(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    newer = datetime(2026, 4, 1, tzinfo=UTC)
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",), restricted=True)]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )
    await set_state(db, rule, RouteState.PENDING)
    await sync(connection_id)
    scenario.pages.append([item(1, labels=("ops",), updated_at=newer)])
    await sync(connection_id)
    waiting = (await held(db))["1"]
    assert (waiting.restricted, waiting.source_restricted) == (True, False)

    response = await world.owner.client.post(
        f"/connections/{connection_id}/routing-rules/{rule['id']}/accept",
        params=await seen(db, rule),
    )
    assert response.status_code == 200, response.text
    await run_jobs()

    # Filed at the top level, and offered for review since the latest version is open.
    stored = (await items_of(db, connection_id))["1"]
    assert stored.level_rank == 30
    state = await db.scalar(select(RestrictedItem.state).where(RestrictedItem.item_id == stored.id))
    assert state is RestrictionState.LIFTED


async def test_accepting_a_rule_files_what_waits_for_it_without_a_new_event(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",)), item(2)]]))
    connection_id = await instance_connection(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    await db.execute(
        update(RoutingRule)
        .where(RoutingRule.id == uuid.UUID(rule["id"]))
        .values(state=RouteState.PENDING)
    )
    await db.commit()
    await sync(connection_id)
    assert set(await held(db)) == {"1", "2"}

    response = await world.owner.client.post(
        f"/connections/{connection_id}/routing-rules/{rule['id']}/accept",
        params=await seen(db, rule),
    )
    assert response.status_code == 200, response.text
    # A rule into another workspace takes item 2: it waits in Acme, so it stays there.
    await add_rule(world.owner, connection_id, project_id=world.other_general)
    await run_jobs()

    assert set(await items_of(db, connection_id)) == {"1"}
    assert str((await items_of(db, connection_id))["1"].project_id) == world.general
    assert set(await held(db)) == {"2"}


async def test_filing_what_waits_goes_on_past_items_that_keep_waiting(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    # One page, so one transaction, per item: they start waiting in this order.
    install(monkeypatch, Scenario(pages=[[item(1)], [item(2)], [item(3, labels=("ops",))]]))
    monkeypatch.setattr(engine, "FILE_BATCH", 2)
    connection_id = await instance_connection(db, world)
    await sync(connection_id)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    assert rule["state"] == "active"

    # The first batch keeps waiting; the next call starts after it.
    filed, cursor = await engine.file_waiting(connection_id)
    assert (filed, cursor is not None) == (0, True)
    filed, cursor = await engine.file_waiting(connection_id, after=cursor)
    assert (filed, cursor) == (1, None)
    assert set(await items_of(db, connection_id)) == {"3"}
    assert set(await held(db)) == {"1", "2"}


async def test_the_job_that_files_what_waits_goes_through_every_batch(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1)], [item(2)], [item(3, labels=("ops",))]]))
    monkeypatch.setattr(engine, "FILE_BATCH", 1)
    connection_id = await instance_connection(db, world)
    await sync(connection_id)

    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    await run_jobs()

    assert set(await items_of(db, connection_id)) == {"3"}


async def test_what_waits_is_forgotten_when_the_source_stops_sending_it(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await instance_connection(db, world)
    await sync(connection_id)
    await db.execute(
        update(UnroutedItem).values(
            last_seen_at=datetime.now(UTC) - tasks.UNROUTED_RETENTION - timedelta(days=1)
        )
    )
    await db.commit()

    await tasks.prune.func()

    assert await held(db) == {}


async def test_writers_of_one_item_take_turns(db: AsyncSession, world: World, monkeypatch) -> None:
    install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await instance_connection(db, world)
    key = f"connection-item:{connection_id}:1"
    async with engine.SessionLocal() as other:
        await other.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
        task = asyncio.create_task(sync(connection_id))
        await wait_for_waiters(1)
        assert not task.done()
        await other.rollback()
    await task
    assert set(await held(db)) == {"1"}


async def test_an_action_on_a_routed_item_needs_an_editor_of_the_project_it_is_in(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",)), item(2)]]))
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    await sync(connection_id)
    url = f"/connections/{connection_id}/actions/comment"

    # The editor of Acme reads the item filed in Other, where they are a viewer.
    response = await world.editor.client.post(url, json={"input": {"item": "1", "text": "Hi"}})
    assert response.status_code == 403, response.text
    assert scenario.actions_run == []
    response = await world.editor.client.post(url, json={"input": {"item": "2", "text": "Hi"}})
    assert response.status_code == 200, response.text
    response = await world.owner.client.post(url, json={"input": {"item": "1", "text": "Hi"}})
    assert response.status_code == 200, response.text
    assert scenario.actions_run == ["comment on 2", "comment on 1"]


async def test_history_details_need_a_reader_of_every_place_the_rules_file_into(
    db: AsyncSession, world: World, api, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",)), item(2, labels=("infra",))]]))
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    pending = await add_rule(
        world.owner, connection_id, conditions={"labels": ["infra"]}, project_id=world.secret
    )
    await db.execute(
        update(RoutingRule)
        .where(RoutingRule.id == uuid.UUID(pending["id"]))
        .values(state=RouteState.PENDING)
    )
    await db.commit()
    await sync(connection_id)
    assert set(await held(db)) == {"2"}
    top = await api.join(
        world.owner, world.acme, "top@example.com", role="admin", clearance_rank=30
    )
    url = f"/connections/{connection_id}/runs"

    async def totals(actor: Actor) -> tuple:
        [run] = (await actor.client.get(url)).json()["items"]
        return run["seen"], run["created"], run["skipped"]

    # The owner reads Acme and Other at every level, and could file what waits.
    assert await totals(world.owner) == (2, 1, 1)
    # An admin cleared for everything in Acme has no access to Other.
    assert await totals(top) == (None, None, None)


async def test_history_details_stay_with_the_places_a_run_reached_once_its_rule_is_gone(
    db: AsyncSession, world: World, api, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    await set_state(db, rule, RouteState.PENDING)
    await sync(connection_id)
    response = await world.owner.client.delete(
        f"/connections/{connection_id}/routing-rules/{rule['id']}", params=await seen(db, rule)
    )
    assert response.status_code == 204
    await db.execute(
        update(UnroutedItem).values(
            last_seen_at=datetime.now(UTC) - tasks.UNROUTED_RETENTION - timedelta(days=1)
        )
    )
    await db.commit()
    await tasks.prune.func()
    top = await api.join(
        world.owner, world.acme, "top@example.com", role="admin", clearance_rank=30
    )
    url = f"/connections/{connection_id}/runs"

    # Nothing of the connection is in Other today, but the run held an item there.
    [run] = (await top.client.get(url)).json()["items"]
    assert (run["seen"], run["skipped"]) == (None, None)
    [run] = (await world.owner.client.get(url)).json()["items"]
    assert (run["seen"], run["skipped"]) == (1, 1)


async def test_an_invalid_item_seen_first_keeps_the_run_details_withheld_once_its_rule_is_gone(
    db: AsyncSession, world: World, api, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",), type="x" * 65)]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    run = await sync(connection_id)
    assert (run.failed, run.reach) == (1, None)
    response = await world.owner.client.delete(
        f"/connections/{connection_id}/routing-rules/{rule['id']}", params=await seen(db, rule)
    )
    assert response.status_code == 204
    top = await api.join(
        world.owner, world.acme, "top@example.com", role="admin", clearance_rank=30
    )

    # Where the rule would have sent it cannot be told: its id is shown to nobody.
    for actor in (top, world.owner):
        [run] = (await actor.client.get(f"/connections/{connection_id}/runs")).json()["items"]
        assert (run["failed"], run["errors"]) == (None, [])


async def test_an_item_routed_elsewhere_and_no_longer_restricted_is_offered_for_review(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    await sync(connection_id)
    scenario.pages.append([item(1, labels=("ops",), restricted=True)])
    await sync(connection_id)
    scenario.pages.append([item(1, labels=("ops",))])
    await sync(connection_id)
    stored = (await items_of(db, connection_id))["1"]
    assert (str(stored.workspace_id), stored.level_rank) == (world.other, 30)
    url = f"/connections/{connection_id}/unrestricted"

    listed = await world.owner.client.get(url)
    assert [found["item_id"] for found in listed.json()] == [str(stored.id)]
    # Where it is, and the level of the rule that filed it there, not the connection's.
    [found] = listed.json()
    assert (found["project_id"], found["proposed_level_rank"]) == (world.other_general, 10)
    response = await world.owner.client.post(f"{url}/{stored.id}/accept")
    assert response.status_code == 204, response.text
    assert (await items_of(db, connection_id))["1"].level_rank == 10


async def test_previews_label_the_default_and_show_each_rule_to_who_may_open_its_project(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",)), item(2), item(3)]]))
    connection_id = await connect(db, world)
    await sync(connection_id)
    url = f"/connections/{connection_id}"
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )

    default = (await world.admin.client.get(f"{url}/audience")).json()
    assert (default["applies_to"], default["rule_id"], default["project_id"]) == (
        "default",
        None,
        world.general,
    )
    routed = await world.owner.client.get(f"{url}/routing-rules/{rule['id']}/audience")
    assert routed.status_code == 200, routed.text
    assert (routed.json()["applies_to"], routed.json()["workspace_id"]) == ("rule", world.other)
    # The admin manages the connection but cannot open Other: who reads there is not theirs.
    hidden = await world.admin.client.get(f"{url}/routing-rules/{rule['id']}/audience")
    assert hidden.status_code == 404

    preview = await world.admin.client.post(
        f"{url}/routing-rules/preview", json={"conditions": {"labels": ["ops"]}}
    )
    assert preview.json() == {
        "checked": 3,
        "matched": 0,
        "taken_first": 1,
        "examples": [],
    }
    # As the rule itself, nothing above it takes its items first.
    preview = await world.admin.client.post(
        f"{url}/routing-rules/preview",
        json={"conditions": {"labels": ["ops"]}, "rule_id": rule["id"]},
    )
    assert preview.json() == {
        "checked": 3,
        "matched": 1,
        "taken_first": 0,
        "examples": ["Item 1"],
    }
    never = await world.admin.client.post(
        f"{url}/routing-rules/preview", json={"conditions": {"labels": ["nothing"]}}
    )
    assert never.json()["matched"] == 0


async def test_a_preview_looks_at_what_waits_too(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",)), item(2)]]))
    connection_id = await instance_connection(db, world)
    await sync(connection_id)

    preview = await world.owner.client.post(
        f"/connections/{connection_id}/routing-rules/preview",
        json={"conditions": {"labels": ["ops"]}},
    )

    assert preview.json() == {
        "checked": 2,
        "matched": 1,
        "taken_first": 0,
        "examples": ["Item 1"],
    }


async def test_the_routing_log_says_where_each_item_went_to_who_can_read_it(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(
        monkeypatch,
        Scenario(pages=[[item(1, labels=("ops",)), item(2, labels=("web",)), item(3)]]),
    )
    connection_id = await connect(db, world)
    ops = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    web = await add_rule(
        world.owner,
        connection_id,
        conditions={"labels": ["web"]},
        project_id=world.general,
        level_rank=20,
    )
    await sync(connection_id)
    url = f"/connections/{connection_id}/routed-items"

    response = await world.owner.client.get(url)

    assert response.status_code == 200, response.text
    log = {
        row["title"]: (row["via"], row["rule_id"], row["project_id"], row["level_rank"])
        for row in response.json()
    }
    assert log == {
        "Item 1": ("rule", ops["id"], world.other_general, 10),
        "Item 2": ("rule", web["id"], world.general, 20),
        "Item 3": ("default", None, world.general, 10),
    }
    # The admin manages the connection but cannot read Other: what went there is not listed.
    shown = await world.admin.client.get(url)
    assert sorted(row["title"] for row in shown.json()) == ["Item 2", "Item 3"]
    assert (await world.editor.client.get(url)).status_code == 403
    # A rule removed since leaves what it sent where it went.
    removed = await world.owner.client.delete(
        f"/connections/{connection_id}/routing-rules/{web['id']}", params=await seen(db, web)
    )
    assert removed.status_code == 204
    after = {row["title"]: row for row in (await world.owner.client.get(url)).json()}
    assert (after["Item 2"]["via"], after["Item 2"]["rule_id"]) == ("rule", None)


async def test_the_routing_log_says_where_an_item_was_filed_and_where_it_is_now(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",)), item(2)]]))
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    await sync(connection_id)
    stored = await items_of(db, connection_id)
    # Item 1 moves from Other to Acme; item 2 was logged before its place was kept.
    await db.execute(
        update(MemoryItem)
        .where(MemoryItem.id == stored["1"].id)
        .values(workspace_id=uuid.UUID(world.acme), project_id=uuid.UUID(world.general))
    )
    await db.execute(
        update(RoutedItem)
        .where(RoutedItem.item_id == stored["2"].id)
        .values(workspace_id=None, project_id=None)
    )
    await db.commit()

    url = f"/connections/{connection_id}/routed-items"

    def places(response: Response) -> dict[str, tuple[str | None, ...]]:
        assert response.status_code == 200, response.text
        return {
            row["title"]: (
                row["filed_workspace_id"],
                row["filed_project_id"],
                row["workspace_id"],
                row["project_id"],
            )
            for row in response.json()
        }

    assert places(await world.owner.client.get(url)) == {
        "Item 1": (world.other, world.other_general, world.acme, world.general),
        "Item 2": (None, None, world.acme, world.general),
    }
    # The admin manages the connection and reads Acme, not Other: item 1 is listed where it
    # is now, without saying where it came from.
    assert places(await world.admin.client.get(url)) == {
        "Item 1": (None, None, world.acme, world.general),
        "Item 2": (None, None, world.acme, world.general),
    }


async def test_the_routing_log_lists_the_latest_readable_items_newest_first(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    readable = range(1, 103)
    hidden = range(103, 106)
    install(
        monkeypatch,
        Scenario(pages=[[item(n) for n in readable] + [item(n, labels=("ops",)) for n in hidden]]),
    )
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    await sync(connection_id)
    stored = await items_of(db, connection_id)
    base = datetime(2026, 3, 1, tzinfo=UTC)
    # Item n arrives at second n, items 101 and 102 together; what the admin cannot read,
    # in Other, arrives last.
    arrived = {str(n): base + timedelta(seconds=min(n, 101)) for n in readable}
    arrived |= {str(n): base + timedelta(seconds=1000 + n) for n in hidden}
    for external_id, created_at in arrived.items():
        await db.execute(
            update(MemoryItem)
            .where(MemoryItem.id == stored[external_id].id)
            .values(created_at=created_at)
        )
    await db.commit()

    response = await world.admin.client.get(f"/connections/{connection_id}/routed-items")

    assert response.status_code == 200, response.text
    newest = sorted(
        (stored[str(n)] for n in readable),
        key=lambda row: (arrived[row.external_id], row.id),
        reverse=True,
    )
    assert [row["item_id"] for row in response.json()] == [str(row.id) for row in newest[:100]]
    assert {row.external_id for row in newest[:2]} == {"101", "102"}


async def test_an_instance_connection_without_a_default_has_no_default_audience(
    world: World, monkeypatch
) -> None:
    install(monkeypatch)
    connection_id = await create_instance(world)

    response = await world.owner.client.get(f"/connections/{connection_id}/audience")

    assert response.status_code == 409


# --- Who decides ------------------------------------------------------------


async def test_a_rule_files_only_where_its_author_administers_never_below_the_connection(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch)
    connection_id = await connect(db, world)
    url = f"/connections/{connection_id}/routing-rules"

    async def status(actor: Actor, **payload) -> int:
        return (await actor.client.post(url, json=_json(payload))).status_code

    # The editor sees the shared connection but does not manage it.
    assert await status(world.editor, project_id=world.general) == 403
    # The admin has no access to the other workspace, and is cleared up to 20.
    assert await status(world.admin, project_id=world.other_general) == 404
    assert await status(world.admin, project_id=world.general, level_rank=30) == 403
    # Never below the level of the connection, wherever it files.
    assert await status(world.owner, project_id=world.general, level_rank=0) == 422
    assert await status(world.owner, project_id=world.other_general, level_rank=0) == 422
    assert await status(world.owner, project_id=world.general, private=True) == 422
    assert await db.scalar(select(func.count()).select_from(RoutingRule)) == 0

    created = await add_rule(world.admin, connection_id, project_id=world.general)
    assert created["level_rank"] == 10

    response = await world.admin.client.delete(
        f"{url}/{created['id']}", params=await seen(db, created)
    )
    assert response.status_code == 204
    assert await db.scalar(select(func.count()).select_from(RoutingRule)) == 0


async def test_a_rule_whose_author_lost_access_pauses_and_holds_what_it_takes(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",)), item(2)]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.admin,
        connection_id,
        conditions={"labels": ["ops"]},
        project_id=world.general,
        level_rank=20,
    )
    await db.execute(
        update(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == uuid.UUID(world.acme),
            WorkspaceMember.user_id == world.admin.id,
        )
        .values(role=Role.EDITOR, given_role=Role.EDITOR)
    )
    await db.commit()

    run = await sync(connection_id)

    # Held, not dropped, and not sent on to the connection's own project.
    assert (run.created, run.skipped) == (1, 1)
    assert set(await items_of(db, connection_id)) == {"2"}
    waiting = (await held(db))["1"]
    assert (str(waiting.rule_id), str(waiting.workspace_id)) == (rule["id"], world.acme)
    assert waiting.item["title"] == "Item 1"
    paused = await db.get(RoutingRule, uuid.UUID(rule["id"]), populate_existing=True)
    assert paused.state is RouteState.PAUSED
    # No longer an admin of the workspace: it manages neither the connection nor General.
    assert paused.state_message_code == "connection.rule.author_cannot_manage"

    # Saved again by someone who may: it files again, the waiting item first.
    response = await world.owner.client.patch(
        f"/connections/{connection_id}/routing-rules/{rule['id']}", json={}
    )
    assert response.status_code == 200, response.text
    assert (response.json()["state"], response.json()["created_by_id"]) == (
        "active",
        str(world.owner.id),
    )
    scenario.pages.append([item(1, labels=("ops",), title="Again")])
    await sync(connection_id)

    stored = (await items_of(db, connection_id))["1"]
    assert (str(stored.project_id), stored.level_rank, stored.title) == (
        world.general,
        20,
        "Again",
    )
    assert await held(db) == {}


async def test_a_rule_below_the_level_the_connection_rose_to_pauses(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.admin, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    response = await world.admin.client.patch(
        f"/connections/{connection_id}", json={"level_rank": 20}
    )
    assert response.status_code == 200, response.text

    await sync(connection_id)

    assert await items_of(db, connection_id) == {}
    assert set(await held(db)) == {"1"}
    paused = await db.get(RoutingRule, uuid.UUID(rule["id"]), populate_existing=True)
    assert paused.state_message_code == "connection.rule.below_connection_level"


async def test_a_pending_rule_holds_its_items_until_an_admin_of_the_workspace_accepts_it(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",)), item(2)]]))
    response = await world.editor.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "fake",
            "name": "Mine",
            "scope": "personal",
            "secrets": {"token": TOKEN},
        },
    )
    assert response.status_code == 201, response.text
    connection_id = uuid.UUID(response.json()["id"])
    await service.activate(db, world.editor.principal, connection_id)
    await db.commit()
    url = f"/connections/{connection_id}/routing-rules"
    # An editor of the project cannot route; an admin of the project can, pending acceptance.
    response = await world.editor.client.post(url, json={"project_id": world.general})
    assert response.status_code == 403
    response = await world.owner.client.post(
        f"/projects/{world.general}/members",
        json={"user_id": str(world.editor.id), "role": "admin"},
    )
    assert response.status_code == 201, response.text
    rule = await add_rule(
        world.editor, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    assert (rule["state"], rule["private"]) == ("pending", True)

    run = await sync(connection_id)

    assert (run.created, run.skipped) == (1, 1)
    assert str((await held(db))["1"].rule_id) == rule["id"]
    # The admins of the workspace see the rules into it, and accept them.
    listed = await world.admin.client.get(f"/workspaces/{world.acme}/routing-rules")
    assert [found["id"] for found in listed.json()] == [rule["id"]]
    accept = f"{url}/{rule['id']}/accept"
    revision = await seen(db, rule)
    assert (await world.viewer.client.post(accept, params=revision)).status_code == 404
    response = await world.admin.client.post(accept, params=revision)
    assert response.status_code == 200, response.text
    assert (response.json()["state"], response.json()["accepted_by_id"]) == (
        "active",
        str(world.admin.id),
    )
    assert (await world.admin.client.post(accept, params=revision)).status_code == 409

    scenario.pages.append([item(1, labels=("ops",), title="Again")])
    await sync(connection_id)

    connection = await load(db, connection_id)
    stored = (await items_of(db, connection_id))["1"]
    assert (str(stored.project_id), stored.level_rank) == (world.general, 10)
    assert connection.audience_id is not None
    assert stored.audience_id == connection.audience_id
    assert await held(db) == {}


async def test_a_rule_kept_for_the_owner_stays_theirs_when_it_moves_to_another_project(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch)
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "fake",
            "name": "Mine",
            "scope": "personal",
            "private": False,
            "secrets": {"token": TOKEN},
        },
    )
    connection_id = uuid.UUID(response.json()["id"])
    rule = await add_rule(world.owner, connection_id, project_id=world.general, private=True)
    url = f"/connections/{connection_id}/routing-rules/{rule['id']}"

    moved = await world.owner.client.patch(url, json={"project_id": world.other_general})

    assert moved.status_code == 200, moved.text
    saved = await db.get(RoutingRule, uuid.UUID(rule["id"]), populate_existing=True)
    assert (str(saved.workspace_id), moved.json()["private"]) == (world.other, True)
    members = await db.scalars(
        select(AudienceMember.user_id).where(AudienceMember.audience_id == saved.audience_id)
    )
    assert list(members) == [world.owner.id]
    # Shared only when asked.
    shared = await world.owner.client.patch(url, json={"private": False})
    assert (shared.status_code, shared.json()["private"]) == (200, False)


async def test_a_private_personal_connection_files_into_another_workspace_for_its_owner_alone(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "fake",
            "name": "Mine",
            "scope": "personal",
            "secrets": {"token": TOKEN},
        },
    )
    connection_id = uuid.UUID(response.json()["id"])
    await service.activate(db, world.owner.principal, connection_id)
    await db.commit()
    url = f"/connections/{connection_id}/routing-rules"
    response = await world.owner.client.post(
        url, json={"project_id": world.other_general, "private": False}
    )
    assert response.status_code == 422
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    assert rule["private"] is True

    await sync(connection_id)

    stored = (await items_of(db, connection_id))["1"]
    assert str(stored.workspace_id) == world.other
    connection = await load(db, connection_id)
    assert stored.audience_id is not None
    assert stored.audience_id != connection.audience_id
    members = await db.scalars(
        select(AudienceMember.user_id).where(AudienceMember.audience_id == stored.audience_id)
    )
    assert list(members) == [world.owner.id]


@pytest.mark.parametrize("change", ["delete", "accept"])
async def test_a_change_of_a_rule_locks_its_connection_before_the_rule(
    db: AsyncSession, world: World, monkeypatch, change: str
) -> None:
    install(monkeypatch)
    connection_id = await connect(db, world)
    rule = await add_rule(world.owner, connection_id, project_id=world.general)
    await db.execute(
        update(RoutingRule)
        .where(RoutingRule.id == uuid.UUID(rule["id"]))
        .values(state=RouteState.PENDING)
    )
    await db.commit()
    url = f"/connections/{connection_id}/routing-rules/{rule['id']}"
    revision = await seen(db, rule)
    async with engine.SessionLocal() as holder:
        await holder.execute(
            select(Connection).where(Connection.id == connection_id).with_for_update()
        )
        if change == "delete":
            task = asyncio.create_task(world.owner.client.delete(url, params=revision))
        else:
            task = asyncio.create_task(world.owner.client.post(f"{url}/accept", params=revision))
        await wait_for_waiters(1)
        # The rule is still free while the change waits for the connection, so a removal of
        # the connection that holds it and deletes the rule never waits for the change.
        async with engine.SessionLocal() as other:
            await other.execute(
                select(RoutingRule)
                .where(RoutingRule.id == uuid.UUID(rule["id"]))
                .with_for_update(nowait=True)
            )
            await other.rollback()
        await holder.rollback()
    response = await task
    assert response.status_code in (200, 204), response.text


async def test_making_a_personal_connection_private_pauses_its_rules_that_share(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "fake",
            "name": "Mine",
            "scope": "personal",
            "private": False,
            "secrets": {"token": TOKEN},
        },
    )
    assert response.status_code == 201, response.text
    connection_id = uuid.UUID(response.json()["id"])
    await service.activate(db, world.owner.principal, connection_id)
    await db.commit()
    url = f"/connections/{connection_id}/routing-rules"
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )
    assert rule["private"] is False

    response = await world.owner.client.patch(
        f"/connections/{connection_id}", json={"private": True}
    )
    assert response.status_code == 200, response.text
    listed = (await world.owner.client.get(url)).json()
    assert [(found["state"], found["state_message_code"]) for found in listed] == [
        ("paused", "connection.rule.not_private")
    ]

    await sync(connection_id)

    # Not published to the project, and not sent on to the private default either.
    assert await items_of(db, connection_id) == {}
    assert str((await held(db))["1"].rule_id) == rule["id"]

    # Saved again, it files for the owner alone.
    response = await world.owner.client.patch(f"{url}/{rule['id']}", json={})
    assert response.status_code == 200, response.text
    assert (response.json()["state"], response.json()["private"]) == ("active", True)
    scenario.pages.append([item(1, labels=("ops",), title="Again")])
    await sync(connection_id)
    stored = (await items_of(db, connection_id))["1"]
    assert stored.audience_id is not None


async def test_a_rule_pauses_when_its_author_no_longer_manages_the_connection(
    db: AsyncSession, world: World, api, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    both = await api.join(world.owner, world.acme, "both@example.com", role="admin")
    await api.add(world.owner, world.other, both, role="admin")
    rule = await add_rule(
        both, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    assert rule["state"] == "active"
    # No longer an admin where the items come from, still one where they go.
    await db.execute(
        update(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == uuid.UUID(world.acme),
            WorkspaceMember.user_id == both.id,
        )
        .values(role=Role.EDITOR, given_role=Role.EDITOR)
    )
    await db.commit()

    await sync(connection_id)

    assert await items_of(db, connection_id) == {}
    paused = await db.get(RoutingRule, uuid.UUID(rule["id"]), populate_existing=True)
    assert (paused.state, paused.state_message_code) == (
        RouteState.PAUSED,
        "connection.rule.author_cannot_manage",
    )
    # It waits where the source is managed, out of reach of the admins of Other.
    assert str((await held(db))["1"].workspace_id) == world.acme
    other_admin = await api.join(
        world.owner, world.other, "dest@example.com", role="admin", clearance_rank=30
    )
    listed = await other_admin.client.get(f"/workspaces/{world.other}/unrouted-items")
    assert listed.json() == []

    # Saved again by someone who manages the connection, the rule files it into Other.
    response = await world.owner.client.patch(
        f"/connections/{connection_id}/routing-rules/{rule['id']}", json={}
    )
    assert response.status_code == 200, response.text
    await run_jobs()
    assert str((await items_of(db, connection_id))["1"].workspace_id) == world.other
    assert await held(db) == {}


async def test_a_pending_rule_whose_author_lost_the_connection_pauses_and_holds_at_home(
    db: AsyncSession, world: World, api, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.admin, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    # Pending in Other's eyes: what it takes waits there for its admins to look at.
    await db.execute(
        update(RoutingRule)
        .where(RoutingRule.id == uuid.UUID(rule["id"]))
        .values(
            state=RouteState.PENDING,
            workspace_id=uuid.UUID(world.other),
            project_id=uuid.UUID(world.other_general),
        )
    )
    await db.commit()
    await api.add(world.owner, world.other, world.admin, role="admin", clearance_rank=30)
    await sync(connection_id)
    assert str((await held(db))["1"].workspace_id) == world.other

    await db.execute(
        update(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == uuid.UUID(world.acme),
            WorkspaceMember.user_id == world.admin.id,
        )
        .values(role=Role.EDITOR, given_role=Role.EDITOR)
    )
    await db.commit()
    scenario.pages.append([item(2, labels=("ops",))])
    await sync(connection_id)

    # Paused, and what it held goes back home with what it takes now.
    waiting = await held(db)
    assert {key: str(row.workspace_id) for key, row in waiting.items()} == {
        "1": world.acme,
        "2": world.acme,
    }
    paused = await db.get(RoutingRule, uuid.UUID(rule["id"]), populate_existing=True)
    assert paused.state is RouteState.PAUSED


# --- Instance connections ---------------------------------------------------


async def test_an_instance_connection_holds_what_no_rule_takes_in_its_workspace(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(
        monkeypatch,
        Scenario(pages=[[item(1, labels=("ops",)), item(2), item(3, parent_external_id="2")]]),
    )
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/connections",
        json={"connector": "fake", "name": "All", "scope": "instance"},
    )
    assert response.status_code == 422
    connection_id = await create_instance(world)
    # Instance admins manage it; workspace admins do not even see it.
    assert (await world.admin.client.get(f"/connections/{connection_id}")).status_code == 404
    url = f"/connections/{connection_id}/routing-rules"
    assert (await world.admin.client.get(url)).status_code == 404
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    assert rule["level_rank"] == 10

    run = await sync(connection_id)

    assert (run.created, run.skipped) == (1, 2)
    assert set(await items_of(db, connection_id)) == {"1"}
    waiting = await held(db)
    assert set(waiting) == {"2", "3"}
    assert (str(waiting["2"].workspace_id), waiting["2"].rule_id) == (world.acme, None)
    assert waiting["3"].parent_external_id == "2"

    # The source deletes the parent: what waits of it, and of its children, goes too.
    scenario.pages.append(["2", item(4)])
    run = await sync(connection_id)
    assert run.deleted == 1
    assert set(await held(db)) == {"4"}

    # A full sync forgets what waits and the source no longer has.
    scenario.pages = [[item(1, labels=("ops",))]]
    connection = await load(db, connection_id)
    connection.cursor = {}
    await db.commit()
    await sync(connection_id)
    assert await held(db) == {}
    assert set(await items_of(db, connection_id)) == {"1"}


async def test_an_instance_connection_gains_and_loses_a_default_for_what_no_rule_takes(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    assert set(await held(db)) == {"1"}
    url = f"/connections/{connection_id}"

    # A default now: what waited for no rule goes there.
    response = await world.owner.client.patch(url, json={"project_id": world.general})
    assert response.status_code == 200, response.text
    await run_jobs()
    assert str((await items_of(db, connection_id))["1"].project_id) == world.general
    assert await held(db) == {}

    # No default again: what no rule takes waits to be sorted.
    response = await world.owner.client.patch(url, json={"project_id": None})
    assert response.status_code == 200, response.text
    assert (response.json()["project_id"], response.json()["level_rank"]) == (None, None)
    scenario.pages.append([item(2)])
    await sync(connection_id)
    assert set(await held(db)) == {"2"}


async def test_the_fallback_of_an_instance_connection_moves_and_what_waits_stays(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await create_instance(world, project_id=world.general)
    await sync(connection_id)
    await world.owner.client.patch(f"/connections/{connection_id}", json={"project_id": None})
    scenario.pages.append([item(2)])
    await sync(connection_id)

    response = await world.owner.client.patch(
        f"/connections/{connection_id}", json={"workspace_id": world.other}
    )
    assert response.status_code == 200, response.text
    assert (response.json()["workspace_id"], response.json()["project_id"]) == (world.other, None)
    scenario.pages.append([item(3)])
    await sync(connection_id)

    waiting = await held(db)
    assert {key: str(row.workspace_id) for key, row in waiting.items()} == {
        "2": world.acme,
        "3": world.other,
    }
    # A shared connection stays in its workspace.
    shared = await connect(db, world)
    response = await world.owner.client.patch(
        f"/connections/{shared}", json={"workspace_id": world.other}
    )
    assert response.status_code == 422


async def test_purging_its_workspace_removes_an_instance_connection_without_a_project(
    db: AsyncSession, world: World
) -> None:
    connection_id = await instance_connection(db, world, world.other)
    moved = await world.owner.client.post(f"/trash/workspace/{world.other}", json={"name": "Other"})
    assert moved.status_code == 200, moved.text
    await db.execute(
        update(Workspace)
        .where(Workspace.id == uuid.UUID(world.other))
        .values(trashed_at=datetime.now(UTC) - trash.RETENTION - timedelta(days=1))
    )
    await db.commit()

    assert await trash.purge(db, "workspace", uuid.UUID(world.other))
    await db.commit()

    db.expire_all()
    assert await db.get(Connection, connection_id) is None


async def test_an_instance_connection_goes_through_its_lifecycle_with_instance_admins_alone(
    db: AsyncSession, world: World, api, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1)]]))
    payload = {"connector": "fake", "name": "All", "workspace_id": world.acme}
    # A workspace admin is no instance admin, and a token of one is not enough.
    response = await world.admin.client.post("/instance/connections", json=payload)
    assert response.status_code == 403
    token, _ = await api.token(world.owner)
    assert (await token.post("/instance/connections", json=payload)).status_code == 403
    assert (await token.get("/instance/connections")).status_code == 403

    connection_id = await create_instance(world, project_id=world.general)
    url = f"/connections/{connection_id}"

    listed = await world.owner.client.get("/instance/connections")
    assert [found["id"] for found in listed.json()] == [str(connection_id)]
    found = (await world.owner.client.get(url)).json()
    assert found["project_id"] == world.general
    # A default project gives nothing to the people of its workspace: the credentials
    # reach every workspace the rules file into.
    for client in (world.admin.client, world.editor.client, token):
        assert (await client.get(url)).status_code == 404
        assert (await client.post(f"{url}/pause")).status_code == 404
        assert (
            await client.post(f"{url}/actions/create_note", json={"input": {"title": "x"}})
        ).status_code == 404
        assert (await client.get(f"{url}/routing-rules")).status_code == 404
    listed = await world.admin.client.get(f"/workspaces/{world.acme}/connections")
    assert listed.json() == []

    await sync(connection_id)
    assert set(await items_of(db, connection_id)) == {"1"}
    response = await world.owner.client.patch(url, json={"name": "Everything"})
    assert response.status_code == 200, response.text
    assert (await world.owner.client.post(f"{url}/pause")).json()["state"] == "paused"
    assert (await world.owner.client.post(f"{url}/resume")).json()["state"] == "active"
    response = await world.owner.client.delete(url, params={"items": "keep"})
    assert response.status_code == 204
    assert await db.get(Connection, connection_id) is None


async def test_an_instance_connection_never_asks_workspace_members_for_attention(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch)
    connection_id = await create_instance(world, project_id=world.general)
    await db.execute(
        update(Connection).where(Connection.id == connection_id).values(state=ConnectionState.ERROR)
    )
    await db.commit()
    principal = world.admin.principal
    scope = permissions.access_scope_cte(principal)

    found = await db.scalars(
        select(Connection.id).join_from(
            Connection, scope, service.needs_attention(principal, scope)
        )
    )

    assert connection_id not in set(found)


async def test_an_instance_connection_without_a_default_project_is_listed_without_one(
    world: World, monkeypatch
) -> None:
    install(monkeypatch)
    connection_id = await create_instance(world)

    found = (await world.owner.client.get(f"/connections/{connection_id}")).json()
    assert (found["project_id"], found["level_rank"]) == (None, None)
    listed = await world.owner.client.get(f"/workspaces/{world.acme}/connections")
    assert [connection["id"] for connection in listed.json()] == [str(connection_id)]


async def test_an_admin_who_may_see_what_waits_files_it_in_its_workspace(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(
        monkeypatch,
        Scenario(pages=[[item(1), item(2, restricted=True), item(3, labels=("ops",))]]),
    )
    connection_id = await instance_connection(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    await db.execute(
        update(RoutingRule)
        .where(RoutingRule.id == uuid.UUID(rule["id"]))
        .values(state=RouteState.PENDING, level_rank=20)
    )
    await db.commit()
    await sync(connection_id)
    url = f"/workspaces/{world.acme}/unrouted-items"

    listed = {found["external_id"]: found for found in (await world.owner.client.get(url)).json()}
    assert set(listed) == {"1", "2", "3"}
    assert [listed[key]["min_level_rank"] for key in ("1", "2", "3")] == [0, 30, 20]
    assert (listed["2"]["restricted"], listed["3"]["rule_id"]) == (True, rule["id"])
    # Cleared up to 20, the admin sees only what the pending rule would file at 20; nothing
    # says how sensitive the rest is.
    seen = (await world.admin.client.get(url)).json()
    assert [found["external_id"] for found in seen] == ["3"]
    assert (await world.viewer.client.get(url)).status_code == 403
    by_connection = await world.owner.client.get(f"/connections/{connection_id}/unrouted-items")
    assert len(by_connection.json()) == 3

    file = f"/unrouted-items/{listed['1']['id']}/file"
    response = await world.owner.client.post(file, json={"project_id": world.other_general})
    assert response.status_code == 422
    response = await world.admin.client.post(file, json={"project_id": world.general})
    assert response.status_code == 404
    response = await world.owner.client.post(
        f"/unrouted-items/{listed['3']['id']}/file",
        json={"project_id": world.general, "level_rank": 10},
    )
    assert response.status_code == 422
    response = await world.owner.client.post(file, json={"project_id": world.general})
    assert response.status_code == 200, response.text
    response = await world.owner.client.post(
        f"/unrouted-items/{listed['2']['id']}/file", json={"project_id": world.general}
    )
    assert response.status_code == 200, response.text
    assert response.json()["level_rank"] == 30

    stored = await items_of(db, connection_id)
    assert {key: str(found.project_id) for key, found in stored.items()} == {
        "1": world.general,
        "2": world.general,
    }
    via = await db.scalar(select(RoutedItem.via).where(RoutedItem.item_id == stored["1"].id))
    assert via is RouteVia.MANUAL
    assert set(await held(db)) == {"3"}


async def test_a_private_rule_keeps_what_it_holds_for_the_owner_of_the_connection(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    response = await world.editor.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "fake",
            "name": "Mine",
            "scope": "personal",
            "private": False,
            "secrets": {"token": TOKEN},
        },
    )
    assert response.status_code == 201, response.text
    connection_id = uuid.UUID(response.json()["id"])
    await service.activate(db, world.editor.principal, connection_id)
    await db.commit()
    response = await world.owner.client.post(
        f"/projects/{world.general}/members",
        json={"user_id": str(world.editor.id), "role": "admin"},
    )
    assert response.status_code == 201, response.text
    rule = await add_rule(
        world.editor,
        connection_id,
        conditions={"labels": ["ops"]},
        project_id=world.general,
        private=True,
    )
    assert (rule["state"], rule["private"]) == ("pending", True)
    await sync(connection_id)
    waiting = (await held(db))["1"]
    assert waiting.private is True

    # The admins of the workspace neither see it nor file it for everyone.
    listed = await world.admin.client.get(f"/workspaces/{world.acme}/unrouted-items")
    assert listed.json() == []
    response = await world.admin.client.post(
        f"/unrouted-items/{waiting.id}/file", json={"project_id": world.general}
    )
    assert response.status_code == 404

    # Once the private rule is gone, a rule that shares does not take it either.
    response = await world.editor.client.delete(
        f"/connections/{connection_id}/routing-rules/{rule['id']}", params=await seen(db, rule)
    )
    assert response.status_code == 204
    db.add(
        RoutingRule(
            connection_id=connection_id,
            position=0,
            conditions={},
            workspace_id=uuid.UUID(world.acme),
            project_id=uuid.UUID(world.general),
            level_rank=10,
            state=RouteState.ACTIVE,
            created_by_id=world.editor.id,
        )
    )
    await db.commit()
    await engine.file_waiting(connection_id)
    assert await items_of(db, connection_id) == {}
    assert set(await held(db)) == {"1"}


async def test_what_waits_keeps_the_level_it_was_held_at_once_its_rule_is_gone(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world, level_rank=20)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    assert rule["level_rank"] == 20
    await set_state(db, rule, RouteState.PENDING)
    await sync(connection_id)
    assert str((await held(db))["1"].workspace_id) == world.other
    response = await world.owner.client.delete(
        f"/connections/{connection_id}/routing-rules/{rule['id']}", params=await seen(db, rule)
    )
    assert response.status_code == 204

    # No rule sends it to Other any more: it waits where its source is managed.
    other = (await world.owner.client.get(f"/workspaces/{world.other}/unrouted-items")).json()
    assert other == []
    listed = (await world.owner.client.get(f"/workspaces/{world.acme}/unrouted-items")).json()
    assert [found["min_level_rank"] for found in listed] == [20]
    file = f"/unrouted-items/{listed[0]['id']}/file"
    response = await world.owner.client.post(file, json={"project_id": world.other_general})
    assert response.status_code == 422
    response = await world.owner.client.post(
        file, json={"project_id": world.general, "level_rank": 10}
    )
    assert response.status_code == 422
    response = await world.owner.client.post(file, json={"project_id": world.general})
    assert response.status_code == 200, response.text
    assert response.json()["level_rank"] == 20


async def test_filing_what_waits_decides_after_a_change_of_the_connection_it_waited_for(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )
    await set_state(db, rule, RouteState.PENDING)
    await sync(connection_id)
    waiting = (await held(db))["1"]
    file = world.owner.client.post(
        f"/unrouted-items/{waiting.id}/file",
        json={"project_id": world.general, "level_rank": 10},
    )
    async with engine.SessionLocal() as holder:
        # A change of the connection under way: it rises to 20.
        await holder.execute(
            select(Connection).where(Connection.id == connection_id).with_for_update()
        )
        task = asyncio.create_task(file)
        await wait_for_waiters(1)
        await holder.execute(
            update(Connection).where(Connection.id == connection_id).values(level_rank=20)
        )
        await holder.commit()

    response = await task

    assert response.status_code == 422, response.text
    assert await items_of(db, connection_id) == {}


# --- Migrations -------------------------------------------------------------

#: The revision that keeps where the routing log filed each item.
FILED_REVISION = "06f09ba87f04"


async def test_the_upgrade_leaves_where_logged_items_were_filed_unknown(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    await sync(connection_id)
    await db.commit()
    config = alembic_config()
    try:
        # A database that applied the routing revision as first released, with its log.
        await asyncio.to_thread(command.downgrade, config, "979d4db19ff1")
        logged = await db.scalar(text("SELECT count(*) FROM connection_routed_items"))
        assert logged == 1
        await db.commit()
    finally:
        await db.rollback()
        await asyncio.to_thread(command.upgrade, config, "head")

    head = ScriptDirectory.from_config(config).get_current_head()
    assert await db.scalar(text("SELECT version_num FROM alembic_version")) == head
    url = f"/connections/{connection_id}/routed-items"
    [row] = (await world.owner.client.get(url)).json()
    assert (row["filed_workspace_id"], row["filed_project_id"]) == (None, None)
    assert (row["workspace_id"], row["project_id"]) == (world.other, world.other_general)
    # What arrives after the upgrade is logged with where it was filed.
    scenario.pages.append([item(2)])
    await sync(connection_id)
    filed = {
        row["title"]: (row["filed_workspace_id"], row["filed_project_id"])
        for row in (await world.owner.client.get(url)).json()
    }
    assert filed == {"Item 1": (None, None), "Item 2": (world.acme, world.general)}


# --- Downgrade --------------------------------------------------------------


async def test_the_downgrade_refuses_while_routed_items_remain(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.secret
    )
    await sync(connection_id)
    response = await world.owner.client.delete(
        f"/connections/{connection_id}/routing-rules/{rule['id']}", params=await seen(db, rule)
    )
    assert response.status_code == 204

    # No rule is left, but an item filed by one is: the old schema cannot hold it.
    with pytest.raises(DBAPIError, match="routed items first"):
        await run_migration("979d4db19ff1", downgrade=True)


async def test_the_upgrade_records_where_past_runs_went_only_since_the_last_change_of_target(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await connect(db, world)
    before = await sync(connection_id)
    response = await world.admin.client.patch(
        f"/connections/{connection_id}", json={"level_rank": 20}
    )
    assert response.status_code == 200, response.text
    scenario.pages.append([item(2)])
    after = await sync(connection_id)

    await run_migration(FILED_REVISION, downgrade=True)
    await run_migration("979d4db19ff1", downgrade=True)
    await run_migration("979d4db19ff1")
    await run_migration(FILED_REVISION)

    db.expire_all()
    # Before the change, the run filed for a target the connection no longer has.
    assert (await db.get(type(before), before.id)).reach is None
    assert (await db.get(type(after), after.id)).reach == [
        {"project_id": world.general, "level_rank": 30, "audience_id": None}
    ]


# --- Holds keep what their rule asks for ------------------------------------


async def personal(world: World, db: AsyncSession) -> uuid.UUID:
    """An active personal connection of the owner in Acme that shares what it imports."""
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/connections",
        json={
            "connector": "fake",
            "name": "Mine",
            "scope": "personal",
            "private": False,
            "secrets": {"token": TOKEN},
        },
    )
    assert response.status_code == 201, response.text
    connection_id = uuid.UUID(response.json()["id"])
    await service.activate(db, world.owner.principal, connection_id)
    await db.commit()
    return connection_id


async def test_a_child_waiting_for_its_parent_keeps_the_level_and_privacy_of_its_rule(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(2, type="comment", parent_external_id="1")]]))
    connection_id = await personal(world, db)
    await add_rule(
        world.owner,
        connection_id,
        conditions={"item_types": ["comment"]},
        project_id=world.general,
        level_rank=20,
        private=True,
    )

    await sync(connection_id)

    waiting = (await held(db))["2"]
    assert (waiting.awaiting_parent, waiting.min_level_rank, waiting.private) == (True, 20, True)


async def test_a_child_whose_rule_cannot_send_it_never_follows_a_parent_waiting_elsewhere(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(
        monkeypatch,
        Scenario(
            pages=[[item(1, labels=("ops",)), item(2, type="comment", parent_external_id="1")]]
        ),
    )
    connection_id = await connect(db, world)
    issues = await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    comments = await add_rule(
        world.owner,
        connection_id,
        conditions={"item_types": ["comment"]},
        project_id=world.secret,
        level_rank=30,
    )
    await set_state(db, issues, RouteState.PENDING)
    await set_state(db, comments, RouteState.PAUSED)

    await sync(connection_id)

    waiting = await held(db)
    assert str(waiting["1"].workspace_id) == world.other
    # Its own rule holds it where the source is managed, at the level it asks for.
    assert (str(waiting["2"].workspace_id), str(waiting["2"].rule_id)) == (
        world.acme,
        comments["id"],
    )
    assert waiting["2"].min_level_rank == 30


async def test_what_a_paused_rule_into_another_workspace_holds_keeps_its_level(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    rule = await add_rule(
        world.owner,
        connection_id,
        conditions={"labels": ["ops"]},
        project_id=world.other_general,
        level_rank=30,
    )
    await set_state(db, rule, RouteState.PAUSED)

    await sync(connection_id)

    waiting = (await held(db))["1"]
    assert (str(waiting.workspace_id), waiting.min_level_rank) == (world.acme, 30)
    # Out of reach of an admin of Acme cleared below that level.
    listed = await world.admin.client.get(f"/workspaces/{world.acme}/unrouted-items")
    assert listed.json() == []


async def test_a_restricted_item_never_leaves_the_privacy_it_waits_with(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await personal(world, db)
    owned = await add_rule(
        world.owner,
        connection_id,
        conditions={"labels": ["ops"]},
        project_id=world.general,
        private=True,
    )
    await set_state(db, owned, RouteState.PENDING)
    await sync(connection_id)
    assert (await held(db))["1"].private is True
    response = await world.owner.client.delete(
        f"/connections/{connection_id}/routing-rules/{owned['id']}", params=await seen(db, owned)
    )
    assert response.status_code == 204
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.general
    )

    scenario.pages.append([item(1, labels=("ops",), restricted=True)])
    await sync(connection_id)

    # Not into the project for its readers at the top level: it waits for the owner.
    assert await items_of(db, connection_id) == {}
    waiting = (await held(db))["1"]
    assert (waiting.private, waiting.restricted) == (True, True)


async def test_a_child_follows_its_parent_only_where_the_author_of_its_rule_may_file(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(
        monkeypatch,
        Scenario(
            pages=[[item(1, labels=("ops",)), item(2, type="comment", parent_external_id="1")]]
        ),
    )
    connection_id = await connect(db, world)
    await add_rule(
        world.owner,
        connection_id,
        conditions={"labels": ["ops"]},
        project_id=world.secret,
        level_rank=30,
    )
    # The admin of Acme is cleared up to 20: never for the level of the issue.
    comments = await add_rule(
        world.admin,
        connection_id,
        conditions={"item_types": ["comment"]},
        project_id=world.general,
    )

    await sync(connection_id)

    assert set(await items_of(db, connection_id)) == {"1"}
    waiting = (await held(db))["2"]
    assert (str(waiting.workspace_id), str(waiting.rule_id), waiting.min_level_rank) == (
        world.acme,
        comments["id"],
        30,
    )


async def test_an_older_version_than_a_withheld_restriction_never_lifts_it(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    await add_rule(
        world.owner, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    await sync(connection_id)
    scenario.pages.append(
        [
            item(
                1,
                labels=("ops",),
                restricted=True,
                title="Secret plan",
                updated_at=datetime(2026, 3, 3, tzinfo=UTC),
            )
        ]
    )
    await sync(connection_id)

    # Older than the restriction, newer than the copy in Other.
    scenario.pages.append(
        [item(1, labels=("ops",), title="Draft", updated_at=datetime(2026, 3, 2, tzinfo=UTC))]
    )
    await sync(connection_id)

    stored = (await items_of(db, connection_id))["1"]
    assert (stored.title, stored.level_rank) == ("Item 1", 30)
    state = await db.scalar(select(RestrictedItem.state).where(RestrictedItem.item_id == stored.id))
    assert state is RestrictionState.RESTRICTED


async def test_an_instance_connection_without_rules_withholds_a_restriction_from_an_old_copy(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await create_instance(world, project_id=world.general)
    await sync(connection_id)
    url = f"/connections/{connection_id}"
    response = await world.owner.client.patch(url, json={"workspace_id": world.other})
    assert response.status_code == 200, response.text
    response = await world.owner.client.patch(url, json={"project_id": world.other_general})
    assert response.status_code == 200, response.text

    scenario.pages.append([item(1, restricted=True, title="Secret plan")])
    await sync(connection_id)

    # The copy in Acme keeps what it said, at the top level there.
    stored = (await items_of(db, connection_id))["1"]
    assert (str(stored.workspace_id), stored.title, stored.level_rank) == (
        world.acme,
        "Item 1",
        30,
    )


async def test_a_restricted_item_waiting_stays_put_when_the_fallback_moves(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1, restricted=True)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    response = await world.owner.client.patch(
        f"/connections/{connection_id}", json={"workspace_id": world.other}
    )
    assert response.status_code == 200, response.text

    scenario.pages.append([item(1, restricted=True, title="Again")])
    await sync(connection_id)

    waiting = (await held(db))["1"]
    assert (str(waiting.workspace_id), waiting.item["title"]) == (world.acme, "Again")


async def test_an_admin_of_where_a_rule_holds_loses_sight_once_its_author_loses_the_source(
    db: AsyncSession, world: World, api, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1, labels=("ops",))]]))
    connection_id = await connect(db, world)
    both = await api.join(world.owner, world.acme, "both@example.com", role="admin")
    await api.add(world.owner, world.other, both, role="admin")
    rule = await add_rule(
        both, connection_id, conditions={"labels": ["ops"]}, project_id=world.other_general
    )
    await set_state(db, rule, RouteState.PENDING)
    await sync(connection_id)
    other_admin = await api.join(
        world.owner, world.other, "dest@example.com", role="admin", clearance_rank=30
    )
    url = f"/workspaces/{world.other}/unrouted-items"
    assert len((await other_admin.client.get(url)).json()) == 1

    # No longer an admin where the items come from; nothing has written since.
    await db.execute(
        update(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == uuid.UUID(world.acme),
            WorkspaceMember.user_id == both.id,
        )
        .values(role=Role.EDITOR, given_role=Role.EDITOR)
    )
    await db.commit()

    assert (await other_admin.client.get(url)).json() == []


async def test_filing_what_waits_waits_for_a_change_of_the_grants_of_who_files_it(
    db: AsyncSession, world: World, api, monkeypatch
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await create_instance(world)
    await sync(connection_id)
    top = await api.join(
        world.owner, world.acme, "top@example.com", role="admin", clearance_rank=30
    )
    [waiting] = (await top.client.get(f"/workspaces/{world.acme}/unrouted-items")).json()

    async with engine.SessionLocal() as change:
        # Demoted, not committed yet.
        await change.execute(
            update(WorkspaceMember)
            .where(
                WorkspaceMember.workspace_id == uuid.UUID(world.acme),
                WorkspaceMember.user_id == top.id,
            )
            .values(role=Role.EDITOR, given_role=Role.EDITOR)
        )
        task = asyncio.create_task(
            top.client.post(
                f"/unrouted-items/{waiting['id']}/file", json={"project_id": world.general}
            )
        )
        await wait_for_waiters(1)
        await change.commit()
    response = await task

    assert response.status_code == 404, response.text
    assert await items_of(db, connection_id) == {}


async def test_a_child_starting_to_wait_takes_turns_with_a_writer_of_its_parent(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    install(monkeypatch)
    connection_id = await instance_connection(db, world)
    await add_rule(world.owner, connection_id, project_id=world.general)
    connection = await load(db, connection_id)
    key = f"connection-item:{connection_id}:1"

    async with engine.SessionLocal() as parent:
        # A writer of the parent, not committed yet.
        await parent.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))

        async def child() -> None:
            async with engine.SessionLocal() as session:
                writer = await engine.Writer.of(session, connection, datetime.now(UTC))
                await writer.apply(
                    session, ItemUpsert(item(2, type="comment", parent_external_id="1"))
                )
                await session.commit()

        task = asyncio.create_task(child())
        await wait_for_waiters(1)
        assert not task.done()
        await parent.commit()
    await task

    assert (await held(db))["2"].awaiting_parent is True
