"""The sentences the engine says about a connection come with a stable code and their values.

A sentence a connector wrote keeps its text and gets the generic code of connectors.
"""

import asyncio

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk import AuthenticationError, PermissionLostError, TransientError

from syna.connections import engine
from syna.connections.models import Connection, WebhookDelivery
from syna.connections.service import ITEMS_PER_MINUTE

from .conftest import World
from .connection_fakes import Scenario, install, item, webhook_body
from .test_connections_api import activate, create, signed
from .test_connections_engine import connect, sync

CONNECTOR = "connection.from_connector"


@pytest.fixture
def scenario(monkeypatch: pytest.MonkeyPatch) -> Scenario:
    return install(monkeypatch, Scenario(pages=[[item(1), item(2)]]))


# --- The setup steps --------------------------------------------------------


async def test_the_steps_of_the_setup_say_their_sentences_by_code(
    world: World, scenario: Scenario
) -> None:
    connection = await create(world.admin, world.acme)
    base = f"/connections/{connection['id']}"

    ok = (await world.admin.client.post(f"{base}/check")).json()
    assert (ok["message_code"], ok["fix_code"], ok["params"]) == (CONNECTOR, None, {})

    scenario.check_error = AuthenticationError("The source said no.", fix="Make a new token.")
    wrong = (await world.admin.client.post(f"{base}/check")).json()
    # The connector's own words keep their text and the generic code.
    assert (wrong["code"], wrong["message"], wrong["fix"]) == (
        "authentication_failed",
        "The source said no.",
        "Make a new token.",
    )
    assert (wrong["message_code"], wrong["fix_code"]) == (CONNECTOR, CONNECTOR)

    scenario.check_error = PermissionLostError("No access.")
    denied = (await world.admin.client.post(f"{base}/check")).json()
    assert (denied["message_code"], denied["fix_code"]) == (
        CONNECTOR,
        "connection.fix.grant_access",
    )

    scenario.check_error = RuntimeError("socket exploded")
    crashed = (await world.admin.client.post(f"{base}/check")).json()
    assert (crashed["message_code"], crashed["fix_code"]) == (
        "connection.internal_error",
        "connection.fix.retry_later_see_log",
    )
    scenario.check_error = None
    scenario.check_failure = "The collection is archived."
    failed = (await world.admin.client.post(f"{base}/check")).json()
    assert (failed["code"], failed["message_code"], failed["fix_code"]) == (
        "check_failed",
        CONNECTOR,
        CONNECTOR,
    )

    found = (await world.admin.client.post(f"{base}/discover")).json()
    assert (found["message_code"], found["params"]) == ("connection.check.discovered", {"count": 2})
    estimate = (await world.admin.client.post(f"{base}/estimate")).json()
    assert estimate["message_code"] == "connection.check.estimate"
    assert estimate["params"]["items"] == 1200
    assert estimate["params"]["minutes"] == -(-1200 // ITEMS_PER_MINUTE)

    scenario.discover_error = None
    empty = await create(world.admin, world.acme, secrets={})
    invalid = (await world.admin.client.post(f"/connections/{empty['id']}/check")).json()
    # The SDK says what is missing in its own words.
    assert (invalid["code"], invalid["message_code"]) == ("invalid_configuration", CONNECTOR)


async def test_a_missing_connector_says_which(
    world: World, scenario: Scenario, monkeypatch
) -> None:
    from syna.connections import registry

    connection = await create(world.admin, world.acme)
    monkeypatch.delitem(registry.get_registry().connectors, "fake")

    check = (await world.admin.client.post(f"/connections/{connection['id']}/check")).json()

    assert check["code"] == "connector_missing"
    assert check["message_code"] == "connection.connector_missing"
    assert check["fix_code"] == "connection.fix.install_connector"
    assert check["params"] == {"connector": "fake"}


async def test_a_failure_asked_over_the_api_has_a_code_and_the_sentences_by_code(
    world: World, scenario: Scenario
) -> None:
    connection = await activate(world.admin, await create(world.admin, world.acme))
    scenario.action_error = TransientError("The source is down.")

    response = await world.admin.client.post(
        f"/connections/{connection['id']}/actions/create_note", json={"input": {"title": "Hi"}}
    )

    assert response.status_code == 502, response.text
    body = response.json()
    assert body["code"] == "connection.source_unavailable"
    assert body["params"]["message"] == "The source is down."
    assert body["params"]["message_code"] == CONNECTOR
    assert body["params"]["fix_code"] == "connection.fix.retried_on_its_own"


# --- Problems, health and runs ----------------------------------------------


async def test_the_problem_of_a_connection_and_its_health_have_codes(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    scenario.fail_at[0] = AuthenticationError("The token expired.", fix="Create another one.")
    connection_id = await connect(db, world)

    run = await sync(connection_id)

    assert (run.error_code, run.message_code, run.message_params) == (
        "authentication_failed",
        CONNECTOR,
        {},
    )
    shown = (await world.admin.client.get(f"/connections/{connection_id}")).json()
    assert shown["health"]["problem"] == {
        "code": "authentication_failed",
        "message": "The token expired.",
        "fix": "Create another one.",
        "message_code": CONNECTOR,
        "fix_code": CONNECTOR,
        "params": {},
    }
    assert shown["health"]["sentence_code"] == "connection.health.stopped"
    assert shown["health"]["sentence_params"]["message"] == "The token expired."
    assert shown["health"]["sentence"].startswith("Stopped: The token expired.")
    [listed] = (await world.admin.client.get(f"/connections/{connection_id}/runs")).json()["items"]
    assert (listed["error_code"], listed["message_code"]) == ("authentication_failed", CONNECTOR)

    # Trying again clears the problem and its codes.
    scenario.fail_at.clear()
    assert (await world.admin.client.post(f"/connections/{connection_id}/retry")).status_code == 200
    cleared = (await world.admin.client.get(f"/connections/{connection_id}")).json()
    assert cleared["health"]["problem"] is None
    connection = await db.get(Connection, connection_id, populate_existing=True)
    assert (connection.error_message_code, connection.error_fix_code, connection.error_params) == (
        None,
        None,
        {},
    )


async def test_repeated_failures_say_how_many_and_what_the_last_said(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)]]))
    connection_id = await connect(db, world)
    for _ in range(engine.MAX_FAILURES):
        scenario.fail_at[0] = TransientError("The source is down.")
        await sync(connection_id)

    shown = (await world.admin.client.get(f"/connections/{connection_id}")).json()
    problem = shown["health"]["problem"]

    assert shown["state"] == "error"
    assert (problem["message_code"], problem["fix_code"]) == (
        "connection.repeated_failures",
        "connection.fix.check_source_reachable",
    )
    assert problem["params"]["count"] == engine.MAX_FAILURES
    assert problem["params"]["last_message"] == "The source is down."
    assert problem["params"]["last_message_code"] == CONNECTOR


