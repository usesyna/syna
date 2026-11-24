"""Tenancy trash keeps access and data reversible until expiry."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import conversations as ask
from syna.audit.models import AuditEvent
from syna.auth.models import User
from syna.automations import engine as automation_engine
from syna.automations import triggers
from syna.automations.models import AutomationRule
from syna.config import get_settings
from syna.connections import engine
from syna.connections.models import ConnectionState
from syna.favourites import router as favourites_router
from syna.imports.models import Import
from syna.imports.service import run_import
from syna.memory.models import MemoryItem
from syna.pages import realtime as page_realtime
from syna.pages.models import Page, PageRevision
from syna.search.models import MemoryChunk
from syna.storage.models import Attachment
from syna.whiteboards import realtime as board_realtime
from syna.whiteboards.models import Whiteboard
from syna.workspaces import tasks, trash
from syna.workspaces.models import Project, Workspace

from .automation_support import create_rule, load_rule, runs_of, waiting_jobs
from .conftest import PASSWORD, Api, World
from .connection_fakes import Scenario, install, load
from .mcp_support import connect as mcp_connect
from .mcp_support import ok
from .messaging import create_channel, join, mention, post
from .search_support import note, run_jobs, search
from .test_connections_engine import connect
from .test_favourites import add, favourites
from .test_imports import analyze, notion_export
from .test_notifications import centre
from .test_pages import create as create_page
from .test_pages_realtime import Collaborator, Server, eventually
from .test_pages_realtime import server as realtime_server  # noqa: F401
from .test_sharing import allow, page, publish, read, upload
from .test_whiteboards import create as create_board
from .test_whiteboards import rectangle
from .test_whiteboards_realtime import draw


async def test_accepting_an_invite_preserves_a_trashed_private_project_grant(
    world: World, api: Api
) -> None:
    project = await api.create_project(world.owner, world.acme, "Private", visibility="private")
    invite = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={
            "email": "new-viewer@example.com",
            "role": "viewer",
            "clearance_rank": 10,
            "projects": [{"project_id": project["id"]}],
        },
    )
    assert invite.status_code == 201, invite.text
    endpoint = f"/trash/project/{project['id']}"
    assert (await world.owner.client.post(endpoint, json={"name": project["name"]})).is_success
    client = api.client()
    accepted = await client.post(
        f"/auth/invites/{invite.json()['token']}/accept",
        json={"name": "New viewer", "password": PASSWORD},
    )
    assert accepted.status_code == 200, accepted.text

    async def visible() -> dict[str, str]:
        response = await client.get(f"/workspaces/{world.acme}/projects")
        assert response.is_success, response.text
        return {entry["id"]: entry["role"] for entry in response.json()}

    assert project["id"] not in await visible()
    assert (await world.owner.client.post(f"{endpoint}/restore")).is_success
    assert (await visible())[project["id"]] == "viewer"


@pytest.mark.parametrize("whiteboard", [False, True], ids=["page", "whiteboard"])
async def test_realtime_edits_wait_for_project_restore(
    world: World,
    db: AsyncSession,
    realtime_server: Server,  # noqa: F811
    monkeypatch,
    whiteboard: bool,
) -> None:
    monkeypatch.setattr(page_realtime, "SAVE_DEBOUNCE_SECONDS", 60)
    monkeypatch.setattr(page_realtime, "SAVE_MAX_WAIT_SECONDS", 60)
    if whiteboard:
        realtime_server.url = realtime_server.url.replace(
            "/realtime/pages", "/realtime/whiteboards"
        )
        entry = await create_board(world.editor, world.general, "Shared")
        manager, model = board_realtime.rooms, Whiteboard
    else:
        entry = await create_page(world.editor, world.general, "Shared")
        manager, model = page_realtime.rooms, Page
    entry_id = uuid.UUID(entry["id"])
    version = select(model.version).where(model.id == entry_id)
    before = await db.scalar(version)
    connection = await Collaborator.join(realtime_server, world.editor, entry)
    await connection.synced.wait()
    if whiteboard:
        await connection.edit(lambda doc: draw(doc, rectangle("pending")))
    else:
        await connection.type("Pending edit")
    room = manager._rooms[entry_id]
    assert room.dirty

    client = world.owner.client
    endpoint = f"/trash/project/{world.general}"
    assert (await client.post(endpoint, json={"name": "General"})).is_success
    assert await connection.closed() == page_realtime.CLOSE_FORBIDDEN
    await eventually(lambda: room.users == 0 and room.deferred and room.dirty)
    assert await db.scalar(version) == before
    assert entry_id in manager.open_pages

    monkeypatch.setattr(page_realtime, "SAVE_DEBOUNCE_SECONDS", 0.01)
    assert (await client.post(f"{endpoint}/restore")).is_success
    await eventually(lambda: entry_id not in manager.open_pages)
    assert await db.scalar(version) == before + 1
    if whiteboard:
        scene = (await client.get(f"/whiteboards/{entry_id}/scene")).json()
        assert [element["id"] for element in scene["elements"]] == ["pending"]
    else:
        content = (await client.get(f"/pages/{entry_id}/content")).json()
        assert "Pending edit" in content["text"]


async def test_project_disappears_across_read_paths_and_restores_in_place(
    world: World, api: Api, anonymous: AsyncClient, db: AsyncSession, monkeypatch
) -> None:
    await allow(world)
    alternate_project = await api.create_project(world.owner, world.acme, "Handbooks")
    document = await page(world.owner, world.general, "Treasury handbook", level_rank=0)
    await page(world.owner, world.general, "Private handbook", level_rank=30)
    link = await publish(world.owner, document["id"])
    token = link["link"]["token"]
    channel = await create_channel(world.editor, world.general, "treasury", level_rank=0)
    await join(world.viewer, channel)
    await post(world.editor, channel, f"{mention(world.viewer)} treasury update")
    before = await centre(world.viewer)
    await add(world.editor, world.acme, "page", document["id"])
    conversation = await ask.start(
        db,
        world.editor.principal,
        "Treasury briefing",
        workspace_id=uuid.UUID(world.acme),
        project_id=uuid.UUID(world.general),
    )
    await db.commit()
    await note(db, world.editor, world.general, "Treasury plans", "Treasure and treasury")
    await run_jobs()
    assert (await search(world.editor.client, "treasury"))["hits"]
    install(monkeypatch, Scenario())
    source = await connect(db, world)
    _, mcp_token = await api.token(world.editor)
    endpoint = f"/trash/project/{world.general}"

    assert (await world.editor.client.get(f"{endpoint}/summary")).status_code == 403
    assert (await world.admin.client.get(f"{endpoint}/summary")).status_code == 403
    summary = (await world.owner.client.get(f"{endpoint}/summary")).json()
    assert summary["pages"] == 2
    assert summary["sources"] == 1
    assert summary["conversations"] == 1
    wrong = await world.owner.client.post(endpoint, json={"name": "general"})
    assert wrong.status_code == 409
    moved = await world.owner.client.post(endpoint, json={"name": "General"})
    assert moved.status_code == 200, moved.text
    entry = moved.json()
    assert datetime.fromisoformat(entry["purge_at"]) - datetime.fromisoformat(
        entry["trashed_at"]
    ) == timedelta(days=30)
    assert (await world.viewer.client.get("/trash")).json() == []
    assert (await world.owner.client.get("/trash")).json() == [entry]
    assert (await world.editor.client.post(f"{endpoint}/restore")).status_code == 404
    assert (await world.editor.client.get(f"/pages/{document['id']}")).status_code == 404
    assert (await read(anonymous, token)).status_code == 404
    assert not (await search(world.editor.client, "treasury"))["hits"]
    assert (
        await world.editor.client.get(f"/ask/conversations/{conversation.id}")
    ).status_code == 404
    assert (await world.editor.client.get("/ask/conversations")).json()["total"] == 0
    assert (await centre(world.viewer))["unread_count"] == 0
    assert await favourites(world.editor, world.acme) == []
    assert (
        document["title"]
        not in (await world.editor.client.get(f"/workspaces/{world.acme}/sidebar")).text
    )
    assert (
        await world.editor.client.get(
            f"/workspaces/{world.acme}/graph", params={"project_id": world.general}
        )
    ).status_code == 404
    assert await engine.run_sync(source, force=True) is None
    alternate = await api.default_project(world.owner, world.acme)
    assert alternate["id"] == alternate_project["id"]
    monkeypatch.setattr(favourites_router, "FAVOURITES_MAX", 1)
    await add(world.editor, world.acme, "project", alternate["id"])
    async with mcp_connect(mcp_token["token"]) as client:
        result = await ok(client, "list_projects", workspace_id=world.acme)
        assert world.general not in result.dump()

    restored = await world.owner.client.post(f"{endpoint}/restore")
    assert restored.status_code == 204, restored.text
    assert (await api.default_project(world.owner, world.acme))["id"] == alternate["id"]
    assert (await world.editor.client.get(f"/pages/{document['id']}")).json()["title"] == document[
        "title"
    ]
    assert (await read(anonymous, token)).status_code == 200
    assert (await search(world.editor.client, "treasury"))["hits"]
    assert (
        await world.editor.client.get(f"/ask/conversations/{conversation.id}")
    ).status_code == 200
    assert (await centre(world.viewer)) == before
    assert ("page", document["title"]) in await favourites(world.editor, world.acme)
    assert (await load(db, source)).state is ConnectionState.ACTIVE
    assert await engine.run_sync(source, force=True) is not None
    assert (await world.owner.client.get(f"/projects/{alternate['id']}")).status_code == 200


async def test_project_trash_requires_workspace_ownership(world: World, db: AsyncSession) -> None:
    await db.execute(
        update(User).where(User.id == world.outsider.id).values(is_instance_admin=True)
    )
    await db.commit()
    promotion = await world.owner.client.post(
        f"/projects/{world.general}/members",
        json={"user_id": str(world.editor.id), "role": "admin"},
    )
    assert promotion.status_code == 201, promotion.text
    endpoint = f"/trash/project/{world.general}"
    for actor in (world.admin, world.editor, world.outsider):
        expected = 404 if actor is world.outsider else 403
        assert (await actor.client.get(endpoint + "/summary")).status_code == expected
        assert (await actor.client.post(endpoint, json={"name": "General"})).status_code == expected
    assert (await world.owner.client.post(endpoint, json={"name": "General"})).status_code == 200
    for actor in (world.admin, world.editor, world.outsider):
        assert (await actor.client.get("/trash")).json() == []
        assert (await actor.client.post(endpoint + "/restore")).status_code == 404
    server = "/instance/workspaces/trash"
    assert (await world.outsider.client.get(server)).json() == []
    assert (
        await world.outsider.client.post(f"{server}/{world.general}/restore")
    ).status_code == 404
    assert (await world.owner.client.post(endpoint + "/restore")).status_code == 204


async def test_trash_default_uses_selected_active_project(world: World, api: Api) -> None:
    projects = f"/workspaces/{world.acme}/projects"
    endpoint = f"/trash/project/{world.general}"
    client = world.owner.client
    recent = await api.create_project(world.owner, world.acme, "Recently updated")
    old = await api.create_project(world.owner, world.acme, "Archived")
    assert (await client.post(f"/trash/project/{old['id']}", json={"name": old["name"]})).is_success

    summary = (await client.get(f"{endpoint}/summary")).json()
    assert summary["default_project_options"] == [
        {"id": recent["id"], "name": recent["name"]},
        {"id": world.secret, "name": "Secret"},
    ]
    for invalid in (world.other_general, world.general, old["id"]):
        response = await client.post(
            endpoint, json={"name": "General", "new_default_project_id": invalid}
        )
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "trash.invalid_default_project"

    moved = await client.post(
        endpoint, json={"name": "General", "new_default_project_id": world.secret}
    )
    assert moved.is_success, moved.text
    assert (await api.default_project(world.owner, world.acme))["id"] == world.secret
    assert {entry["id"] for entry in (await client.get(projects)).json()} == {
        world.secret,
        recent["id"],
    }

    assert (await client.post(f"{endpoint}/restore")).status_code == 204
    entries = {entry["id"]: entry["is_default"] for entry in (await client.get(projects)).json()}
    assert entries == {world.general: False, world.secret: True, recent["id"]: False}


async def test_workspace_owners_and_admins_can_make_a_project_default(
    world: World, api: Api
) -> None:
    endpoint = f"/projects/{world.secret}/make-default"
    promotion = await world.owner.client.post(
        f"/projects/{world.secret}/members",
        json={"user_id": str(world.editor.id), "role": "admin"},
    )
    assert promotion.is_success, promotion.text
    assert (await world.editor.client.post(endpoint)).status_code == 403
    assert (await world.admin.client.post(endpoint)).status_code == 204
    assert (await world.admin.client.post(endpoint)).status_code == 204
    assert (await api.default_project(world.owner, world.acme))["id"] == world.secret
    [event] = await api.audit(world.owner, world.acme, action="project.make_default")
    assert event["target_id"] == world.secret
    assert (await world.owner.client.post(f"/projects/{world.general}/make-default")).is_success
    assert (await api.default_project(world.owner, world.acme))["id"] == world.general


async def test_restore_retires_only_unused_default_replacements(world: World, api: Api) -> None:
    await trash_secret(world)
    projects = f"/workspaces/{world.acme}/projects"
    before = {entry["id"] for entry in (await world.owner.client.get(projects)).json()}
    endpoint = f"/trash/project/{world.general}"
    summary = (await world.owner.client.get(f"{endpoint}/summary")).json()
    assert summary["default_project_options"] == []
    for _ in range(2):
        assert (
            await world.owner.client.post(endpoint, json={"name": "General"})
        ).status_code == 200
        replacement = await api.default_project(world.owner, world.acme)
        assert replacement["id"] not in before
        assert replacement["name"] == "General"
        assert (await world.owner.client.post(endpoint + "/restore")).status_code == 204
        assert {entry["id"] for entry in (await world.owner.client.get(projects)).json()} == before

    assert (await world.owner.client.post(endpoint, json={"name": "General"})).status_code == 200
    replacement = await api.default_project(world.owner, world.acme)
    kept = await page(world.owner, replacement["id"], "New handbook", level_rank=0)
    assert (await world.owner.client.post(endpoint + "/restore")).status_code == 204
    assert (await api.default_project(world.owner, world.acme))["id"] == world.general
    assert (await world.owner.client.get(f"/pages/{kept['id']}")).status_code == 200


async def test_restore_keeps_the_replacement_named_in_a_pending_invite(
    world: World, api: Api
) -> None:
    await trash_secret(world)
    endpoint = f"/trash/project/{world.general}"
    assert (await world.owner.client.post(endpoint, json={"name": "General"})).is_success
    replacement = await api.default_project(world.owner, world.acme)
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={
            "email": "replacement-reader@example.com",
            "role": "viewer",
            "clearance_rank": 0,
            "projects": [{"project_id": replacement["id"]}],
        },
    )
    assert response.is_success, response.text
    assert (await world.owner.client.post(f"{endpoint}/restore")).is_success
    assert (await api.default_project(world.owner, world.acme))["id"] == world.general
    assert (await world.owner.client.get(f"/projects/{replacement['id']}")).is_success


@pytest.mark.parametrize("kind", ["project", "workspace"])
async def test_trash_preview_counts_active_html_pages(world: World, kind: str) -> None:
    owner = world.owner
    target = world.general if kind == "project" else world.acme
    summary = f"/trash/{kind}/{target}/summary"
    initial = await owner.client.get(summary)
    assert initial.is_success, initial.text
    page = await create_page(owner, world.general, "Demo", kind="html")
    with_html = await owner.client.get(summary)
    assert with_html.is_success, with_html.text
    assert with_html.json()["pages"] == initial.json()["pages"] + 1
    assert (await owner.client.delete(f"/pages/{page['id']}")).is_success
    after = await owner.client.get(summary)
    assert after.is_success, after.text
    assert after.json()["pages"] == initial.json()["pages"]


async def test_trash_preview_counts_only_message_attachments_the_owner_can_read(
    world: World, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path)
    channel = await create_channel(world.editor, world.general, "files")
    attachment = f"/conversations/{channel['id']}/attachments"
    summary = f"/trash/project/{world.general}/summary"
    own = await world.owner.client.post(attachment, files={"file": ("own.txt", b"self")})
    other = await world.editor.client.post(attachment, files={"file": ("other.txt", b"draft")})
    assert own.is_success
    assert other.is_success
    assert (await world.owner.client.get(f"{attachment}/{other.json()['id']}")).status_code == 404
    response = await world.owner.client.get(summary)
    assert response.is_success, response.text
    assert (response.json()["files"], response.json()["file_bytes"]) == (1, 4)

    await post(world.editor, channel, "Published", attachment_ids=[other.json()["id"]])
    response = await world.owner.client.get(summary)
    assert (response.json()["files"], response.json()["file_bytes"]) == (2, 9)


async def test_restore_defaults_out_of_order(world: World, api: Api) -> None:
    await trash_secret(world)
    first = f"/trash/project/{world.general}"
    assert (await world.owner.client.post(first, json={"name": "General"})).is_success
    b = await api.default_project(world.owner, world.acme)
    second = f"/trash/project/{b['id']}"
    assert (await world.owner.client.post(second, json={"name": b["name"]})).is_success
    c = await api.default_project(world.owner, world.acme)
    assert (await world.owner.client.post(first + "/restore")).is_success
    assert (await world.owner.client.post(second + "/restore")).is_success
    entries = (await world.owner.client.get(f"/workspaces/{world.acme}/projects")).json()
    assert c["id"] not in {entry["id"] for entry in entries}


async def trash_secret(world: World) -> None:
    moved = await world.owner.client.post(f"/trash/project/{world.secret}", json={"name": "Secret"})
    assert moved.is_success, moved.text


async def test_expired_project_is_purged_under_a_trashed_workspace(
    world: World, db: AsyncSession, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path)
    attachment = uuid.UUID(await upload(world.owner, world.general))
    assert (
        await world.owner.client.post(f"/trash/project/{world.general}", json={"name": "General"})
    ).status_code == 200
    await db.execute(
        update(Project)
        .where(Project.id == uuid.UUID(world.general))
        .values(trashed_at=datetime.now(UTC) - timedelta(days=30, minutes=1))
    )
    await db.commit()
    assert (
        await world.owner.client.post(f"/trash/workspace/{world.acme}", json={"name": "Acme"})
    ).status_code == 200
    assert any(path.is_file() for path in tmp_path.rglob("*"))
    assert await trash.sweep(db) == 1
    await db.commit()

    await tasks.purge_trash.func(kind="project", target_id=world.general)

    assert await db.get(Project, uuid.UUID(world.general)) is None
    assert await db.get(Attachment, attachment) is None
    assert (await db.get_one(Workspace, uuid.UUID(world.acme))).trashed_at is not None
    assert not any(path.is_file() for path in tmp_path.rglob("*"))


@pytest.mark.parametrize("kind", ["project", "workspace"])
async def test_trash_defers_queued_imports_and_due_rules_until_restore(
    world: World, db: AsyncSession, monkeypatch, tmp_path, kind: trash.TrashKind
) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path)
    response = await analyze(world.owner, world.general, notion_export())
    assert response.status_code == 201, response.text
    import_id = uuid.UUID(response.json()["id"])
    queued = await world.owner.client.post(f"/imports/{import_id}/confirm")
    assert queued.status_code == 200, queued.text
    rule = await create_rule(
        world.owner,
        world.acme,
        name="Scheduled digest",
        project_id=world.general,
        trigger={"type": "schedule", "every": "daily", "time": "09:00"},
        action={"type": "digest", "title": "Daily digest"},
    )
    rule_id = uuid.UUID(rule["id"])
    target = world.general if kind == "project" else world.acme
    path = f"/trash/{kind}/{target}"
    moved = await world.owner.client.post(
        path, json={"name": "General" if kind == "project" else "Acme"}
    )
    assert moved.status_code == 200, moved.text
    due = datetime.now(UTC) - timedelta(minutes=5)
    await db.execute(
        update(AutomationRule).where(AutomationRule.id == rule_id).values(next_run_at=due)
    )
    await db.execute(text("DELETE FROM procrastinate_jobs WHERE task_name = 'imports.run'"))
    await db.commit()

    assert await run_import(import_id) is None
    assert await triggers.enqueue_due(db, workspace_id=uuid.UUID(world.acme)) == 0
    await db.commit()
    await automation_engine.run_rule(rule_id=rule_id, trigger="schedule", key=due.isoformat())
    [deferred] = [job for job in await waiting_jobs() if job["args"]["rule_id"] == str(rule_id)]
    assert deferred["scheduled_at"] > datetime.now(UTC)
    [pending] = list(await db.scalars(select(Import).where(Import.id == import_id)))
    assert (pending.state, pending.error, pending.progress) == (
        "queued",
        None,
        queued.json()["progress"],
    )
    preserved = await load_rule(rule_id)
    assert (preserved.next_run_at, preserved.paused_at) == (due, None)
    assert await runs_of(rule_id) == []
    assert (await world.owner.client.post(path + "/restore")).status_code == 204
    assert (await load_rule(rule_id)).next_run_at > due
    [resumed] = [
        job for job in await waiting_jobs() if job["queueing_lock"] == deferred["queueing_lock"]
    ]
    assert resumed["scheduled_at"] <= datetime.now(UTC)
    # The restore queues the import immediately and the pending schedule runs once.
    await run_jobs()
    assert (await world.owner.client.get(f"/imports/{import_id}")).json()["state"] == "done"
    assert len(await runs_of(rule_id)) == 1


async def test_workspace_owner_warning_and_server_restore(
    api: Api, world: World, db: AsyncSession
) -> None:
    personal = next(
        item
        for item in (await world.owner.client.get("/workspaces")).json()
        if item["kind"] == "personal"
    )
    personal_trash = f"/trash/workspace/{personal['id']}"
    assert (
        await world.owner.client.post(personal_trash, json={"name": personal["name"]})
    ).status_code == 409
    acme = f"/trash/workspace/{world.acme}"
    assert (await world.admin.client.post(acme, json={"name": "Acme"})).status_code == 403
    assert (await world.owner.client.post(acme, json={"name": "Acme"})).status_code == 200
    other = f"/trash/workspace/{world.other}"
    assert (await world.owner.client.get(f"{other}/summary")).json()[
        "last_company_workspace"
    ] is True
    assert (await world.owner.client.post(other, json={"name": "Other"})).status_code == 409
    assert (
        await world.owner.client.post(
            other, json={"name": "Other", "confirm_last_company_workspace": True}
        )
    ).status_code == 200
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).status_code == 404
    assert (await world.editor.client.get(f"/workspaces/{world.acme}/sidebar")).status_code == 404
    assert (await world.admin.client.get("/instance/workspaces/trash")).status_code == 403

    await db.execute(
        update(User).where(User.id == world.outsider.id).values(is_instance_admin=True)
    )
    await db.commit()
    # An instance admin who never belonged to Acme can only see its server metadata.
    server = (await world.outsider.client.get("/instance/workspaces/trash")).json()
    entry = next(item for item in server if item["id"] == world.acme)
    assert set(entry) == {
        "id",
        "workspace_id",
        "kind",
        "name",
        "icon",
        "trashed_at",
        "purge_at",
        "owners",
        "size_bytes",
    }
    assert entry["owners"] == ["Olivia Owner"]
    assert (await world.outsider.client.get(f"/projects/{world.general}")).status_code == 404
    assert (await world.outsider.client.post(acme + "/restore")).status_code == 404
    assert (
        await world.outsider.client.post(f"/instance/workspaces/trash/{world.acme}/restore")
    ).status_code == 204
    assert (await world.outsider.client.get(f"/projects/{world.general}")).status_code == 404
    assert (await world.editor.client.get(f"/projects/{world.general}")).status_code == 200
    [event] = await api.audit(world.outsider, action="server_workspace.restore")
    assert event["target_id"] == world.acme
    assert event["metadata"] == {}


@pytest.mark.parametrize("kind", ["project", "workspace"])
async def test_expired_trash_sweeps_and_purges_files_even_after_a_lost_job(
    world: World, db: AsyncSession, monkeypatch, tmp_path, kind: trash.TrashKind
) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path)
    page_out = await page(world.owner, world.general, "Purge me", level_rank=0)
    revision = await world.owner.client.post(f"/pages/{page_out['id']}/revisions", json={})
    assert revision.status_code == 201
    attachment = uuid.UUID(await upload(world.owner, world.general))
    memory = await note(db, world.owner, world.general, "Purge note", "and its chunks")
    await run_jobs()
    assert await db.scalar(select(MemoryChunk.id).where(MemoryChunk.item_id == memory.id))
    target = world.general if kind == "project" else world.acme
    path = f"/trash/{kind}/{target}"
    name = "General" if kind == "project" else "Acme"
    moved = await world.owner.client.post(path, json={"name": name})
    assert moved.status_code == 200, moved.text
    model = Project if kind == "project" else Workspace
    await db.execute(
        update(model)
        .where(model.id == uuid.UUID(target))
        .values(trashed_at=datetime.now(UTC) - timedelta(days=30, minutes=1))
    )
    await db.execute(
        text("DELETE FROM procrastinate_jobs WHERE task_name = 'workspaces.purge_trash'")
    )
    await db.commit()

    assert (await world.owner.client.post(f"{path}/restore")).json()["code"] == "trash.expired"
    assert (await world.owner.client.get("/trash")).json() == []
    assert await trash.sweep(db) == 1
    await db.commit()
    assert (
        await db.execute(
            text("SELECT args FROM procrastinate_jobs WHERE task_name = 'workspaces.purge_trash'")
        )
    ).scalar_one() == {"kind": kind, "target_id": target}
    assert any(path.is_file() for path in tmp_path.rglob("*"))

    class UnavailableStorage:
        async def delete(self, key: str) -> None:
            raise OSError("Storage is temporarily unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(trash, "get_storage", UnavailableStorage)
        with pytest.raises(OSError, match="temporarily unavailable"):
            await tasks.purge_trash.func(kind=kind, target_id=target)
        assert await db.scalar(select(model.id).where(model.id == uuid.UUID(target)))
        assert await db.scalar(select(Attachment.id).where(Attachment.id == attachment))

    await tasks.purge_trash.func(kind=kind, target_id=target)
    await tasks.purge_trash.func(kind=kind, target_id=target)

    assert await db.scalar(select(model.id).where(model.id == uuid.UUID(target))) is None
    assert await db.scalar(select(Page.id).where(Page.id == uuid.UUID(page_out["id"]))) is None
    assert (
        await db.scalar(
            select(PageRevision.id).where(PageRevision.page_id == uuid.UUID(page_out["id"]))
        )
        is None
    )
    assert await db.scalar(select(MemoryItem.id).where(MemoryItem.id == memory.id)) is None
    assert await db.scalar(select(MemoryChunk.id).where(MemoryChunk.item_id == memory.id)) is None
    assert await db.scalar(select(Attachment.id).where(Attachment.id == attachment)) is None
    assert not any(path.is_file() for path in tmp_path.rglob("*"))
    [event] = (
        await db.scalars(select(AuditEvent).where(AuditEvent.action == f"{kind}.purge"))
    ).all()
    assert event.details == {}


@pytest.mark.parametrize("kind", ["project", "workspace"])
async def test_pending_page_board_and_preview_resume_after_restore(
    world: World, db: AsyncSession, kind: str
) -> None:
    from syna.pages import mirror
    from syna.whiteboards import service as boards
    from syna.whiteboards.models import MirrorState, Whiteboard

    from .test_pages import create, write
    from .test_whiteboards import create as create_board
    from .test_whiteboards import label, put_scene

    document = await create(world.owner, world.general, "Guide")
    await write(world.owner, document, "Pending text")
    board = await create_board(world.owner, world.general)
    await put_scene(world.owner, board, [label("text", "Pending drawing")])
    page_id, board_id = uuid.UUID(document["id"]), uuid.UUID(board["id"])
    name, target = ("General", world.general) if kind == "project" else ("Acme", world.acme)
    path = f"/trash/{kind}/{target}"
    assert (await world.owner.client.post(path, json={"name": name})).is_success
    await db.execute(
        text(
            "DELETE FROM procrastinate_jobs WHERE task_name IN "
            "('pages.sync_memory','whiteboards.mirror','whiteboards.render_preview')"
        )
    )
    assert not await mirror.sync_page(db, page_id)
    assert not await boards.refresh_mirror(db, board_id)
    await boards.refresh_preview(db, board_id)
    assert await db.scalar(select(Page.memory_sync_requested_at).where(Page.id == page_id))
    assert (
        await db.execute(
            select(Whiteboard.mirror_state, Whiteboard.preview_type).where(
                Whiteboard.id == board_id
            )
        )
    ).one() == (MirrorState.PENDING, None)
    assert not any(
        await db.scalars(
            select(MemoryItem.body).where(MemoryItem.external_id.in_([str(page_id), str(board_id)]))
        )
    )
    await db.commit()
    assert (await world.owner.client.post(path + "/restore")).is_success
    for task, args in (
        ("pages.sync_memory", {"page_id": str(page_id)}),
        ("whiteboards.mirror", {"whiteboard_id": str(board_id)}),
        ("whiteboards.render_preview", {"whiteboard_id": str(board_id)}),
    ):
        assert any(job["args"] == args for job in await waiting_jobs(task))
    await run_jobs()
    assert set(
        await db.scalars(
            select(MemoryItem.body).where(MemoryItem.external_id.in_([str(page_id), str(board_id)]))
        )
    ) == {"Pending drawing", "Pending text"}
    assert await db.scalar(select(Whiteboard.preview_type).where(Whiteboard.id == board_id))
    assert await db.scalar(select(Page.memory_sync_requested_at).where(Page.id == page_id)) is None
