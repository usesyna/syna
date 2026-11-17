"""Connections over the API: permissions, guided setup, operation, actions and webhooks."""

import asyncio
import json
import logging
import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from syna_connector_sdk import (
    AuthenticationError,
    PermissionLostError,
    hmac_sha256,
)

from syna.audit.models import AuditEvent
from syna.config import get_settings
from syna.connections import engine, registry, router, service, tasks
from syna.connections.models import (
    Connection,
    ConnectionState,
    DeliveryStatus,
    WebhookDelivery,
)
from syna.memory.models import MemoryItem

from .conftest import Actor, Api, World
from .connection_fakes import (
    TOKEN,
    WEBHOOK_SECRET,
    Scenario,
    install,
    item,
    items_of,
    load,
    webhook_body,
)
from .test_two_step import enrol


@pytest.fixture
def scenario(monkeypatch) -> Scenario:
    return install(monkeypatch, Scenario(pages=[[item(1), item(2)]]))


async def create(actor: Actor, workspace_id: str, **fields) -> dict:
    payload = {
        "connector": "fake",
        "name": "Tracker",
        "scope": "shared",
        "secrets": {"token": TOKEN, "webhook_secret": WEBHOOK_SECRET},
        **fields,
    }
    response = await actor.client.post(f"/workspaces/{workspace_id}/connections", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def activate(actor: Actor, connection: dict) -> dict:
    response = await actor.client.post(f"/connections/{connection['id']}/activate")
    assert response.status_code == 200, response.text
    return response.json()


async def jobs_named(db: AsyncSession, name: str) -> list:
    rows = await db.execute(
        text("SELECT args FROM procrastinate_jobs WHERE task_name = :name ORDER BY id"),
        {"name": name},
    )
    await db.commit()
    return [row.args for row in rows]


async def audit_actions(db: AsyncSession, prefix: str) -> list[AuditEvent]:
    rows = await db.scalars(
        select(AuditEvent)
        .where(AuditEvent.action.startswith(prefix))
        .order_by(AuditEvent.created_at)
    )
    await db.commit()
    return list(rows)


# --- Catalog ----------------------------------------------------------------


async def test_installed_connectors_are_listed_with_their_forms(
    world: World, scenario: Scenario, anonymous
) -> None:
    response = await world.viewer.client.get("/connectors")

    assert response.status_code == 200
    connectors = {connector["key"]: connector for connector in response.json()}
    assert {"github", "jira", "webhook", "fake"} <= set(connectors)
    fake = connectors["fake"]
    assert fake["capabilities"] == ["actions", "discovery", "pull", "webhook"]
    assert fake["discovery_field"] == "collections"
    assert "collections" in fake["config_schema"]["properties"]
    assert [(f["name"], f["required"]) for f in fake["secret_fields"]] == [
        ("token", True),
        ("webhook_secret", False),
    ]
    assert fake["actions"][0]["name"] == "create_note"
    assert "title" in fake["actions"][0]["input_schema"]["properties"]
    assert (await anonymous.get("/connectors")).status_code == 401


# --- Creating and seeing connections ----------------------------------------


async def test_shared_connections_need_an_admin_within_their_clearance(
    world: World, scenario: Scenario
) -> None:
    url = f"/workspaces/{world.acme}/connections"
    body = {"connector": "fake", "name": "Tracker", "scope": "shared"}

    assert (await world.editor.client.post(url, json=body)).status_code == 403
    assert (await world.viewer.client.post(url, json=body)).status_code == 403
    assert (await world.outsider.client.post(url, json=body)).status_code == 404
    above = await world.admin.client.post(url, json={**body, "level_rank": 30})
    assert above.status_code == 403
    elsewhere = await world.admin.client.post(url, json={**body, "project_id": world.other_general})
    assert elsewhere.status_code == 404
    unknown = await world.admin.client.post(url, json={**body, "connector": "nope"})
    assert unknown.status_code == 422
    bad_config = await world.admin.client.post(url, json={**body, "config": {"collections": 3}})
    assert bad_config.status_code == 422
    assert "collections" in bad_config.json()["detail"]
    private = await world.admin.client.post(url, json={**body, "private": True})
    assert private.status_code == 422

    created = await create(world.admin, world.acme, level_rank=20, project_id=world.secret)
    assert (created["state"], created["scope"], created["level_rank"]) == ("draft", "shared", 20)
    assert created["project_id"] == world.secret
    assert created["private"] is False
    assert created["health"]["sentence"].startswith("Setup is not finished")


async def test_a_personal_connection_is_private_to_its_owner_by_default(
    world: World, scenario: Scenario
) -> None:
    url = f"/workspaces/{world.acme}/connections"
    viewer = await world.viewer.client.post(
        url, json={"connector": "fake", "name": "Mine", "scope": "personal"}
    )
    assert viewer.status_code == 403
    above = await world.editor.client.post(
        url, json={"connector": "fake", "name": "Mine", "scope": "personal", "level_rank": 20}
    )
    assert above.status_code == 403
    secret = await world.editor.client.post(
        url,
        json={"connector": "fake", "name": "Mine", "scope": "personal", "project_id": world.secret},
    )
    assert secret.status_code == 404

    mine = await create(world.editor, world.acme, scope="personal", name="Mine")
    assert (mine["private"], mine["owner_id"], mine["project_id"]) == (
        True,
        str(world.editor.id),
        world.general,
    )
    shared = await create(world.admin, world.acme)

    # Nobody else sees a personal connection, not even the workspace owner.
    for other in (world.owner, world.admin, world.viewer, world.outsider):
        assert (await other.client.get(f"/connections/{mine['id']}")).status_code == 404
    owner_list = await world.owner.client.get(url)
    assert [c["id"] for c in owner_list.json()] == [shared["id"]]
    # Editors of the target project see shared connections; viewers do not.
    editor_list = await world.editor.client.get(url)
    assert {c["id"] for c in editor_list.json()} == {mine["id"], shared["id"]}
    assert (await world.viewer.client.get(url)).json() == []
    assert (await world.outsider.client.get(url)).status_code == 404

    audience = await world.editor.client.get(f"/connections/{mine['id']}/audience")
    assert audience.json()["total"] == 1
    assert audience.json()["sentence"].startswith("Only the owner")


async def test_only_managers_change_a_connection(world: World, scenario: Scenario) -> None:
    shared = await create(world.admin, world.acme)
    mine = await create(world.editor, world.acme, scope="personal")
    for path in ("pause", "resume", "retry", "check", "discover", "estimate", "activate"):
        response = await world.editor.client.post(f"/connections/{shared['id']}/{path}")
        assert response.status_code == 403, path
        response = await world.viewer.client.post(f"/connections/{shared['id']}/{path}")
        assert response.status_code == 404, path
        response = await world.admin.client.post(f"/connections/{mine['id']}/{path}")
        assert response.status_code == 404, path
    for client in (world.editor.client, world.viewer.client):
        patch = await client.patch(f"/connections/{shared['id']}", json={"name": "X"})
        assert patch.status_code in (403, 404)
        delete = await client.delete(f"/connections/{shared['id']}", params={"items": "keep"})
        assert delete.status_code in (403, 404)
        runs = await client.get(f"/connections/{shared['id']}/runs")
        assert runs.status_code in (403, 404)
    other = await create(world.owner, world.other)
    assert (await world.admin.client.get(f"/connections/{other['id']}")).status_code == 404
    overview = await world.editor.client.get(f"/workspaces/{world.acme}/connections/overview")
    assert overview.status_code == 403


async def test_read_only_tokens_cannot_manage(api: Api, world: World, scenario: Scenario) -> None:
    mine = await create(world.editor, world.acme, scope="personal")
    client, _ = await api.token(world.editor, read_only=True, include_conversations=True)

    assert (await client.get(f"/connections/{mine['id']}")).status_code == 200
    assert (await client.post(f"/connections/{mine['id']}/pause")).status_code == 403


async def test_a_connection_above_the_callers_clearance_is_not_found(
    world: World, scenario: Scenario
) -> None:
    hidden = await activate(world.admin, await create(world.admin, world.acme, level_rank=20))
    seen = await create(world.admin, world.acme, level_rank=10)

    listed = await world.editor.client.get(f"/workspaces/{world.acme}/connections")
    assert [c["id"] for c in listed.json()] == [seen["id"]]
    for path in ("", "/runs", "/actions", "/deliveries", "/audience", "/unrestricted"):
        response = await world.editor.client.get(f"/connections/{hidden['id']}{path}")
        assert response.status_code == 404, path
    action = await world.editor.client.post(
        f"/connections/{hidden['id']}/actions/create_note", json={"input": {"title": "x"}}
    )
    assert action.status_code == 404
    assert (await world.admin.client.get(f"/connections/{hidden['id']}")).status_code == 200


async def test_item_counts_include_only_what_the_caller_can_read(
    world: World, monkeypatch, db: AsyncSession
) -> None:
    install(monkeypatch, Scenario(pages=[[item(1), item(2, restricted=True)]]))
    connection = await activate(world.admin, await create(world.admin, world.acme))
    await engine.run_sync(uuid.UUID(connection["id"]), force=True)
    url = f"/connections/{connection['id']}"

    # The restricted item is kept at the top level, which only the owner reads.
    assert (await world.owner.client.get(url)).json()["health"]["item_count"] == 2
    assert (await world.admin.client.get(url)).json()["health"]["item_count"] == 1
    assert (await world.editor.client.get(url)).json()["health"]["item_count"] == 1
    listed = await world.editor.client.get(f"/workspaces/{world.acme}/connections")
    assert [c["health"]["item_count"] for c in listed.json()] == [1]


async def test_history_shows_totals_only_to_who_reads_everything_the_connection_may_hold(
    world: World, monkeypatch, db: AsyncSession, anonymous
) -> None:
    pages = [[item(1), item(2, restricted=True), item(3, type="x" * 65, restricted=True)]]
    install(monkeypatch, Scenario(pages=pages))
    connection = await activate(world.admin, await create(world.admin, world.acme))
    await engine.run_sync(uuid.UUID(connection["id"]), force=True)
    hook = connection["webhook_url"].rsplit("/", 1)[1]
    body = webhook_body(item("w1", restricted=True))
    assert (await anonymous.post(f"/hooks/{hook}", content=body, headers=signed(body))).is_success
    await engine.apply_delivery(await db.scalar(select(WebhookDelivery.id)))
    url = f"/connections/{connection['id']}"
    totals = ("seen", "created", "updated", "deleted", "skipped", "failed")

    # The owner reads the top level, where restricted items are kept: everything shows.
    [run] = (await world.owner.client.get(f"{url}/runs")).json()["items"]
    assert [run[key] for key in totals] == [3, 2, 0, 0, 0, 1]
    assert run["errors"] == [
        {
            "external_id": "3",
            "message": "This item could not be stored: invalid type.",
            "code": "connection.item.invalid",
            "params": {"fields": ["type"]},
        }
    ]
    assert run["message"] == "Items: 2 new. 1 could not be stored."
    [delivery] = (await world.owner.client.get(f"{url}/deliveries")).json()
    assert (delivery["event_count"], delivery["message"]) == (1, "Items: 1 new.")

    # The admin (clearance 20) manages the connection but cannot read those items.
    [run] = (await world.admin.client.get(f"{url}/runs")).json()["items"]
    assert [run[key] for key in totals] == [None] * 6
    assert (run["status"], run["errors"], run["message"]) == ("succeeded", [], "Finished.")
    assert run["started_at"]
    assert run["finished_at"]
    [delivery] = (await world.admin.client.get(f"{url}/deliveries")).json()
    assert (delivery["status"], delivery["event_count"], delivery["message"]) == (
        "processed",
        None,
        "Processed.",
    )


async def test_history_totals_follow_what_the_caller_reads_of_what_was_imported(
    api: Api, world: World, scenario: Scenario
) -> None:
    # Private to its owner while it synced, then opened: what it imported stays private.
    created = await create(world.owner, world.acme, scope="personal")
    connection = await activate(world.owner, created)
    await engine.run_sync(uuid.UUID(connection["id"]), force=True)
    url = f"/connections/{connection['id']}"
    opened = await world.owner.client.patch(url, json={"private": False})
    assert (opened.status_code, opened.json()["private"]) == (200, False)

    async def totals(client) -> tuple:
        [run] = (await client.get(f"{url}/runs")).json()["items"]
        return run["seen"], run["created"], run["message"]

    assert await totals(world.owner.client) == (2, 2, "Items: 2 new.")
    # A token receives what is restricted to an audience only with the conversations
    # option, whatever the clearance of its person.
    plain, _ = await api.token(world.owner)
    assert await totals(plain) == (None, None, "Finished.")
    opted, _ = await api.token(world.owner, include_conversations=True)
    assert await totals(opted) == (2, 2, "Items: 2 new.")


async def test_tokens_see_personal_connections_only_within_their_limits(
    api: Api, world: World, scenario: Scenario
) -> None:
    elsewhere = await api.create_project(world.owner, world.acme, "Elsewhere")
    private = await create(world.editor, world.acme, scope="personal", name="Private")
    public = await create(world.editor, world.acme, scope="personal", name="Open", private=False)
    url = f"/workspaces/{world.acme}/connections"

    async def seen(**limits) -> set[str]:
        client, _ = await api.token(world.editor, **limits)
        listed = {c["name"] for c in (await client.get(url)).json()}
        for connection in (private, public):
            shown = (await client.get(f"/connections/{connection['id']}")).status_code == 200
            assert shown == (connection["name"] in listed)
        return listed

    assert await seen(include_conversations=True) == {"Private", "Open"}
    # What the connection imports for its owner alone is conversation-like content.
    assert await seen() == {"Open"}
    assert await seen(include_conversations=True, project_ids=[elsewhere["id"]]) == set()
    assert await seen(include_conversations=True, max_level_rank=0) == set()


async def test_secrets_are_never_returned_or_logged(
    world: World, scenario: Scenario, db: AsyncSession, caplog
) -> None:
    caplog.set_level(logging.DEBUG)
    created = await create(world.admin, world.acme, secrets={"token": TOKEN})
    assert created["secrets"] == {"token": True, "webhook_secret": False}
    listed = await world.admin.client.get(f"/workspaces/{world.acme}/connections")
    checked = await world.admin.client.post(f"/connections/{created['id']}/check")
    assert checked.json()["ok"] is True

    stored = await load(db, created["id"])
    assert stored.secrets is not None
    assert TOKEN not in stored.secrets
    for text_ in (str(created), listed.text, checked.text, caplog.text):
        assert TOKEN not in text_
    events = await audit_actions(db, "connection.")
    assert all(TOKEN not in str(event.details) for event in events)

    cleared = await world.admin.client.patch(
        f"/connections/{created['id']}",
        json={"secrets": {"token": None, "webhook_secret": WEBHOOK_SECRET}},
    )
    assert cleared.json()["secrets"] == {"token": False, "webhook_secret": True}
    unknown = await world.admin.client.patch(
        f"/connections/{created['id']}", json={"secrets": {"password": "x"}}
    )
    assert unknown.status_code == 422


# --- Guided setup -----------------------------------------------------------


async def test_the_setup_steps_answer_in_plain_language(
    world: World, scenario: Scenario, db: AsyncSession
) -> None:
    connection = await create(world.admin, world.acme, level_rank=10)
    base = f"/connections/{connection['id']}"

    check = (await world.admin.client.post(f"{base}/check")).json()
    assert check == {
        "ok": True,
        "message": "Connected to the fake source.",
        "code": None,
        "fix": None,
        "message_code": "connection.from_connector",
        "fix_code": None,
        "params": {},
    }

    discovered = (await world.admin.client.post(f"{base}/discover")).json()
    assert discovered["field"] == "collections"
    assert [(r["id"], r["selected"]) for r in discovered["resources"]] == [
        ("a", False),
        ("b", False),
    ]
    chosen = await world.admin.client.patch(base, json={"config": {"collections": ["b"]}})
    assert chosen.json()["config"] == {"collections": ["b"]}
    rediscovered = (await world.admin.client.post(f"{base}/discover")).json()
    assert [r["selected"] for r in rediscovered["resources"]] == [False, True]

    estimate = (await world.admin.client.post(f"{base}/estimate")).json()
    assert (estimate["items"], estimate["minutes"]) == (1200, 3)
    assert estimate["message"].startswith("About 1200 items")

    audience = (await world.admin.client.get(f"{base}/audience")).json()
    # Owner (unlimited), admin (20) and editor (10) read Internal; the viewer (0) does not.
    assert audience["total"] == 3
    assert {(r["role"], r["count"]) for r in audience["by_role"]} == {
        ("owner", 1),
        ("admin", 1),
        ("editor", 1),
    }
    assert [c["level_rank"] for c in audience["by_clearance"]] == [10, 20, None]
    assert (audience["restricted_level_name"], audience["restricted_total"]) == (
        "Confidential",
        1,
    )
    assert audience["sentence"].startswith("3 people will be able to read")
    wider = await world.admin.client.get(f"{base}/audience", params={"level_rank": 0})
    assert wider.json()["total"] == 4
    beyond = await world.admin.client.get(f"{base}/audience", params={"level_rank": 30})
    assert beyond.status_code == 403

    active = await activate(world.admin, connection)
    assert active["state"] == "active"
    assert await jobs_named(db, "connections.sync") == [
        {"connection_id": connection["id"], "trigger": "activate"}
    ]
    again = await world.admin.client.post(f"{base}/activate")
    assert again.status_code == 409


async def test_connector_errors_become_stable_codes(
    world: World, scenario: Scenario, caplog
) -> None:
    connection = await create(world.admin, world.acme)
    base = f"/connections/{connection['id']}"

    scenario.check_error = AuthenticationError(
        "The source rejected the credentials.", fix="Create a new token."
    )
    check = (await world.admin.client.post(f"{base}/check")).json()
    assert check == {
        "ok": False,
        "message": "The source rejected the credentials.",
        "code": "authentication_failed",
        "fix": "Create a new token.",
        "message_code": "connection.from_connector",
        "fix_code": "connection.from_connector",
        "params": {},
    }
    refused = await world.admin.client.post(f"{base}/activate")
    assert refused.status_code == 422
    assert "Create a new token." in refused.json()["detail"]

    scenario.check_error = None
    scenario.check_failure = "The collection is archived."
    check = (await world.admin.client.post(f"{base}/check")).json()
    assert (check["ok"], check["code"], check["fix"]) == (
        False,
        "check_failed",
        "Pick another one.",
    )

    scenario.discover_error = PermissionLostError("No access to the collections.")
    discovered = (await world.admin.client.post(f"{base}/discover")).json()
    assert (discovered["ok"], discovered["code"]) == (False, "permission_denied")
    assert discovered["fix"].startswith("Give the account")
    assert discovered["resources"] == []

    scenario.discover_error = RuntimeError("socket exploded at 0xdeadbeef")
    discovered = (await world.admin.client.post(f"{base}/discover")).json()
    assert (discovered["code"], discovered["message"]) == (
        "internal_error",
        "The connector failed unexpectedly.",
    )

    missing = await create(world.admin, world.acme, secrets={})
    invalid = (await world.admin.client.post(f"/connections/{missing['id']}/check")).json()
    assert invalid["code"] == "invalid_configuration"
    assert "token" in invalid["message"]


async def _github(actor: Actor, workspace_id: str, api_url: str) -> dict:
    return await create(
        actor,
        workspace_id,
        connector="github",
        config={"repositories": ["octo/app"], "api_url": api_url},
        secrets={"access_token": "github_pat_TEST1234567890"},
    )


@pytest.mark.parametrize(
    "api_url",
    [
        "https://127.0.0.1:9/api",
        "https://localhost:9/api",
        "http://169.254.169.254/latest",
        "https://[::1]:9",
        "http://10.0.0.7",
    ],
)
async def test_connectors_never_reach_private_addresses(world: World, api_url: str) -> None:
    connection = await _github(world.admin, world.acme, api_url)

    check = (await world.admin.client.post(f"/connections/{connection['id']}/check")).json()

    assert (check["ok"], check["code"]) == (False, "invalid_configuration")
    host = api_url.split("//")[1].split("/")[0].rsplit(":", 1)[0].strip("[]")
    assert host in check["message"]
    assert "SYNA_CONNECTOR_ALLOWED_HOSTS" in check["fix"]
    assert (check["message_code"], check["fix_code"]) == (
        "connection.destination_blocked",
        "connection.fix.allow_destination",
    )
    assert check["params"] == {"host": host}


@pytest.fixture
async def redirecting_server():
    """A source on this machine that sends every request to a private address."""

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.1 302 Found\r\nLocation: http://10.1.2.3/user\r\n"
            b"Content-Length: 0\r\nConnection: close\r\n\r\n"
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    server.close()
    await server.wait_closed()


async def test_an_allowed_host_is_reached_but_its_redirects_are_checked(
    world: World, monkeypatch, redirecting_server: str
) -> None:
    monkeypatch.setattr(get_settings(), "connector_allowed_hosts", ["127.0.0.1"])
    connection = await _github(world.admin, world.acme, redirecting_server)

    check = (await world.admin.client.post(f"/connections/{connection['id']}/check")).json()

    assert (check["ok"], check["code"]) == (False, "invalid_configuration")
    assert "10.1.2.3" in check["message"]


async def test_a_missing_connector_is_reported(
    world: World, scenario: Scenario, monkeypatch
) -> None:
    connection = await create(world.admin, world.acme)
    from syna.connections import registry

    monkeypatch.delitem(registry.get_registry().connectors, "fake")

    check = (await world.admin.client.post(f"/connections/{connection['id']}/check")).json()
    shown = (await world.admin.client.get(f"/connections/{connection['id']}")).json()

    assert check["code"] == "connector_missing"
    assert (shown["connector_name"], shown["capabilities"]) == (None, [])


# --- Operation --------------------------------------------------------------


async def test_pause_resume_retry_and_sync_now(
    world: World, scenario: Scenario, db: AsyncSession
) -> None:
    connection = await activate(world.admin, await create(world.admin, world.acme))
    base = f"/connections/{connection['id']}"

    paused = await world.admin.client.post(f"{base}/pause")
    assert paused.json()["state"] == "paused"
    assert paused.json()["health"]["sentence"].startswith("Paused")
    assert (await world.admin.client.post(f"{base}/sync", json={})).status_code == 409
    assert await engine.run_sync(uuid.UUID(connection["id"]), force=True) is None

    resumed = await world.admin.client.post(f"{base}/resume")
    assert resumed.json()["state"] == "active"
    assert await engine.run_sync(uuid.UUID(connection["id"]), force=True) is not None
    assert set(await items_of(db, connection["id"])) == {"1", "2"}

    full = await world.admin.client.post(f"{base}/sync", json={"full": True})
    assert full.status_code == 200
    assert (await load(db, connection["id"])).cursor == {}
    retried = await world.admin.client.post(f"{base}/retry")
    assert retried.status_code == 200
    actions = [event.action for event in await audit_actions(db, "connection.")]
    assert actions == [
        "connection.create",
        "connection.activate",
        "connection.pause",
        "connection.resume",
        "connection.sync",
        "connection.request_sync",
        "connection.retry",
    ]


async def test_a_running_sync_cannot_be_started_twice(
    world: World, scenario: Scenario, db: AsyncSession
) -> None:
    connection = await activate(world.admin, await create(world.admin, world.acme))
    stored = await load(db, connection["id"])
    stored.lease_token = uuid.uuid4()
    stored.lease_until = func.now() + engine.LEASE
    await db.commit()

    response = await world.admin.client.post(f"/connections/{connection['id']}/sync", json={})
    shown = await world.admin.client.get(f"/connections/{connection['id']}")
    removed = await world.admin.client.delete(
        f"/connections/{connection['id']}", params={"items": "keep"}
    )

    assert response.status_code == 409
    assert shown.json()["health"]["running"] is True
    assert shown.json()["health"]["sentence"] == "Importing now."
    assert removed.status_code == 409
    assert await engine.run_sync(uuid.UUID(connection["id"]), force=True) is None


async def test_deleting_keeps_or_purges_what_was_imported(
    world: World, scenario: Scenario, db: AsyncSession
) -> None:
    kept = await activate(world.admin, await create(world.admin, world.acme))
    purged = await activate(world.admin, await create(world.admin, world.acme))
    for connection in (kept, purged):
        await engine.run_sync(uuid.UUID(connection["id"]), force=True)

    missing = await world.admin.client.delete(f"/connections/{kept['id']}")
    assert missing.status_code == 422
    response = await world.admin.client.delete(
        f"/connections/{kept['id']}", params={"items": "keep"}
    )
    assert response.status_code == 204
    assert await load(db, kept["id"]) is None
    assert set(await items_of(db, kept["id"])) == {"1", "2"}

    response = await world.admin.client.delete(
        f"/connections/{purged['id']}", params={"items": "purge"}
    )
    assert response.status_code == 204
    disabled = (await world.admin.client.get(f"/connections/{purged['id']}")).json()
    assert disabled["state"] == "disabled"
    assert await jobs_named(db, "connections.remove") == [{"connection_id": purged["id"]}]
    assert await engine.remove_connection(uuid.UUID(purged["id"])) is True
    assert await load(db, purged["id"]) is None
    assert await items_of(db, purged["id"]) == {}
    events = {event.action: event.details for event in await audit_actions(db, "connection.")}
    assert events["connection.purge"]["purged"] == 2
    # The purge is one audit event, not one per item.
    assert await audit_actions(db, "memory_item.") == []


async def test_a_deactivated_owner_pauses_their_personal_connections(
    world: World, scenario: Scenario, db: AsyncSession
) -> None:
    mine = await activate(world.editor, await create(world.editor, world.acme, scope="personal"))
    shared = await activate(world.admin, await create(world.admin, world.acme))

    response = await world.owner.client.patch(
        f"/instance/users/{world.editor.id}", json={"is_active": False}
    )

    assert response.status_code == 200
    assert (await load(db, mine["id"])).state == "paused"
    assert (await load(db, shared["id"])).state == "active"
    [event] = await audit_actions(db, "connection.pause")
    assert event.details["reason"] == "user.deactivate"


async def test_a_suspended_member_pauses_their_personal_connections(
    world: World, scenario: Scenario, db: AsyncSession
) -> None:
    mine = await activate(world.editor, await create(world.editor, world.acme, scope="personal"))

    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
    )

    assert response.status_code == 200, response.text
    stored = await load(db, mine["id"])
    assert stored.state == "paused"
    assert stored.state_message == "Paused because its owner no longer has access."


