"""The instance: public description, setup token, settings and user administration."""

import logging
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import PersonalAccessToken, UserSession
from syna.config import get_settings
from syna.instance import services, setup
from syna.instance.models import InstanceSetting
from syna.security import hash_token

from .conftest import PASSWORD, SETUP_TOKEN, Api, World

ACCOUNT = {"email": "owner@example.com", "name": "Olivia Owner", "password": PASSWORD}


@pytest.fixture
def generated_setup_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run as an instance without SYNA_SETUP_TOKEN."""
    monkeypatch.setattr(get_settings(), "setup_token", None)


# --- GET /instance ----------------------------------------------------------


async def test_instance_is_described_to_anonymous_callers(api: Api, anonymous: AsyncClient) -> None:
    fresh = (await anonymous.get("/instance")).json()

    assert fresh == {
        "edition": "community",
        "setup_required": True,
        "auth_providers": [{"key": "local", "label": "Email and password", "kind": "password"}],
        "capabilities": [
            "access_overview",
            "ask",
            "attachments",
            "audit_log",
            "automations",
            "capture",
            "comments",
            "connections",
            "databases",
            "exports",
            "fact_review",
            "files",
            "imports",
            "ingest",
            "instance_admin",
            "instance_status",
            "invites",
            "knowledge_graph",
            "knowledge_health",
            "mcp",
            "memory",
            "messaging",
            "models",
            "notifications",
            "pages",
            "personal_access_tokens",
            "public_links",
            "realtime",
            "sample_workspace",
            "search",
            "single_sign_on",
            "skills",
            "snippets",
            "synced_blocks",
            "two_step_verification",
            "whiteboards",
            "workspace_agents",
            "workspace_settings",
        ],
        "mcp_url": "http://localhost:5180/mcp",
        "version": None,
        "upload_max_mb": None,
        "services": None,
        "push_public_key": None,
        "push_relay_url": None,
        "palette": "pine",
        "font_pair": "syna",
        "page_layout": "stacked",
        "can_create_workspace": None,
        "ask_agent_mode": True,
        "maps": None,
        "app_contract": 1,
        "app_offline": True,
    }

    await api.setup()
    assert (await anonymous.get("/instance")).json() == {**fresh, "setup_required": False}


async def test_instance_tells_authenticated_callers_what_is_configured(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await api.setup()

    info = (await owner.client.get("/instance")).json()
    assert info["version"] == "0.1.0"
    assert info["upload_max_mb"] == 25
    # Nothing registers a model provider or a mail server yet.
    assert info["services"] == {
        "chat_model": False,
        "email": False,
        "embedding_model": False,
        "fast_model": False,
    }

    monkeypatch.setitem(services._checks, "email", lambda: True)
    assert (await owner.client.get("/instance")).json()["services"]["email"] is True


# --- Setup token ------------------------------------------------------------


async def test_setup_requires_the_setup_token(anonymous: AsyncClient) -> None:
    missing = await anonymous.post("/auth/setup", json=ACCOUNT)
    wrong = await anonymous.post("/auth/setup", json={**ACCOUNT, "setup_token": "guess"})

    assert missing.status_code == 422
    assert wrong.status_code == 403
    assert (await anonymous.get("/auth/status")).json()["setup_required"] is True
    assert "syna_session" not in anonymous.cookies

    right = await anonymous.post("/auth/setup", json={**ACCOUNT, "setup_token": SETUP_TOKEN})
    assert right.status_code == 201


@pytest.mark.usefixtures("generated_setup_token")
async def test_generated_setup_token_is_stored_hashed_and_replaced_by_a_new_one(
    db: AsyncSession,
) -> None:
    assert await setup.verify_setup_token(db, "anything") is False

    token = await setup.new_setup_token(db)
    assert len(token) >= 32
    assert await setup.verify_setup_token(db, token) is True
    assert await setup.verify_setup_token(db, SETUP_TOKEN) is False
    [stored] = (await db.execute(select(InstanceSetting.key, InstanceSetting.value))).all()
    assert tuple(stored) == (setup.SETUP_TOKEN_HASH_KEY, hash_token(token))
    assert token not in str(tuple(stored))

    replaced = await setup.new_setup_token(db)
    assert replaced != token
    assert await setup.verify_setup_token(db, token) is False
    assert await setup.verify_setup_token(db, replaced) is True


@pytest.mark.usefixtures("generated_setup_token")
async def test_startup_logs_the_generated_token_and_setup_consumes_it(
    anonymous: AsyncClient, db: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="syna.setup"):
        await setup.announce_setup_token(db)
    [record] = caplog.records
    token = record.args[0]
    assert record.levelno == logging.WARNING
    assert await setup.verify_setup_token(db, token)
    assert await db.scalar(select(InstanceSetting.value)) == hash_token(token)

    # A second start cannot print it again: it says how to get a new one.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="syna.setup"):
        await setup.announce_setup_token(db)
    assert token not in caplog.text
    assert "syna admin setup-token" in caplog.text
    assert await setup.verify_setup_token(db, token)

    refused = await anonymous.post("/auth/setup", json={**ACCOUNT, "setup_token": SETUP_TOKEN})
    assert refused.status_code == 403
    done = await anonymous.post("/auth/setup", json={**ACCOUNT, "setup_token": token})
    assert done.status_code == 201

    # One-time: the hash is gone, and nothing is announced once an account exists.
    assert await db.scalar(select(InstanceSetting.id)) is None
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="syna.setup"):
        await setup.announce_setup_token(db)
    assert caplog.records == []


async def test_startup_does_not_print_a_configured_token(
    db: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="syna.setup"):
        await setup.announce_setup_token(db)

    assert "SYNA_SETUP_TOKEN" in caplog.text
    assert SETUP_TOKEN not in caplog.text


# --- Instance settings ------------------------------------------------------


async def test_workspace_creation_can_be_reserved_to_instance_admins(world: World) -> None:
    admin, member = world.owner.client, world.editor.client
    assert (await admin.get("/instance/settings")).json() == {
        "workspace_creation": "everyone",
        "mcp_enabled": True,
        "palette": "pine",
        "font_pair": "syna",
        "page_layout": "stacked",
        "ask_agent_mode": True,
        "linking": "off",
        "linking_hosts": [],
        "accept_links": False,
        "agents_enabled": True,
        "app_enabled": True,
        "app_offline_enabled": True,
        "push_enabled": None,
        "app_push_enabled": False,
    }
    assert (await member.get("/instance")).json()["can_create_workspace"] is True
    assert (await member.post("/workspaces", json={"name": "Side project"})).status_code == 201

    changed = await admin.patch(
        "/instance/settings", json={"workspace_creation": "instance_admins"}
    )
    assert changed.status_code == 200
    assert changed.json() == {
        "workspace_creation": "instance_admins",
        "mcp_enabled": True,
        "palette": "pine",
        "font_pair": "syna",
        "page_layout": "stacked",
        "ask_agent_mode": True,
        "linking": "off",
        "linking_hosts": [],
        "accept_links": False,
        "agents_enabled": True,
        "app_enabled": True,
        "app_offline_enabled": True,
        "push_enabled": None,
        "app_push_enabled": False,
    }

    assert (await member.get("/instance")).json()["can_create_workspace"] is False
    assert (await admin.get("/instance")).json()["can_create_workspace"] is True
    refused = await member.post("/workspaces", json={"name": "Another"})
    assert (refused.status_code, refused.json()["code"]) == (403, "workspace.creation_restricted")
    assert (await admin.post("/workspaces", json={"name": "Official"})).status_code == 201
    invalid = await admin.patch("/instance/settings", json={"workspace_creation": "nobody"})
    assert invalid.status_code == 422


async def test_palette_is_chosen_by_the_instance_admin_and_shown_to_everyone(
    world: World, anonymous: AsyncClient
) -> None:
    admin = world.owner.client
    assert (await anonymous.get("/instance")).json()["palette"] == "pine"

    changed = await admin.patch("/instance/settings", json={"palette": "indigo"})
    assert changed.status_code == 200
    assert changed.json()["palette"] == "indigo"
    assert changed.json()["workspace_creation"] == "everyone"
    assert (await anonymous.get("/instance")).json()["palette"] == "indigo"

    audit = (await admin.get("/instance/audit")).json()
    change = next(e for e in audit["items"] if e["action"] == "instance.change_settings")
    assert change["metadata"]["changes"] == {"palette": "indigo"}

    invalid = await admin.patch("/instance/settings", json={"palette": "#ff0000"})
    assert invalid.status_code == 422
    refused = await world.admin.client.patch("/instance/settings", json={"palette": "plum"})
    assert refused.status_code == 403


async def test_font_pair_is_chosen_by_the_instance_admin_and_shown_to_everyone(
    world: World, anonymous: AsyncClient
) -> None:
    admin = world.owner.client
    assert (await anonymous.get("/instance")).json()["font_pair"] == "syna"

    changed = await admin.patch("/instance/settings", json={"font_pair": "editorial"})
    assert changed.status_code == 200
    assert changed.json()["font_pair"] == "editorial"
    assert changed.json()["palette"] == "pine"
    assert (await anonymous.get("/instance")).json()["font_pair"] == "editorial"

    audit = (await admin.get("/instance/audit")).json()
    change = next(e for e in audit["items"] if e["action"] == "instance.change_settings")
    assert change["metadata"]["changes"] == {"font_pair": "editorial"}

    invalid = await admin.patch("/instance/settings", json={"font_pair": "Comic Sans"})
    assert invalid.status_code == 422
    refused = await world.admin.client.patch("/instance/settings", json={"font_pair": "inter"})
    assert refused.status_code == 403


async def test_only_instance_admins_reach_the_operator_endpoints(
    api: Api, anonymous: AsyncClient, world: World
) -> None:
    """Being the owner or admin of a workspace is not being an operator."""
    token_client, _ = await api.token(world.owner)
    requests = [
        ("GET", "/instance/settings", None),
        ("PATCH", "/instance/settings", {"workspace_creation": "instance_admins"}),
        ("GET", "/instance/users", None),
        ("PATCH", f"/instance/users/{world.viewer.id}", {"is_active": False}),
        ("GET", "/instance/audit", None),
    ]
    for method, url, body in requests:
        assert (await anonymous.request(method, url, json=body)).status_code == 401
        assert (await world.admin.client.request(method, url, json=body)).status_code == 403
        # Not even the instance admin through a token: it takes a browser session.
        assert (await token_client.request(method, url, json=body)).status_code == 403
    assert (await world.owner.client.get("/instance/settings")).json() == {
        "workspace_creation": "everyone",
        "mcp_enabled": True,
        "palette": "pine",
        "font_pair": "syna",
        "page_layout": "stacked",
        "ask_agent_mode": True,
        "linking": "off",
        "linking_hosts": [],
        "accept_links": False,
        "agents_enabled": True,
        "app_enabled": True,
        "app_offline_enabled": True,
        "push_enabled": None,
        "app_push_enabled": False,
    }


# --- Users ------------------------------------------------------------------


async def test_instance_admin_lists_accounts_without_workspace_data(world: World) -> None:
    users = (await world.owner.client.get("/instance/users")).json()

    assert [user["email"] for user in users] == [
        "owner@example.com",
        "admin@example.com",
        "editor@example.com",
        "viewer@example.com",
        "outsider@example.com",
    ]
    assert set(users[0]) == {
        "id",
        "email",
        "name",
        "is_instance_admin",
        "is_active",
        "two_step_enabled",
        "created_at",
    }
    assert [user["is_instance_admin"] for user in users] == [True, False, False, False, False]
    paged = (
        await world.owner.client.get("/instance/users", params={"limit": 2, "offset": 1})
    ).json()
    assert [user["email"] for user in paged] == ["admin@example.com", "editor@example.com"]


async def test_deactivating_a_user_ends_sessions_and_revokes_tokens(
    api: Api, db: AsyncSession, world: World
) -> None:
    token_client, _ = await api.token(world.editor)
    acme = uuid.UUID(world.acme)

    response = await world.owner.client.patch(
        f"/instance/users/{world.editor.id}", json={"is_active": False}
    )
    assert response.status_code == 200
    assert response.json()["is_active"] is False

    assert (await world.editor.client.get("/auth/me")).status_code == 401
    assert (await token_client.get("/auth/me")).status_code == 401
    assert (
        await db.scalar(select(UserSession.id).where(UserSession.user_id == world.editor.id))
        is None
    )
    assert (
        await db.scalar(
            select(PersonalAccessToken.id).where(PersonalAccessToken.user_id == world.editor.id)
        )
        is None
    )
    # Whoever computes a scope for them (a job, a saved chat) gets nothing either.
    assert await permissions.list_project_access(db, world.editor.principal) == []
    assert await permissions.get_workspace_access(db, world.editor.principal, acme) is None

    login = await world.editor.client.post(
        "/auth/login", json={"email": world.editor.email, "password": PASSWORD}
    )
    assert login.status_code == 403
    member = next(
        m
        for m in (await world.owner.client.get(f"/workspaces/{world.acme}/members")).json()
        if m["user_id"] == str(world.editor.id)
    )
    assert member["account_active"] is False


async def test_reactivated_user_signs_in_again_with_the_same_memberships(world: World) -> None:
    url = f"/instance/users/{world.editor.id}"
    await world.owner.client.patch(url, json={"is_active": False})

    assert (await world.owner.client.patch(url, json={"is_active": True})).json()["is_active"]

    login = await world.editor.client.post(
        "/auth/login", json={"email": world.editor.email, "password": PASSWORD}
    )
    assert login.status_code == 200
    assert world.acme in {workspace["id"] for workspace in login.json()["workspaces"]}


async def test_instance_admin_role_is_granted_and_revoked(world: World) -> None:
    url = f"/instance/users/{world.admin.id}"

    granted = await world.owner.client.patch(url, json={"is_instance_admin": True})
    assert granted.json()["is_instance_admin"] is True
    assert (await world.admin.client.get("/instance/users")).status_code == 200

    revoked = await world.admin.client.patch(
        f"/instance/users/{world.owner.id}", json={"is_instance_admin": False}
    )
    assert revoked.json()["is_instance_admin"] is False
    assert (await world.owner.client.get("/instance/users")).status_code == 403
    assert (
        await world.admin.client.patch(f"/instance/users/{uuid.uuid4()}", json={})
    ).status_code == 404


async def test_instance_always_keeps_an_active_instance_admin(world: World) -> None:
    owner_url = f"/instance/users/{world.owner.id}"
    admin_url = f"/instance/users/{world.admin.id}"
    owner = world.owner.client

    assert (await owner.patch(owner_url, json={"is_instance_admin": False})).status_code == 409
    assert (await owner.patch(owner_url, json={"is_active": False})).status_code == 409

    # A deactivated second admin does not count.
    await owner.patch(admin_url, json={"is_instance_admin": True})
    await owner.patch(admin_url, json={"is_active": False})
    assert (await owner.patch(owner_url, json={"is_instance_admin": False})).status_code == 409

    await owner.patch(admin_url, json={"is_active": True})
    assert (await owner.patch(owner_url, json={"is_active": False})).status_code == 200
    assert (await owner.get("/auth/me")).status_code == 401


async def test_instance_admin_has_no_access_to_workspace_content(
    api: Api, db: AsyncSession, world: World
) -> None:
    """The owner of the world is the instance admin; this workspace is someone else's."""
    theirs = await api.create_workspace(world.outsider, "Theirs")
    project = await api.default_project(world.outsider, theirs["id"])
    private = await api.create_project(world.outsider, theirs["id"], "Plans", visibility="private")
    operator = world.owner

    assert await permissions.is_instance_admin(db, operator.principal)
    assert (
        await permissions.list_project_access(
            db, operator.principal, workspace_id=uuid.UUID(theirs["id"])
        )
        == []
    )
    for url in (
        f"/workspaces/{theirs['id']}",
        f"/workspaces/{theirs['id']}/members",
        f"/workspaces/{theirs['id']}/projects",
        f"/workspaces/{theirs['id']}/levels",
        f"/workspaces/{theirs['id']}/settings",
        f"/workspaces/{theirs['id']}/access",
        f"/workspaces/{theirs['id']}/audit",
        f"/workspaces/{theirs['id']}/invites",
        f"/projects/{project['id']}",
        f"/projects/{private['id']}/members",
    ):
        assert (await operator.client.get(url)).status_code == 404, url
    writes = [
        operator.client.patch(f"/workspaces/{theirs['id']}", json={"name": "Mine now"}),
        operator.client.patch(
            f"/workspaces/{theirs['id']}/members/{world.outsider.id}", json={"role": "viewer"}
        ),
        operator.client.post(
            f"/workspaces/{theirs['id']}/invites",
            json={"email": operator.email, "role": "owner", "clearance_rank": 30},
        ),
        operator.client.post(
            f"/projects/{private['id']}/members", json={"user_id": str(operator.id)}
        ),
    ]
    for write in writes:
        assert (await write).status_code == 404
    listed = (await operator.client.get("/workspaces")).json()
    assert theirs["id"] not in {workspace["id"] for workspace in listed}
    # What happened inside that workspace is not in the instance audit log.
    instance_events = await api.audit(operator)
    assert all(event["workspace_id"] is None for event in instance_events)
    assert "project.create" not in {event["action"] for event in instance_events}