async def test_a_run_says_what_it_did_by_code(db: AsyncSession, world: World, monkeypatch) -> None:
    install(monkeypatch, Scenario(pages=[[item(1), item(2, type="x" * 65)]]))
    connection_id = await connect(db, world)

    await sync(connection_id)

    [run] = (await world.owner.client.get(f"/connections/{connection_id}/runs")).json()["items"]
    assert run["message"] == "Items: 1 new. 1 could not be stored."
    assert run["message_code"] == "connection.run.summary"
    assert run["message_params"] == {"created": 1, "updated": 0, "deleted": 0, "failed": 1}
    assert run["errors"] == [
        {
            "external_id": "2",
            "message": "This item could not be stored: invalid type.",
            "code": "connection.item.invalid",
            "params": {"fields": ["type"]},
        }
    ]
    # Someone who cannot read everything it may import gets no totals, in words or in values.
    [limited] = (await world.admin.client.get(f"/connections/{connection_id}/runs")).json()["items"]
    assert limited["message"] == "Finished."
    assert (limited["message_code"], limited["message_params"]) == ("connection.run.finished", {})
    assert limited["errors"] == []


@pytest.mark.parametrize("stop", ["settings", "paused"])
async def test_a_run_that_stopped_says_why_by_code(
    db: AsyncSession, world: World, monkeypatch, stop: str
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1)], [item(2)]]))
    connection_id = await connect(db, world)
    hold = scenario.hold_at[1] = asyncio.Event()
    task = asyncio.create_task(engine.run_sync(connection_id, force=True))
    await asyncio.wait_for(scenario.holding.wait(), 5)
    if stop == "paused":
        await world.admin.client.post(f"/connections/{connection_id}/pause")
    else:
        await world.admin.client.patch(
            f"/connections/{connection_id}", json={"config": {"collections": ["a"]}}
        )
    hold.set()
    await task

    [run] = (await world.owner.client.get(f"/connections/{connection_id}/runs")).json()["items"]
    assert (
        run["message_code"]
        == {
            "paused": "connection.run.paused",
            "settings": "connection.run.settings_changed",
        }[stop]
    )
    assert run["message_params"] == {}


async def test_a_paused_connection_says_why_by_code(
    db: AsyncSession, world: World, scenario: Scenario
) -> None:
    connection = await activate(world.admin, await create(world.admin, world.acme))
    url = f"/connections/{connection['id']}"

    assert (await world.admin.client.get(url)).json()["health"]["sentence_code"] == (
        "connection.health.waiting"
    )
    paused = await world.admin.client.post(f"{url}/pause")
    health = paused.json()["health"]
    assert (health["sentence_code"], health["sentence_params"]) == (
        "connection.state.paused_manually",
        {},
    )
    assert health["sentence"] == "Paused: nothing is imported until someone resumes it."
    resumed = (await world.admin.client.post(f"{url}/resume")).json()["health"]
    assert resumed["sentence_code"] != "connection.state.paused_manually"
    draft = await world.admin.client.get(
        f"/connections/{(await create(world.admin, world.acme))['id']}"
    )
    assert draft.json()["health"]["sentence_code"] == "connection.health.draft"