async def _shared_by_an_editor(world: World) -> dict:
    """A personal connection of the editor whose imports everyone in General reads."""
    created = await create(world.editor, world.acme, scope="personal", private=False)
    return await activate(world.editor, created)


async def test_a_demoted_owner_no_longer_feeds_their_connection_through_its_webhook(
    world: World, scenario: Scenario, anonymous, db: AsyncSession
) -> None:
    connection = await _shared_by_an_editor(world)
    hook = f"/hooks/{connection['webhook_url'].rsplit('/', 1)[1]}"
    accepted = webhook_body(item("before"))
    assert (
        await anonymous.post(hook, content=accepted, headers=signed(accepted))
    ).status_code == 202
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    assert (await world.owner.client.patch(member, json={"role": "viewer"})).status_code == 200

    # Accepted before the change, applied after it: dropped.
    pending = await db.scalar(select(WebhookDelivery.id))
    await db.commit()
    await engine.apply_delivery(pending)
    body = webhook_body(item("after"))
    refused = await anonymous.post(hook, content=body, headers=signed(body, delivery="d-2"))

    assert (refused.status_code, refused.json()["code"]) == (404, "webhook.not_found")
    assert await items_of(db, connection["id"]) == {}
    stored = await load(db, connection["id"])
    assert stored.state == "paused"
    delivery = await db.get(WebhookDelivery, pending, populate_existing=True)
    assert delivery.status is DeliveryStatus.DROPPED


