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
from syna.config import get_settings
from syna.connections import engine
from syna.connections.models import ConnectionState
from syna.favourites import router as favourites_router
from syna.memory.models import MemoryItem
from syna.pages.models import Page, PageRevision
from syna.search.models import MemoryChunk
from syna.storage.models import Attachment
from syna.workspaces import tasks, trash
from syna.workspaces.models import Project, Workspace

from .conftest import Api, World
from .connection_fakes import Scenario, install, load
from .mcp_support import connect as mcp_connect
from .mcp_support import ok
from .messaging import create_channel, join, mention, post
from .search_support import note, run_jobs, search
from .test_connections_engine import connect
from .test_favourites import add, favourites
from .test_notifications import centre
from .test_sharing import allow, page, publish, read, upload


async def test_project_disappears_across_read_paths_and_restores_in_place(
    world: World, api: Api, anonymous: AsyncClient, db: AsyncSession, monkeypatch
) -> None:
    await allow(world)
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
    summary = (await world.admin.client.get(f"{endpoint}/summary")).json()
    assert summary["pages"] == 1
    assert summary["sources"] == 1
    assert summary["conversations"] == 1
    wrong = await world.admin.client.post(endpoint, json={"name": "general"})
    assert wrong.status_code == 409
    moved = await world.admin.client.post(endpoint, json={"name": "General"})
    assert moved.status_code == 200, moved.text
    entry = moved.json()
    assert datetime.fromisoformat(entry["purge_at"]) - datetime.fromisoformat(
        entry["trashed_at"]
    ) == timedelta(days=30)
    assert (await world.viewer.client.get("/trash")).json() == []
    assert (await world.admin.client.get("/trash")).json() == [entry]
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
    assert alternate["id"] != world.general
    monkeypatch.setattr(favourites_router, "FAVOURITES_MAX", 1)
    await add(world.editor, world.acme, "project", alternate["id"])
    async with mcp_connect(mcp_token["token"]) as client:
        result = await ok(client, "list_projects", workspace_id=world.acme)
        assert world.general not in result.dump()

    restored = await world.owner.client.post(f"{endpoint}/restore")
    assert restored.status_code == 204, restored.text
    assert (await api.default_project(world.owner, world.acme))["id"] == world.general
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
