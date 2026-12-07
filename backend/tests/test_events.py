"""``syna.events``: emit, sinks and subscribers, and the audit log built on them."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.audit.models import AuditEvent
from syna.events import Event
from syna.extensions import registry

from .conftest import PASSWORD, Api, World


def actions(items: list[dict]) -> list[str]:
    return [item["action"] for item in items]


# --- emit -------------------------------------------------------------------


async def test_emit_stores_the_event_with_the_change_or_not_at_all(db: AsyncSession) -> None:
    workspace_id, target_id = uuid.uuid4(), uuid.uuid4()

    await events.emit(db, "thing.create", workspace_id=workspace_id)
    await db.rollback()
    assert await db.scalar(select(func.count()).select_from(AuditEvent)) == 0

    event = await events.emit(
        db,
        "thing.create",
        workspace_id=workspace_id,
        target_type="thing",
        target_id=target_id,
        metadata={"id": target_id, "when": datetime(2026, 1, 1, tzinfo=UTC)},
    )
    await db.commit()

    stored = await db.scalar(select(AuditEvent))
    assert stored is not None
    assert (stored.action, stored.outcome, stored.workspace_id) == (
        "thing.create",
        "success",
        workspace_id,
    )
    assert (stored.target_type, stored.target_id) == ("thing", str(target_id))
    assert stored.details == {"id": str(target_id), "when": "2026-01-01T00:00:00Z"}
    assert stored.created_at == event.occurred_at
    # Outside a request there is no actor and no address.
    assert (stored.actor_user_id, stored.actor_token_id, stored.ip) == (None, None, None)


async def test_subscribers_and_extension_sinks_receive_events(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    received: list[tuple[str, str]] = []

    async def on_any(session: AsyncSession, event: Event) -> None:
        assert session is db
        received.append(("any", event.action))

    async def on_page(session: AsyncSession, event: Event) -> None:
        received.append(("page", event.action))

    class Sink:
        async def record(self, session: AsyncSession, event: Event) -> None:
            received.append(("sink", event.action))

    monkeypatch.setattr(registry, "audit_sinks", [Sink()])
    events.subscribe(on_any)
    events.subscribe(on_page, actions={"page.create"})
    try:
        await events.emit(db, "page.create")
        await events.emit(db, "page.delete")
    finally:
        events.unsubscribe(on_any)
        events.unsubscribe(on_page)
    await events.emit(db, "page.create")

    assert received == [
        ("sink", "page.create"),
        ("any", "page.create"),
        ("page", "page.create"),
        ("sink", "page.delete"),
        ("any", "page.delete"),
        ("sink", "page.create"),
    ]


async def test_payload_reaches_subscribers_and_is_never_stored(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    received: list[Event] = []
    recorded: list[tuple[str, dict]] = []

    async def handler(session: AsyncSession, event: Event) -> None:
        received.append(event)

    class Sink:
        async def record(self, session: AsyncSession, event: Event) -> None:
            recorded.append((event.action, event.payload))

    monkeypatch.setattr(registry, "audit_sinks", [Sink()])
    events.subscribe(handler)
    try:
        await events.emit(db, "thing.rename", payload={"title": "Secret plan"})
        await events.emit(db, "thing.change_content", payload={"text": "body"}, audit=False)
    finally:
        events.unsubscribe(handler)
    await db.commit()

    assert [event.payload for event in received] == [{"title": "Secret plan"}, {"text": "body"}]
    # The audit sinks are skipped on request, and what they store never holds the payload.
    # An extension sink does not receive it either.
    assert recorded == [("thing.rename", {})]
    stored = (await db.scalars(select(AuditEvent))).all()
    assert [(event.action, event.details) for event in stored] == [("thing.rename", {})]


async def test_audit_events_cannot_be_changed_or_deleted(db: AsyncSession) -> None:
    await events.emit(db, "thing.create")
    await db.commit()

    for statement in (
        update(AuditEvent).values(action="tampered"),
        delete(AuditEvent),
        text("TRUNCATE audit_events"),
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            await db.execute(statement)
        await db.rollback()

    assert await db.scalar(select(AuditEvent.action)) == "thing.create"


# --- What is recorded -------------------------------------------------------


async def test_account_events_are_recorded_at_instance_level(
    api: Api, anonymous: AsyncClient
) -> None:
    owner = await api.setup()
    credentials = {"email": owner.email, "password": PASSWORD}
    await anonymous.post("/auth/login", json={**credentials, "password": "wrong-password"})
    await anonymous.post("/auth/login", json={"email": "nobody@example.com", "password": "x"})
    await anonymous.post("/auth/login", json=credentials)
    await anonymous.post("/auth/logout")
    _, token = await api.token(owner, name="CI")
    await owner.client.delete(f"/auth/tokens/{token['id']}")

    log = await api.audit(owner)

    assert actions(log) == [
        "token.revoke",
        "token.create",
        "auth.sign_out",
        "auth.sign_in",
        "auth.sign_in",
        "auth.sign_in",
        "instance.setup",
        "user.create",
    ]
    assert [event["outcome"] for event in log[3:6]] == ["success", "failure", "failure"]
    unknown, wrong_password = log[4], log[5]
    assert unknown["actor"] is None
    assert unknown["metadata"] == {"email": "nobody@example.com", "reason": "invalid_credentials"}
    assert wrong_password["metadata"]["email"] == owner.email
    setup = log[6]
    assert setup["actor"] == {
        "user_id": str(owner.id),
        "name": "Olivia Owner",
        "email": owner.email,
        "token_id": None,
        "token_name": None,
    }
    assert setup["ip"] == "127.0.0.1"
    assert all(event["workspace_id"] is None for event in log)
    assert "password" not in str(log)


async def test_refused_setup_and_deactivated_sign_in_are_recorded(
    api: Api, anonymous: AsyncClient, world: World
) -> None:
    await world.owner.client.patch(f"/instance/users/{world.viewer.id}", json={"is_active": False})
    await anonymous.post("/auth/login", json={"email": world.viewer.email, "password": PASSWORD})
    await world.owner.client.patch(f"/instance/users/{world.viewer.id}", json={"is_active": True})
    await world.owner.client.patch(
        f"/instance/users/{world.viewer.id}", json={"is_instance_admin": True}
    )
    await world.owner.client.patch(
        f"/instance/users/{world.viewer.id}", json={"is_instance_admin": False}
    )
    await world.owner.client.patch("/instance/settings", json={"workspace_creation": "everyone"})

    log = await api.audit(world.owner)

    assert actions(log)[:6] == [
        "instance.change_settings",
        "user.revoke_instance_admin",
        "user.grant_instance_admin",
        "user.reactivate",
        "auth.sign_in",
        "user.deactivate",
    ]
    refused, deactivated = log[4], log[5]
    assert refused["outcome"] == "failure"
    assert refused["metadata"]["reason"] == "deactivated"
    assert refused["actor"]["user_id"] == str(world.viewer.id)
    assert deactivated["target_id"] == str(world.viewer.id)
    assert deactivated["metadata"] == {
        "email": world.viewer.email,
        "revoked": {"sessions": 1, "tokens": 0},
    }


async def test_invalid_setup_token_is_recorded(anonymous: AsyncClient, api: Api) -> None:
    await anonymous.post(
        "/auth/setup",
        json={"setup_token": "guess", "email": "a@example.com", "name": "A", "password": PASSWORD},
    )
    owner = await api.setup()

    log = await api.audit(owner, action="instance.setup")

    assert [(event["outcome"], event["metadata"]) for event in log] == [
        ("success", {}),
        ("failure", {"reason": "invalid_token"}),
    ]


async def test_workspace_changes_are_recorded_in_the_workspace_log(api: Api, world: World) -> None:
    owner, acme = world.owner.client, f"/workspaces/{world.acme}"
    before = len(await api.audit(world.owner, world.acme))
    member = f"{acme}/members/{world.viewer.id}"

    level = (
        await owner.post(f"{acme}/levels", json={"name": "Board", "rank": 40, "color": "#000000"})
    ).json()
    await owner.patch(f"{acme}/levels/{level['id']}", json={"name": "Board only"})
    await owner.patch(member, json={"role": "editor", "clearance_rank": 20})
    await owner.patch(member, json={"status": "suspended"})
    await owner.patch(member, json={"status": "active"})
    await owner.patch(
        f"/projects/{world.secret}", json={"visibility": "workspace", "confirm_widening": True}
    )
    await owner.patch(f"/projects/{world.secret}", json={"default_level_rank": 0, "name": "Open"})
    project_member = f"/projects/{world.secret}/members"
    await owner.post(project_member, json={"user_id": str(world.viewer.id)})
    await owner.patch(f"{project_member}/{world.viewer.id}", json={"role": "viewer"})
    await owner.delete(f"{project_member}/{world.viewer.id}")
    invited = (
        await owner.post(
            f"{acme}/invites",
            json={"email": "x@example.com", "role": "viewer", "clearance_rank": 0},
        )
    ).json()
    await owner.delete(f"{acme}/invites/{invited['id']}")
    await owner.patch(f"{acme}/settings", json={"external_processing_max_rank": 10})
    _, token = await api.token(world.viewer, workspace_id=world.acme)
    await owner.delete(member)

    log = await api.audit(world.owner, world.acme)
    new = log[: len(log) - before]

    assert actions(new)[::-1] == [
        "level.create",
        "level.update",
        "member.change_clearance",
        "member.change_role",
        "member.change_status",
        "member.change_status",
        "project.change_visibility",
        "project.rename",
        "project.change_default_level",
        "project_member.add",
        "project_member.change_role",
        "project_member.remove",
        "invite.create",
        "invite.revoke",
        "workspace.change_settings",
        "token.create",
        "token.revoke",
        "member.remove",
    ]
    by_action = {event["action"]: event for event in new}
    assert by_action["member.change_role"]["metadata"] == {
        "email": world.viewer.email,
        "from": "viewer",
        "to": "editor",
    }
    assert by_action["member.change_role"]["target_id"] == str(world.viewer.id)
    assert by_action["project.change_visibility"]["metadata"]["from"] == "private"
    assert by_action["project.change_visibility"]["metadata"]["to"] == "workspace"
    assert by_action["workspace.change_settings"]["metadata"] == {
        "changes": {"external_processing_max_rank": {"from": None, "to": 10}}
    }
    assert by_action["member.remove"]["metadata"]["revoked_tokens"] == 1
    assert by_action["token.create"]["actor"]["user_id"] == str(world.viewer.id)
    assert by_action["token.create"]["target_id"] == token["id"]
    assert all(event["workspace_id"] == world.acme for event in new)
    assert all(event["actor"] is not None and event["ip"] for event in new)


async def test_workspace_and_project_settings_changes_are_recorded(api: Api, world: World) -> None:
    owner, acme, general = world.owner.client, f"/workspaces/{world.acme}", world.general
    before = len(await api.audit(world.owner, world.acme))

    renamed = await owner.patch(acme, json={"name": "Acme Inc", "slug": "acme-inc"})
    assert renamed.status_code == 200
    await owner.patch(acme, json={"name": "Acme Inc", "slug": "acme-inc"})
    changed = {"name": "Main", "fact_review_mode": "queue"}
    assert (await owner.patch(f"/projects/{general}", json=changed)).status_code == 200
    await owner.patch(f"/projects/{general}", json=changed)

    log = await api.audit(world.owner, world.acme)
    new = log[: len(log) - before]
    # Patches that change nothing record nothing.
    assert actions(new)[::-1] == [
        "workspace.update",
        "project.rename",
        "project.change_fact_review_mode",
    ]
    by_action = {event["action"]: event for event in new}
    assert by_action["workspace.update"]["metadata"] == {
        "changes": {
            "name": {"from": "Acme", "to": "Acme Inc"},
            "slug": {"from": "acme", "to": "acme-inc"},
        }
    }
    assert by_action["workspace.update"]["target_id"] == world.acme
    assert by_action["project.rename"]["metadata"] == {
        "name": "General",
        "from": "General",
        "to": "Main",
    }
    assert by_action["project.change_fact_review_mode"]["metadata"] == {
        "name": "Main",
        "from": "auto",
        "to": "queue",
    }
    assert all(event["target_id"] == general for event in new[:2])


async def test_world_setup_left_its_trail(api: Api, world: World) -> None:
    """Creating the workspace, inviting and joining are events too."""
    log = await api.audit(world.owner, world.acme)

    assert actions(log)[::-1] == [
        "workspace.create",
        "invite.create",
        "invite.accept",
        "invite.create",
        "invite.accept",
        "invite.create",
        "invite.accept",
        "project.create",
    ]
    accepted = log[-3]
    assert accepted["actor"]["email"] == "admin@example.com"
    assert accepted["metadata"] == {
        "email": "admin@example.com",
        "role": "admin",
        "clearance_rank": 20,
    }


async def test_actions_through_a_token_record_the_token(api: Api, world: World) -> None:
    client, token = await api.token(world.admin, workspace_id=world.acme)

    created = await client.post(
        f"/workspaces/{world.acme}/levels", json={"name": "Board", "rank": 40, "color": "#000000"}
    )
    assert created.status_code == 201

    [event] = await api.audit(world.owner, world.acme, action="level.create")
    assert event["actor"]["user_id"] == str(world.admin.id)
    assert event["actor"]["token_id"] == token["id"]
    assert event["actor"]["token_name"] == token["name"]

    [own] = await api.audit(world.owner, world.acme, action="workspace.create")
    assert own["actor"]["token_id"] is None
    assert own["actor"]["token_name"] is None

    # An account-wide token is the personal label of its owner: not told to the workspace.
    wide, _ = await api.token(world.admin, name="Admin laptop")
    assert (
        await wide.post(
            f"/workspaces/{world.acme}/levels",
            json={"name": "Vault", "rank": 50, "color": "#000000"},
        )
    ).status_code == 201
    [vault] = [
        event
        for event in await api.audit(world.owner, world.acme, action="level.create")
        if event["metadata"].get("name") == "Vault"
    ]
    assert vault["actor"]["token_id"] is not None
    assert vault["actor"]["token_name"] is None
    [mine] = [
        event
        for event in await api.audit(world.admin, world.acme, action="level.create")
        if event["metadata"].get("name") == "Vault"
    ]
    assert mine["actor"]["token_name"] == "Admin laptop"


# --- Reading the log --------------------------------------------------------


async def test_workspace_audit_log_is_for_owners_and_admins(
    anonymous: AsyncClient, world: World
) -> None:
    url = f"/workspaces/{world.acme}/audit"

    assert (await world.owner.client.get(url)).status_code == 200
    assert (await world.admin.client.get(url)).status_code == 200
    assert (await world.editor.client.get(url)).status_code == 403
    assert (await world.viewer.client.get(url)).status_code == 403
    assert (await world.outsider.client.get(url)).status_code == 404
    assert (await anonymous.get(url)).status_code == 401


async def test_workspace_log_only_holds_events_of_that_workspace(api: Api, world: World) -> None:
    acme = await api.audit(world.owner, world.acme)
    other = await api.audit(world.owner, world.other)
    instance = await api.audit(world.owner)

    assert {event["workspace_id"] for event in acme} == {world.acme}
    assert {event["workspace_id"] for event in other} == {world.other}
    assert {event["workspace_id"] for event in instance} == {None}
    assert "auth.sign_in" not in actions(acme)
    assert "invite.accept" not in actions(instance)


async def test_audit_log_filters(api: Api, world: World) -> None:
    invites = await api.audit(world.owner, world.acme, action="invite.create")
    assert len(invites) == 3
    assert set(actions(invites)) == {"invite.create"}

    by_admin = await api.audit(world.owner, world.acme, actor=str(world.admin.id))
    assert actions(by_admin) == ["invite.accept"]

    now = datetime.now(UTC)
    future = (now + timedelta(minutes=1)).isoformat()
    past = (now - timedelta(minutes=1)).isoformat()
    everything = await api.audit(world.owner, world.acme)
    assert await api.audit(world.owner, world.acme, since=future) == []
    assert await api.audit(world.owner, world.acme, until=past) == []
    assert await api.audit(world.owner, world.acme, since=past, until=future) == everything
    middle = everything[3]["occurred_at"]
    assert len(await api.audit(world.owner, world.acme, since=middle)) == 4
    assert len(await api.audit(world.owner, world.acme, until=middle)) == len(everything) - 4


async def test_audit_log_is_paginated_newest_first(world: World) -> None:
    url = f"/workspaces/{world.acme}/audit"
    everything = (await world.owner.client.get(url)).json()
    assert everything["next_cursor"] is None
    assert len(everything["items"]) == 8

    seen, cursor, pages = [], None, 0
    while True:
        params = {"limit": 3} | ({"cursor": cursor} if cursor else {})
        page = (await world.owner.client.get(url, params=params)).json()
        seen += page["items"]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert pages == 3
    assert seen == everything["items"]
    times = [item["occurred_at"] for item in seen]
    assert times == sorted(times, reverse=True)
    assert (await world.owner.client.get(url, params={"limit": 0})).status_code == 422


async def test_audit_cursor_from_another_log_reveals_nothing(api: Api, world: World) -> None:
    """A cursor is a position in time, never a lookup: an event id of another workspace or
    of the instance log is refused like any malformed cursor, and a cursor issued for
    another log only positions the reader in their own."""
    [newest_other, *_] = await api.audit(world.owner, world.other)
    [newest_instance, *_] = await api.audit(world.owner)
    acme = f"/workspaces/{world.acme}/audit"

    for cursor in (newest_other["id"], newest_instance["id"]):
        refused = await world.admin.client.get(acme, params={"cursor": cursor})
        assert refused.status_code == 422
        assert refused.json()["code"] == "audit.invalid_cursor"
    other = await world.owner.client.get(f"/workspaces/{world.other}/audit", params={"limit": 1})
    cursor = other.json()["next_cursor"]
    assert cursor is not None
    page = (await world.admin.client.get(acme, params={"cursor": cursor})).json()
    assert all(event["workspace_id"] == world.acme for event in page["items"])


async def test_workspace_and_project_icons_are_set_removed_and_recorded(
    api: Api, world: World
) -> None:
    owner, acme, general = world.owner.client, f"/workspaces/{world.acme}", world.general
    before = len(await api.audit(world.owner, world.acme))

    assert (await owner.get(acme)).json()["icon"] is None
    set_workspace = await owner.patch(acme, json={"icon": "🚀"})
    assert set_workspace.json()["icon"] == "🚀"
    # A patch without the icon leaves it alone; the same icon records nothing.
    assert (await owner.patch(acme, json={"name": "Acme"})).json()["icon"] == "🚀"
    await owner.patch(acme, json={"icon": "🚀"})
    set_project = await owner.patch(f"/projects/{general}", json={"icon": "📚"})
    assert set_project.json()["icon"] == "📚"
    listed = await owner.get(f"{acme}/projects")
    assert {item["id"]: item["icon"] for item in listed.json()}[general] == "📚"
    assert (await owner.patch(f"/projects/{general}", json={"icon": "  "})).status_code == 422
    assert (await owner.patch(acme, json={"icon": "x" * 65})).status_code == 422

    log = await api.audit(world.owner, world.acme)
    new = log[: len(log) - before]
    assert actions(new)[::-1] == ["workspace.update", "project.change_icon"]
    by_action = {event["action"]: event for event in new}
    assert by_action["workspace.update"]["metadata"] == {
        "changes": {"icon": {"from": None, "to": "🚀"}}
    }
    assert by_action["project.change_icon"]["metadata"]["to"] == "📚"

    cleared_workspace = await owner.patch(acme, json={"icon": None})
    cleared_project = await owner.patch(f"/projects/{general}", json={"icon": None})
    assert cleared_workspace.json()["icon"] is None
    assert cleared_project.json()["icon"] is None


async def test_only_admins_change_icons(api: Api, world: World) -> None:
    viewer = world.viewer.client
    assert (await viewer.patch(f"/workspaces/{world.acme}", json={"icon": "🚀"})).status_code == 403
    assert (
        await viewer.patch(f"/projects/{world.general}", json={"icon": "📚"})
    ).status_code == 403