@pytest.mark.parametrize(
    "change",
    ["workspace role", "clearance", "project role", "project membership", "project visibility"],
)
async def test_a_permission_change_pauses_the_connections_its_owner_can_no_longer_feed(
    api: Api, world: World, scenario: Scenario, db: AsyncSession, change: str
) -> None:
    member_of_lab = change in ("project role", "project membership")
    visibility = "private" if member_of_lab else "workspace"
    lab = await api.create_project(world.owner, world.acme, "Lab", visibility=visibility)
    project = f"/projects/{lab['id']}"
    if member_of_lab:
        added = await world.owner.client.post(
            f"{project}/members", json={"user_id": str(world.editor.id), "role": "editor"}
        )
        assert added.status_code == 201
    created = await create(world.editor, world.acme, scope="personal", project_id=lab["id"])
    connection = await activate(world.editor, created)
    other = await _shared_by_an_editor(world)
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.commit()

    response = await {
        "workspace role": lambda: world.owner.client.patch(member, json={"role": "viewer"}),
        "clearance": lambda: world.owner.client.patch(member, json={"clearance_rank": 0}),
        "project role": lambda: world.owner.client.patch(
            f"{project}/members/{world.editor.id}", json={"role": "viewer"}
        ),
        "project membership": lambda: world.owner.client.delete(
            f"{project}/members/{world.editor.id}"
        ),
        "project visibility": lambda: world.owner.client.patch(
            project, json={"visibility": "private"}
        ),
    }[change]()
    assert response.status_code in (200, 204), response.text
    for job in await jobs_named(db, "connections.check_owners"):
        await tasks.check_owners.func(**job)

    assert (await load(db, connection["id"])).state == "paused"
    still = "paused" if change in ("workspace role", "clearance") else "active"
    assert (await load(db, other["id"])).state == still