async def test_a_connection_being_removed_says_so_by_code(
    db: AsyncSession, world: World, scenario: Scenario
) -> None:
    connection = await activate(world.admin, await create(world.admin, world.acme))
    removed = await world.admin.client.delete(
        f"/connections/{connection['id']}", params={"items": "purge"}
    )
    assert removed.status_code in (200, 202, 204)

    row = await db.get(Connection, connection["id"], populate_existing=True)
    assert row is not None
    assert row.state_message_code == "connection.state.being_removed"
    await db.rollback()
    health = (await world.admin.client.get(f"/connections/{connection['id']}")).json()["health"]
    assert health["sentence_code"] == "connection.state.being_removed"


async def test_a_paused_owner_says_why_by_code(
    db: AsyncSession, world: World, scenario: Scenario
) -> None:
    connection = await activate(
        world.editor,
        await create(world.editor, world.acme, scope="personal", level_rank=10),
    )
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert removed.status_code in (200, 204), removed.text

    row = await db.get(Connection, connection["id"], populate_existing=True)
    assert row.state_message_code == "connection.state.owner_lost_access"
    await db.rollback()


# --- Deliveries -------------------------------------------------------------


async def test_a_delivery_says_what_became_of_it_by_code(
    world: World, scenario: Scenario, anonymous, db: AsyncSession
) -> None:
    connection = await activate(world.admin, await create(world.admin, world.acme))
    hook = f"/hooks/{connection['webhook_url'].rsplit('/', 1)[1]}"
    body = webhook_body(item("w1"), item("w2"))
    await anonymous.post(hook, content=body, headers=signed(body))
    await anonymous.post(hook, content=body, headers=signed(body))
    empty = webhook_body()
    await anonymous.post(hook, content=empty, headers=signed(empty, delivery="d-2"))
    await anonymous.post(
        hook, content=body, headers=signed(body, delivery="d-3", secret="other-secret-value")
    )
    delivery_id = await db.scalar(
        select(WebhookDelivery.id).where(WebhookDelivery.delivery_id == "d-1")
    )
    await db.commit()
    await engine.apply_delivery(delivery_id)

    url = f"/connections/{connection['id']}/deliveries"
    seen = {d["status"]: d for d in (await world.owner.client.get(url)).json()}
    processed = next(
        d
        for d in (await world.owner.client.get(url)).json()
        if d["status"] == "processed" and d["event_count"] == 2
    )

    assert processed["message_code"] == "connection.run.summary"
    assert processed["message_params"] == {"created": 2, "updated": 0, "deleted": 0, "failed": 0}
    assert (seen["duplicate"]["message_code"], seen["duplicate"]["message_params"]) == (
        "connection.delivery.duplicate",
        {},
    )
    assert seen["rejected"]["message_code"] == CONNECTOR
    nothing = next(
        d for d in (await world.owner.client.get(url)).json() if d["delivery_id"] == "d-2"
    )
    assert nothing["message_code"] == "connection.delivery.nothing_to_import"
    # Those who cannot read everything only learn that it was processed.
    limited = [d for d in (await world.admin.client.get(url)).json() if d["status"] == "processed"]
    assert {(d["message_code"], str(d["message_params"])) for d in limited} <= {
        ("connection.delivery.processed", "{}"),
        ("connection.delivery.nothing_to_import", "{}"),
    }


async def test_a_delivery_that_is_dropped_or_tried_again_says_so_by_code(
    world: World, scenario: Scenario, anonymous, db: AsyncSession, monkeypatch
) -> None:
    from syna.memory import service as memory_service

    connection = await activate(world.admin, await create(world.admin, world.acme))
    hook = f"/hooks/{connection['webhook_url'].rsplit('/', 1)[1]}"
    body = webhook_body(item("w1"))
    await anonymous.post(hook, content=body, headers=signed(body))
    delivery_id = await db.scalar(select(WebhookDelivery.id))
    await db.commit()

    async def broken(session, **options):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(memory_service, "upsert_source_item", broken)
    await engine.apply_delivery(delivery_id)
    delivery = await db.get(WebhookDelivery, delivery_id, populate_existing=True)
    assert delivery.message_code == "connection.delivery.retry_later"
    assert delivery.message_params["cause_code"] == "connection.item_not_stored"
    await db.commit()

    await world.admin.client.post(f"/connections/{connection['id']}/pause")
    await engine.apply_delivery(delivery_id)
    delivery = await db.get(WebhookDelivery, delivery_id, populate_existing=True)
    assert delivery.message_code == "connection.delivery.dropped"
    await db.execute(update(WebhookDelivery).values(message_code=None))
    await db.commit()
