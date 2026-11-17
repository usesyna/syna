"""Offering, creating and removing the sample workspace; the demo command around it."""

import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import cli
from syna.auth.models import User
from syna.config import Settings
from syna.connections.models import Connection
from syna.mcp.server import rate_limit
from syna.memory.models import MemoryItem
from syna.pages.models import Page
from syna.permissions import UNLIMITED_CLEARANCE
from syna.sample import demo, service
from syna.sample.models import SampleWorkspace
from syna.storage.models import Attachment
from syna.workspaces import service as workspaces
from syna.workspaces.models import Workspace, WorkspaceKind
from syna.workspaces.settings import get_settings

from .conftest import PASSWORD, Api
from .mcp_support import connect, ok
from .search_support import install_embeddings, run_jobs


async def _rows(db: AsyncSession, model: type, workspace_id: uuid.UUID) -> int:
    return await db.scalar(
        select(func.count()).select_from(model).where(model.workspace_id == workspace_id)
    )


async def test_a_person_creates_explores_and_removes_their_sample(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_embeddings(monkeypatch)
    owner = await api.setup()
    client = owner.client

    instance = (await client.get("/instance")).json()
    assert "sample_workspace" in instance["capabilities"]
    assert (await client.get("/sample-workspace")).json() == {"sample": None, "offered": True}

    created = await client.post("/sample-workspace", json={"language": "it"})
    assert created.status_code == 202, created.text
    sample = created.json()["sample"]
    assert sample["state"] == "creating"
    workspace_id = sample["workspace_id"]
    again = await client.post("/sample-workspace", json={})
    assert again.status_code == 409
    assert again.json()["code"] == "sample.already_exists"
    listed = {w["id"]: w for w in (await client.get("/workspaces")).json()}
    assert listed[workspace_id]["is_sample"] is True
    assert listed[workspace_id]["name"] == "Larice Software"

    # The worker adds the content, then embeds it.
    await run_jobs()
    status = (await client.get("/sample-workspace")).json()
    assert status["sample"]["state"] == "ready"
    assert status["sample"]["steps_done"] == status["sample"]["steps_total"]
    assert status["offered"] is False

    levels = (await client.get(f"/workspaces/{workspace_id}/levels")).json()
    assert [level["name"] for level in levels] == [
        "Pubblico",
        "Interno",
        "Riservato",
        "Confidenziale",
    ]
    found = await client.get("/search", params={"q": "interventi doppi riconnessione"})
    assert found.json()["mode"] == "hybrid"
    assert len(found.json()["hits"]) >= 5

    removed = await client.delete(f"/workspaces/{workspace_id}/sample")
    assert removed.status_code == 204
    assert (await client.get(f"/workspaces/{workspace_id}")).status_code == 404
    gone = uuid.UUID(workspace_id)
    for model in (Page, MemoryItem, Connection, Attachment):
        assert await _rows(db, model, gone) == 0, model
    assert (await client.get("/sample-workspace")).json() == {"sample": None, "offered": True}


async def test_a_sample_from_the_web_has_its_people_but_nobody_can_sign_in_as_them(
    api: Api, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_embeddings(monkeypatch)
    owner = await api.setup()
    created = await owner.client.post("/sample-workspace", json={"language": "it"})
    assert created.status_code == 202, created.text
    workspace_id = created.json()["sample"]["workspace_id"]
    await run_jobs()

    owner_name = (await db.get_one(User, owner.id)).name
    members = (await owner.client.get(f"/workspaces/{workspace_id}/members")).json()
    by_name = {member["name"]: member for member in members}
    assert {name: (m["role"], m["clearance_rank"]) for name, m in by_name.items()} == {
        owner_name: ("owner", UNLIMITED_CLEARANCE),
        "Marco Bellotti": ("editor", 20),
        "Chiara Russo": ("viewer", 10),
        "Luca Moretti": ("viewer", 10),
    }
    # They author the content, so that people pickers, mentions and conversations look real.
    authors = set(
        await db.scalars(
            select(User.name)
            .join(Page, Page.created_by_id == User.id)
            .where(Page.workspace_id == uuid.UUID(workspace_id))
        )
    )
    assert {"Marco Bellotti", "Luca Moretti"} <= authors

    # Nobody signs in as them: no password, no session, a reserved address that gets no mail.
    people = list(await db.scalars(select(User).where(User.email.like("%@sample.example"))))
    assert {user.name for user in people} == {"Marco Bellotti", "Chiara Russo", "Luca Moretti"}
    for user in people:
        assert user.password_hash is None
        assert user.is_active
        login = await api.client().post(
            "/auth/login", json={"email": user.email, "password": PASSWORD}
        )
        assert login.status_code == 401, user.email

    removed = await owner.client.delete(f"/workspaces/{workspace_id}/sample")
    assert removed.status_code == 204
    assert not list(await db.scalars(select(User).where(User.email.like("%@sample.example"))))
    assert (await db.get(User, owner.id)) is not None


async def test_only_owners_remove_and_only_sample_workspaces(api: Api, db: AsyncSession) -> None:
    owner = await api.setup()
    sample = await service.start_sample_workspace(
        db, await db.get_one(User, owner.id), language="en"
    )
    await db.commit()
    workspace_id = str(sample.workspace_id)
    admin = await api.join(
        owner, workspace_id, "admin@example.com", role="admin", clearance_rank=30
    )

    refused = await admin.client.delete(f"/workspaces/{workspace_id}/sample")
    assert refused.status_code == 403
    real = await api.create_workspace(owner, "Real company")
    not_sample = await owner.client.delete(f"/workspaces/{real['id']}/sample")
    assert not_sample.status_code == 409
    assert not_sample.json()["code"] == "sample.not_sample"
    assert (await owner.client.delete(f"/workspaces/{workspace_id}/sample")).status_code == 204
    assert await db.get(Workspace, uuid.UUID(real["id"])) is not None


async def test_creation_follows_who_may_create_workspaces(api: Api) -> None:
    owner = await api.setup()
    personal = (await owner.client.get("/workspaces")).json()[0]["id"]
    token_client, _ = await api.token(owner, workspace_id=personal)
    limited = await token_client.post("/sample-workspace", json={})
    assert limited.status_code == 403
    assert limited.json()["code"] == "permission.token_limited"

    workspace = await api.create_workspace(owner, "Acme")
    member = await api.join(owner, workspace["id"], "member@example.com")
    settings = await owner.client.patch(
        "/instance/settings", json={"workspace_creation": "instance_admins"}
    )
    assert settings.status_code == 200
    assert (await member.client.get("/sample-workspace")).json()["offered"] is False
    refused = await member.client.post("/sample-workspace", json={})
    assert refused.status_code == 403
    assert refused.json()["code"] == "workspace.creation_restricted"


def test_the_demo_refuses_an_instance_configured_for_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert demo.is_production() is False
    production = Settings(secret_key=SecretStr("a" * 64))
    monkeypatch.setattr(demo, "get_settings", lambda: production)
    assert demo.is_production() is True


async def test_demo_commands_refuse_production_without_force(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(demo, "is_production", lambda: True)
    with pytest.raises(cli.CommandError, match="production"):
        await cli.demo_seed(db)
    with pytest.raises(cli.CommandError, match="production"):
        await cli.demo_remove(db)
    assert await db.scalar(select(func.count()).select_from(User)) == 0


async def test_demo_remove_takes_away_only_what_the_demo_created(
    api: Api, db: AsyncSession, tmp_path: Path
) -> None:
    owner = await api.setup()
    company = await api.create_workspace(owner, "Real company")
    general = await api.default_project(owner, company["id"])
    note = await owner.client.post(
        "/memory/items",
        json={"project_id": general["id"], "title": "Real note", "body": "Keep me"},
    )
    assert note.status_code == 201, note.text
    path = tmp_path / "demo.json"

    output = await cli.demo_seed(db, password=PASSWORD, json_path=str(path))

    assert "DEMO accounts" in output
    assert PASSWORD in output
    assert os.stat(path).st_mode & 0o777 == 0o600
    written = json.loads(path.read_text())
    assert {account["email"] for account in written["accounts"]} == {
        f"{persona}@demo.example" for persona in ("admin", "writer", "reader", "support", "solo")
    }
    assert written["agent_token"]["token"].startswith("syna_pat_")
    # The instance had an admin already: the demo does not add one.
    assert await db.scalar(select(User).where(User.email == "operator@demo.example")) is None
    demo_workspace = uuid.UUID(written["workspace_id"])

    message = await cli.demo_remove(db)
    await db.commit()

    assert "Removed the sample workspace" in message
    assert await db.get(Workspace, demo_workspace) is None
    accounts = await db.scalars(select(User).where(User.email.like("%@demo.example")))
    assert {user.is_active for user in accounts} == {False}
    assert (await db.get_one(User, owner.id, populate_existing=True)).is_active
    assert await db.get(Workspace, uuid.UUID(company["id"])) is not None
    kept = await owner.client.get(f"/memory/items/{note.json()['id']}")
    assert kept.status_code == 200
    assert await db.scalar(select(func.count()).select_from(SampleWorkspace)) == 0
    login = await api.client().post(
        "/auth/login", json={"email": "writer@demo.example", "password": PASSWORD}
    )
    assert login.status_code == 403


async def test_the_demo_seeds_beside_a_workspace_that_requires_two_step(db: AsyncSession) -> None:
    first = await demo.seed(db, password=PASSWORD)
    admin = await db.scalar(select(User).where(User.email == demo.email_of("admin")))
    # The demo owner turns two-step on and runs a board workspace that requires it.
    admin.two_step_enabled_at = datetime.now(UTC)
    board = await workspaces.create_workspace(
        db, name="Board", kind=WorkspaceKind.COMPANY, owner_id=admin.id
    )
    board.settings = {**board.settings, "require_two_step": True}
    await db.commit()

    again = await demo.seed(db)

    assert again.workspace_id == first.workspace_id
    sample = await db.get_one(Workspace, first.workspace_id, populate_existing=True)
    assert get_settings(sample).require_two_step is False
    # The agent token reaches the agent server: read-only, its workspace, up to Internal.
    rate_limit.clear()
    async with connect(first.token) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert "search" in names
        assert "create_note" not in names
        listed = await ok(client, "list_workspaces")
        [workspace] = listed.data["workspaces"]
        assert (workspace["id"], workspace["clearance_rank"]) == (str(sample.id), 10)
        hits = (await ok(client, "search", query="Harbourline")).data["hits"]
        assert hits
        assert all(hit["level"]["rank"] <= 10 for hit in hits)