async def test_confirmed_visibility_changes_check_the_owners_of_the_project(
    api: Api, world: World, scenario: Scenario, db: AsyncSession
) -> None:
    lab = await api.create_project(world.owner, world.acme, "Lab", visibility="private")
    project = f"/projects/{lab['id']}"
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.commit()

    preview = await world.owner.client.patch(
        project, json={"visibility": "workspace", "dry_run": True}
    )
    assert preview.status_code == 200, preview.text
    assert await jobs_named(db, "connections.check_owners") == []

    widened = await world.owner.client.patch(
        project, json={"visibility": "workspace", "confirm_widening": True}
    )
    assert widened.status_code == 200, widened.text
    assert await jobs_named(db, "connections.check_owners") == [
        {"workspace_id": world.acme, "user_id": None, "project_id": lab["id"]}
    ]
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.commit()

    narrowed = await world.owner.client.patch(project, json={"visibility": "private"})
    assert narrowed.status_code == 200, narrowed.text
    assert len(await jobs_named(db, "connections.check_owners")) == 1


@pytest.mark.parametrize(
    "change",
    [
        "workspace role",
        "clearance",
        "project role",
        "project membership",
        "project visibility",
        "two-step required",
    ],
)
async def test_a_running_personal_sync_stops_when_its_owner_loses_access(
    api: Api, world: World, scenario: Scenario, db: AsyncSession, change: str
) -> None:
    member_of_lab = change in ("project role", "project membership")
    visibility = "private" if member_of_lab else "workspace"
    lab = await api.create_project(world.owner, world.acme, "Lab", visibility=visibility)
    project = f"/projects/{lab['id']}"
    if member_of_lab:
        added = await world.owner.client.post(
            f"{project}/members", json={"user_id": str(world.editor.id), "role": "editor"}
        )
        assert added.status_code == 201
    created = await create(world.editor, world.acme, scope="personal", project_id=lab["id"])
    connection = await activate(world.editor, created)
    if change == "two-step required":
        await enrol(world.owner)
    scenario.pages = [[item(1)], [item(2)]]
    resume = asyncio.Event()
    scenario.hold_at[1] = resume
    running = asyncio.create_task(engine.run_sync(uuid.UUID(connection["id"]), force=True))
    await asyncio.wait_for(scenario.holding.wait(), 5)

    member = f"/workspaces/{world.acme}/members/{world.editor.id}"
    try:
        response = await {
            "workspace role": lambda: world.owner.client.patch(member, json={"role": "viewer"}),
            "clearance": lambda: world.owner.client.patch(member, json={"clearance_rank": 0}),
            "project role": lambda: world.owner.client.patch(
                f"{project}/members/{world.editor.id}", json={"role": "viewer"}
            ),
            "project membership": lambda: world.owner.client.delete(
                f"{project}/members/{world.editor.id}"
            ),
            "project visibility": lambda: world.owner.client.patch(
                project, json={"visibility": "private"}
            ),
            "two-step required": lambda: world.owner.client.patch(
                f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
            ),
        }[change]()
        assert response.status_code in (200, 204), response.text
    finally:
        # The job that pauses the connection has not run yet.
        resume.set()
        run_id = await asyncio.wait_for(running, 10)

    async with engine.SessionLocal() as session:
        run = await session.get(engine.ConnectionRun, run_id)
    assert run.status == "interrupted"
    assert set(await items_of(db, connection["id"])) == {"1"}
    assert (await load(db, connection["id"])).cursor == {"page": 1}


async def test_requiring_two_step_pauses_the_connections_of_owners_without_it(
    world: World, scenario: Scenario, db: AsyncSession
) -> None:
    unverified = await activate(
        world.editor, await create(world.editor, world.acme, scope="personal")
    )
    verified = await activate(world.admin, await create(world.admin, world.acme, scope="personal"))
    shared = await activate(world.admin, await create(world.admin, world.acme))
    await enrol(world.owner)
    await enrol(world.admin)
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.commit()

    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
    )
    assert response.status_code == 200, response.text
    for job in await jobs_named(db, "connections.check_owners"):
        await tasks.check_owners.func(**job)

    assert (await load(db, unverified["id"])).state == "paused"
    assert (await load(db, verified["id"])).state == "active"
    assert (await load(db, shared["id"])).state == "active"


async def test_retargeting_is_audited_with_the_audience(
    world: World, scenario: Scenario, db: AsyncSession
) -> None:
    connection = await create(world.admin, world.acme, level_rank=20)

    lowered = await world.admin.client.patch(
        f"/connections/{connection['id']}", json={"level_rank": 0}
    )

    assert lowered.json()["level_rank"] == 0
    [event] = await audit_actions(db, "connection.retarget")
    assert event.details["audience_before"] == 2
    assert event.details["audience_after"] == 4
    assert event.details["gained"] == 2


async def test_the_overview_counts_personal_connections_without_showing_them(
    world: World, scenario: Scenario, db: AsyncSession
) -> None:
    failing = await activate(world.admin, await create(world.admin, world.acme, name="Failing"))
    await create(world.admin, world.acme, name="Draft")
    await create(world.editor, world.acme, scope="personal")
    stored = await load(db, failing["id"])
    stored.state = "error"
    stored.error_code, stored.error_message = "authentication_failed", "Rejected."
    await db.commit()

    overview = (
        await world.admin.client.get(f"/workspaces/{world.acme}/connections/overview")
    ).json()

    assert overview["shared"] == {"error": 1, "draft": 1}
    assert overview["personal"] == {"draft": 1}
    assert [c["name"] for c in overview["attention"]] == ["Failing"]
    assert overview["attention"][0]["health"]["sentence"].startswith("Stopped: Rejected.")


async def test_the_status_page_counts_connections_without_naming_them(
    world: World, scenario: Scenario
) -> None:
    await create(world.admin, world.acme, name="Secret name")

    response = await world.owner.client.get("/instance/status")

    section = response.json()["sections"]["connections"]
    assert section["by_state"] == {"draft": 1}
    assert {"github", "jira", "webhook"} <= set(section["connectors"])
    assert "Secret name" not in response.text


# --- Actions ----------------------------------------------------------------


async def test_actions_need_an_editor_and_are_audited(
    world: World, scenario: Scenario, db: AsyncSession
) -> None:
    shared = await activate(world.admin, await create(world.admin, world.acme))
    mine = await activate(world.editor, await create(world.editor, world.acme, scope="personal"))
    url = f"/connections/{shared['id']}/actions/create_note"

    listed = await world.editor.client.get(f"/connections/{shared['id']}/actions")
    assert [a["name"] for a in listed.json()] == ["create_note", "comment"]
    assert (await world.viewer.client.post(url, json={"input": {"title": "x"}})).status_code == 404
    other_personal = await world.admin.client.post(
        f"/connections/{mine['id']}/actions/create_note", json={"input": {"title": "x"}}
    )
    assert other_personal.status_code == 404
    invalid = await world.editor.client.post(url, json={"input": {"title": ""}})
    assert invalid.status_code == 422
    unknown = await world.editor.client.post(
        f"/connections/{shared['id']}/actions/nope", json={"input": {}}
    )
    assert unknown.status_code == 404

    done = await world.editor.client.post(url, json={"input": {"title": "Follow up"}})
    assert done.json() == {"action": "create_note", "output": {"id": "note-1"}}
    own = await world.editor.client.post(
        f"/connections/{mine['id']}/actions/create_note", json={"input": {"title": "Mine"}}
    )
    assert own.status_code == 200

    scenario.action_error = AuthenticationError("The token expired.", fix="Renew it.")
    failed = await world.editor.client.post(url, json={"input": {"title": "Again"}})
    assert failed.status_code == 502
    assert failed.json()["detail"] == "The token expired. Renew it."

    events = await audit_actions(db, "connection.run_action")
    assert [(e.details["action"], e.outcome, e.actor_user_id) for e in events] == [
        ("create_note", "success", world.editor.id),
        ("create_note", "success", world.editor.id),
        ("create_note", "failure", world.editor.id),
    ]
    assert events[-1].details["error_code"] == "authentication_failed"
    assert scenario.actions_run == ["Follow up", "Mine"]


async def test_an_action_on_an_item_needs_a_caller_who_can_read_it(
    world: World, monkeypatch
) -> None:
    scenario = install(monkeypatch, Scenario(pages=[[item(1), item(2, restricted=True)]]))
    connection = await activate(world.admin, await create(world.admin, world.acme))
    await engine.run_sync(uuid.UUID(connection["id"]), force=True)
    url = f"/connections/{connection['id']}/actions/comment"

    readable = await world.editor.client.post(url, json={"input": {"item": "1", "text": "Hi"}})
    assert readable.status_code == 200
    # Kept at the top level (restricted in the source), and never imported: told apart by nothing.
    answers = [
        await world.editor.client.post(url, json={"input": {"item": external_id, "text": "Hi"}})
        for external_id in ("2", "3")
    ]
    assert {(a.status_code, a.json()["code"], a.json()["detail"]) for a in answers} == {
        (404, "connection.action_target_not_found", "Not found in what this connection imported")
    }
    assert scenario.actions_run == ["comment on 1"]
    allowed = await world.owner.client.post(url, json={"input": {"item": "2", "text": "Hi"}})
    assert allowed.status_code == 200
    assert scenario.actions_run == ["comment on 1", "comment on 2"]


async def test_actions_wait_for_an_active_connection(world: World, scenario: Scenario) -> None:
    draft = await create(world.admin, world.acme)

    response = await world.admin.client.post(
        f"/connections/{draft['id']}/actions/create_note", json={"input": {"title": "x"}}
    )

    assert response.status_code == 409


# --- Webhooks ---------------------------------------------------------------


def signed(body: bytes, *, delivery: str | None = "d-1", secret: str = WEBHOOK_SECRET) -> dict:
    headers = {"X-Fake-Signature": hmac_sha256(secret, body), "Content-Type": "application/json"}
    if delivery:
        headers["X-Fake-Delivery"] = delivery
    return headers


async def test_a_webhook_is_acknowledged_then_applied_like_a_sync(
    world: World, scenario: Scenario, anonymous, db: AsyncSession
) -> None:
    connection = await activate(world.admin, await create(world.admin, world.acme, level_rank=20))
    assert connection["webhook_url"].startswith("http://localhost:5180/api/v1/hooks/")
    hook = connection["webhook_url"].rsplit("/", 1)[1]
    body = webhook_body(item("w1", title="Pushed"), item("w2", restricted=True))

    response = await anonymous.post(f"/hooks/{hook}", content=body, headers=signed(body))

    assert response.status_code == 202
    assert response.json() == {"status": "accepted"}
    [delivery] = await db.scalars(select(WebhookDelivery))
    assert (delivery.status, delivery.event_count) == (DeliveryStatus.PENDING, 2)
    assert await jobs_named(db, "connections.apply_delivery") == [{"delivery_id": str(delivery.id)}]
    await db.commit()

    await engine.apply_delivery(delivery.id)

    stored = await items_of(db, connection["id"])
    assert (stored["w1"].title, stored["w1"].level_rank) == ("Pushed", 20)
    assert stored["w2"].level_rank == 30
    # Read by the owner: the admin cannot read w2, so the count is not theirs to see.
    deliveries = (
        await world.owner.client.get(f"/connections/{connection['id']}/deliveries")
    ).json()
    assert [(d["status"], d["event_count"], d["delivery_id"]) for d in deliveries] == [
        ("processed", 2, "d-1")
    ]
    assert set(deliveries[0]) == {
        "id",
        "received_at",
        "status",
        "delivery_id",
        "event_count",
        "processed_at",
        "message",
        "message_code",
        "message_params",
    }
    reloaded = await db.get(WebhookDelivery, delivery.id, populate_existing=True)
    assert reloaded.events is None
    # Webhook imports are not audited item by item.
    assert await audit_actions(db, "memory_item.") == []


async def test_a_replayed_delivery_is_ignored(
    world: World, scenario: Scenario, anonymous, db: AsyncSession
) -> None:
    connection = await activate(world.admin, await create(world.admin, world.acme))
    hook = connection["webhook_url"].rsplit("/", 1)[1]
    body = webhook_body(item("w1"))

    first = await anonymous.post(f"/hooks/{hook}", content=body, headers=signed(body))
    replay = await anonymous.post(f"/hooks/{hook}", content=body, headers=signed(body))

    assert first.status_code == 202
    assert (replay.status_code, replay.json()) == (200, {"status": "duplicate"})
    statuses = [
        d.status
        for d in await db.scalars(select(WebhookDelivery).order_by(WebhookDelivery.created_at))
    ]
    assert statuses == [DeliveryStatus.PENDING, DeliveryStatus.DUPLICATE]
    assert len(await jobs_named(db, "connections.apply_delivery")) == 1


async def test_a_bad_signature_is_refused_and_recorded(
    world: World, scenario: Scenario, anonymous, db: AsyncSession
) -> None:
    connection = await activate(world.admin, await create(world.admin, world.acme))
    hook = connection["webhook_url"].rsplit("/", 1)[1]
    body = webhook_body(item("w1"))

    response = await anonymous.post(
        f"/hooks/{hook}", content=body, headers=signed(body, secret="another-secret-value")
    )

    assert response.status_code == 401
    assert response.json() == {
        "detail": "The signature does not match.",
        "code": "webhook.rejected",
        "params": {"reason": "webhook_rejected"},
    }
    [delivery] = await db.scalars(select(WebhookDelivery))
    assert (delivery.status, delivery.events) == (DeliveryStatus.REJECTED, None)
    assert await items_of(db, connection["id"]) == {}
    assert await jobs_named(db, "connections.apply_delivery") == []


async def test_rejected_requests_are_recorded_a_few_times_an_hour_per_connection(
    world: World, scenario: Scenario, anonymous, db: AsyncSession
) -> None:
    connection = await activate(world.admin, await create(world.admin, world.acme))
    hook = f"/hooks/{connection['webhook_url'].rsplit('/', 1)[1]}"
    body = webhook_body(item("w1"))
    forged = signed(body, secret="another-secret-value")

    for _ in range(engine.REJECTED_DELIVERIES_PER_HOUR + 5):
        assert (await anonymous.post(hook, content=body, headers=forged)).status_code == 401

    rejected = await db.scalar(
        select(func.count())
        .select_from(WebhookDelivery)
        .where(WebhookDelivery.status == DeliveryStatus.REJECTED)
    )
    assert rejected == engine.REJECTED_DELIVERIES_PER_HOUR
    # An hour later, rejections are recorded again.
    await db.execute(
        update(WebhookDelivery).values(created_at=func.now() - timedelta(hours=1, minutes=1))
    )
    await db.commit()
    assert (await anonymous.post(hook, content=body, headers=forged)).status_code == 401
    total = await db.scalar(select(func.count()).select_from(WebhookDelivery))
    assert total == engine.REJECTED_DELIVERIES_PER_HOUR + 1


async def test_unknown_hooks_and_oversized_bodies_reveal_nothing(
    world: World, scenario: Scenario, anonymous, monkeypatch, db: AsyncSession
) -> None:
    draft = await create(world.admin, world.acme)
    body = webhook_body(item("w1"))

    unknown = await anonymous.post("/hooks/nothing-here", content=body, headers=signed(body))
    not_active = await anonymous.post(
        f"/hooks/{draft['webhook_url'].rsplit('/', 1)[1]}", content=body, headers=signed(body)
    )
    monkeypatch.setattr(router, "MAX_WEBHOOK_BYTES", 10)
    too_large = await anonymous.post("/hooks/nothing-here", content=body, headers=signed(body))

    assert (unknown.status_code, unknown.json()) == (
        404,
        {"detail": "Not found", "code": "webhook.not_found", "params": {}},
    )
    assert (not_active.status_code, not_active.text) == (404, unknown.text)
    assert too_large.status_code == 413
    assert await db.scalar(select(func.count()).select_from(WebhookDelivery)) == 0


async def test_the_generic_webhook_connector_works_end_to_end(
    world: World, anonymous, db: AsyncSession
) -> None:
    secret = "a-long-shared-secret-value"
    created = await create(
        world.admin,
        world.acme,
        connector="webhook",
        name="Alerts",
        config={"max_payload_bytes": 2000},
        secrets={"secret": secret},
    )
    assert created["capabilities"] == ["webhook"]
    connection = await activate(world.admin, created)
    assert connection["health"]["sentence"] == "Ready: changes arrive as the source sends them."
    hook = connection["webhook_url"].rsplit("/", 1)[1]
    body = b'{"external_id": "alert-7", "title": "Disk full", "body": "On db-1"}'
    headers = {
        "X-Syna-Signature": "sha256=" + hmac_sha256(secret, body),
        "X-Syna-Delivery": "a-7",
    }

    response = await anonymous.post(f"/hooks/{hook}", content=body, headers=headers)
    too_large = await anonymous.post(
        f"/hooks/{hook}", content=b"x" * 3000, headers={"X-Syna-Delivery": "big"}
    )
    unsigned = await anonymous.post(f"/hooks/{hook}", content=body)

    assert response.status_code == 202
    assert too_large.status_code == 413
    assert unsigned.status_code == 401
    pending = await db.scalar(
        select(WebhookDelivery.id).where(WebhookDelivery.status == DeliveryStatus.PENDING)
    )
    await db.commit()
    await engine.apply_delivery(pending)
    [stored] = (await items_of(db, connection["id"])).values()
    assert (stored.external_id, stored.title, stored.body, stored.source_type) == (
        "alert-7",
        "Disk full",
        "On db-1",
        "webhook",
    )
    assert stored.project_id == uuid.UUID(world.general)
    # It cannot be synced: it only receives.
    sync = await world.admin.client.post(f"/connections/{connection['id']}/sync", json={})
    assert sync.status_code == 409


async def test_a_delivery_that_could_not_be_stored_keeps_its_content_for_a_retry(
    world: World, scenario: Scenario, anonymous, db: AsyncSession, monkeypatch
) -> None:
    from syna.memory import service as memory_service

    connection = await activate(world.admin, await create(world.admin, world.acme))
    hook = connection["webhook_url"].rsplit("/", 1)[1]
    body = webhook_body(item("w1"), item("w2"))
    await anonymous.post(f"/hooks/{hook}", content=body, headers=signed(body))
    delivery_id = await db.scalar(select(WebhookDelivery.id))
    await db.commit()
    upsert = memory_service.upsert_source_item
    broken = True

    async def flaky(session, **options):
        if broken and options["item"].external_id == "w2":
            raise RuntimeError("the database went away")
        return await upsert(session, **options)

    monkeypatch.setattr(memory_service, "upsert_source_item", flaky)

    await engine.apply_delivery(delivery_id)

    delivery = await db.get(WebhookDelivery, delivery_id, populate_existing=True)
    assert (delivery.status, len(delivery.events)) == (DeliveryStatus.PENDING, 2)
    assert delivery.message == (
        "An item of the source could not be stored. The delivery is tried again later."
    )
    assert await items_of(db, connection["id"]) == {}
    await db.commit()

    broken = False
    await engine.apply_delivery(delivery_id)

    delivery = await db.get(WebhookDelivery, delivery_id, populate_existing=True)
    assert (delivery.status, delivery.events) == (DeliveryStatus.PROCESSED, None)
    assert set(await items_of(db, connection["id"])) == {"w1", "w2"}


async def test_a_delivery_for_a_paused_connection_is_dropped(
    world: World, scenario: Scenario, anonymous, db: AsyncSession
) -> None:
    connection = await activate(world.admin, await create(world.admin, world.acme))
    hook = connection["webhook_url"].rsplit("/", 1)[1]
    body = webhook_body(item("w1"))
    await anonymous.post(f"/hooks/{hook}", content=body, headers=signed(body))
    await world.admin.client.post(f"/connections/{connection['id']}/pause")
    delivery_id = await db.scalar(select(WebhookDelivery.id))
    await db.commit()

    await engine.apply_delivery(delivery_id)

    delivery = await db.get(WebhookDelivery, delivery_id, populate_existing=True)
    assert (delivery.status, delivery.events) == (DeliveryStatus.DROPPED, None)
    assert await db.scalar(select(func.count()).select_from(MemoryItem)) == 0
    assert await db.scalar(select(func.count()).select_from(Connection)) == 1


async def test_a_connector_can_answer_the_source_and_reads_the_request_unchanged(
    world: World, anonymous, monkeypatch, db: AsyncSession
) -> None:
    from syna.connections import registry

    from .connection_fakes import HooksConnector

    hooks = HooksConnector()
    monkeypatch.setitem(registry.get_registry().connectors, "hooks", hooks)
    connection = await activate(
        world.admin, await create(world.admin, world.acme, connector="hooks")
    )
    url = f"/hooks/{connection['webhook_url'].rsplit('/', 1)[1]}"
    challenge = b'{"type": "url_verification", "challenge": "3eZbrw1aBm"}'
    headers = {
        "X-Hooks-Token": TOKEN,
        "X-Slack-Signature": "v0=abc",
        "X-Slack-Request-Timestamp": "1531420618",
        "webhook-id": "msg_1",
        "Content-Type": "application/json",
    }

    answered = await anonymous.post(f"{url}?event=created", content=challenge, headers=headers)
    body = webhook_body(item("m1"))
    pushed = await anonymous.post(url, content=body, headers=headers)

    assert (answered.status_code, answered.json()) == (200, {"challenge": "3eZbrw1aBm"})
    assert answered.headers["content-type"] == "application/json"
    received = hooks.requests[0]
    assert received.body == challenge
    assert received.query == {"event": "created"}
    assert received.header("X-Slack-Signature") == "v0=abc"
    assert received.header("x-slack-request-timestamp") == "1531420618"
    assert received.header("Webhook-Id") == "msg_1"
    assert pushed.status_code == 202
    statuses = [
        (d.status, d.event_count)
        for d in await db.scalars(select(WebhookDelivery).order_by(WebhookDelivery.created_at))
    ]
    assert sorted(statuses) == [(DeliveryStatus.PENDING, 1), (DeliveryStatus.PROCESSED, 0)]
    # Only the delivery that carries items goes to the worker.
    assert len(await jobs_named(db, "connections.apply_delivery")) == 1


def test_a_discovery_field_that_takes_one_resource_keeps_a_string() -> None:
    git = registry.get_connector("git")
    github = registry.get_connector("github")
    assert git is not None
    assert github is not None

    # The selected marks: one id as a string is that id, not its characters.
    assert service.chosen_resources(git, {"branch": "main"}) == {"main"}
    assert service.chosen_resources(git, {"branch": ""}) == set()
    assert service.chosen_resources(github, {"repositories": ["octo/app"]}) == {"octo/app"}

    # One resource chosen in the wizard is stored as the string the field takes.
    stored = service._validate_config(
        git, {"url": "https://example.com/repo.git", "branch": ["dev"]}
    )
    assert stored["branch"] == "dev"
    kept = service._validate_config(github, {"repositories": ["octo/app"]})
    assert kept["repositories"] == ["octo/app"]


async def test_slack_gets_its_challenge_back_when_it_checks_the_address(
    world: World, anonymous, db: AsyncSession
) -> None:
    secret = "slack-signing-secret-value"
    created = await create(
        world.admin,
        world.acme,
        connector="slack",
        name="Slack",
        config={"channels": ["C0123456789"]},
        secrets={"bot_token": "xoxb-test-token-1234", "signing_secret": secret},
    )
    # Activating checks the bot token with Slack: the state is set directly instead.
    await db.execute(
        update(Connection)
        .where(Connection.id == uuid.UUID(created["id"]))
        .values(state=ConnectionState.ACTIVE)
    )
    await db.commit()
    body = json.dumps({"type": "url_verification", "challenge": "3eZbrw1aBm2rZgRN"}).encode()
    stamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "X-Slack-Request-Timestamp": stamp,
        "X-Slack-Signature": "v0=" + hmac_sha256(secret, f"v0:{stamp}:".encode() + body),
    }

    response = await anonymous.post(
        f"/hooks/{created['webhook_url'].rsplit('/', 1)[1]}", content=body, headers=headers
    )

    assert (response.status_code, response.text) == (200, "3eZbrw1aBm2rZgRN")
    assert response.headers["content-type"].startswith("text/plain")
