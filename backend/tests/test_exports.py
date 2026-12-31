"""Workspace exports: content as the requester may read it, download rules, expiry, audit.

Acme's General project has the default level 10: owner (everything), admin
(20), editor (10), viewer (0). Secret is private to the owner and the admin.
"""

import asyncio
import io
import json
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences import service as audiences
from syna.auth.models import SessionMethod, UserSession
from syna.config import get_settings
from syna.exports import service, tasks
from syna.exports.models import Export
from syna.memory import service as memory
from syna.memory.models import MemoryItem
from syna.messaging import tasks as messaging_tasks
from syna.pages import mirror as page_mirror
from syna.pages import tasks as page_tasks
from syna.storage.models import Attachment

from .conftest import Actor, Api, World, wait_until_blocked
from .database_support import add_property, create_database, create_row
from .messaging import add_member, create_channel, post
from .test_database_view_block import view_block
from .test_page_memory import create, mirror_of, note, settle
from .test_two_step_domains import require_two_step
from .test_whiteboards import create as create_board
from .test_whiteboards import label, put_scene
from .test_whiteboards_embedding import embed, store


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


async def request(actor: Actor, workspace: str, expect: int = 201, **body) -> dict:
    response = await actor.client.post(f"/workspaces/{workspace}/exports", json=body)
    assert response.status_code == expect, response.text
    return response.json()


async def build(export: dict) -> dict:
    await tasks.build_export.func(export_id=export["id"])
    return export


async def status_of(actor: Actor, export: dict) -> dict:
    response = await actor.client.get(f"/exports/{export['id']}")
    assert response.status_code == 200, response.text
    return response.json()


async def download(actor: Actor, export: dict, expect: int = 200) -> zipfile.ZipFile | dict:
    response = await actor.client.get(f"/exports/{export['id']}/download")
    assert response.status_code == expect, response.text
    if expect != 200:
        return response.json()
    assert response.headers["content-type"] == "application/zip"
    assert 'attachment; filename="syna-export-acme' in response.headers["content-disposition"]
    return zipfile.ZipFile(io.BytesIO(response.content))


def items_of(archive: zipfile.ZipFile) -> dict[str, dict]:
    lines = archive.read("memory/items.jsonl").decode().splitlines()
    return {record["title"]: record for record in map(json.loads, lines)}


def page_file(archive: zipfile.ZipFile, suffix: str) -> str:
    [name] = [name for name in archive.namelist() if name.endswith(suffix)]
    return archive.read(name).decode()


async def content(db: AsyncSession, world: World) -> dict:
    owner = world.owner
    cited = await note(owner, world.general, "Cited decision", level_rank=0)
    above = await note(owner, world.general, "Board minutes", level_rank=30)
    private = await note(owner, world.general, "Direct conversation", level_rank=0)
    audience = await audiences.create_audience(db, uuid.UUID(world.acme), [owner.id])
    await memory.set_audience(db, [uuid.UUID(private["id"])], audience.id)
    await db.commit()
    parent = await create(owner, world.general, "Handbook", level_rank=0)
    child = await create(owner, world.general, "Onboarding", level_rank=0, parent_id=parent["id"])
    linked = await create(owner, world.general, "Linked page", level_rank=0)
    restricted = await create(owner, world.general, "Restricted page", level_rank=30)
    secret = await create(owner, world.secret, "Secret plan", level_rank=0)
    mirror = await mirror_of(db, linked["id"])
    await settle(
        child["id"],
        [
            "See ",
            ("cite", cited["id"]),
            " and ",
            ("mention", linked["id"]),
            " and ",
            ("cite", mirror.id),
            " and ",
            ("cite", above["id"]),
            " and ",
            ("mention", restricted["id"]),
        ],
    )
    fact = await memory.create_fact(
        db,
        world.owner.principal,
        body="We decided it",
        title="Derived fact",
        evidence_ids=[uuid.UUID(cited["id"]), mirror.id],
    )
    await db.commit()
    uploaded = await owner.client.post(
        f"/projects/{world.general}/attachments",
        files={"file": ("diagram.txt", b"boxes and arrows", "text/plain")},
        data={"level_rank": "0"},
    )
    assert uploaded.status_code == 201, uploaded.text
    hidden_file = await owner.client.post(
        f"/projects/{world.general}/attachments",
        files={"file": ("salaries.txt", b"numbers", "text/plain")},
        data={"level_rank": "30"},
    )
    assert hidden_file.status_code == 201
    other = await create(owner, world.other_general, "Other workspace page", level_rank=0)
    return {
        "cited": cited,
        "fact": fact,
        "linked": linked,
        "secret": secret,
        "other": other,
        "attachment": uploaded.json(),
    }


async def test_an_export_holds_what_the_requester_can_read(
    api: Api, db: AsyncSession, world: World
) -> None:
    made = await content(db, world)
    export = await build(await request(world.admin, world.acme))

    state = await status_of(world.admin, export)
    assert (state["status"], state["progress"]) == ("ready", 100)
    assert "partial" not in state
    assert state["counts"] == {
        "pages": 4,
        "databases": 0,
        "memory_items": 2,
        "facts": 1,
        "whiteboards": 0,
        "attachments": 1,
    }
    archive = await download(world.admin, export)
    names = archive.namelist()

    assert "pages/general/Handbook.md" in names
    assert "pages/general/Handbook/Onboarding.md" in names
    assert "pages/secret/Secret plan.md" in names
    assert not any("Restricted" in name or "Other" in name for name in names)
    onboarding = archive.read("pages/general/Handbook/Onboarding.md").decode()
    assert '\ntitle: "Onboarding"\n' in onboarding
    assert '\nlevel: "Public"\n' in onboarding
    assert '\nauthor: "Olivia Owner"\n' in onboarding
    assert f'citations: ["{made["cited"]["id"]}"]' in onboarding
    assert f'mentions: ["{made["linked"]["id"]}"]' in onboarding
    assert f"[Cited decision](memory:{made['cited']['id']})" in onboarding
    # The mention and the citation of the page's mirror both link to its file.
    assert onboarding.count("[Linked page](<../Linked page.md>)") == 2
    assert "(not included in this export)" not in onboarding
    assert "Board minutes" not in onboarding

    records = items_of(archive)
    assert set(records) == {"Cited decision", "Derived fact"}
    evidence = records["Derived fact"]["evidence"]
    assert sorted(evidence, key=json.dumps) == sorted(
        [{"item_id": made["cited"]["id"]}, {"page_id": made["linked"]["id"]}], key=json.dumps
    )
    assert records["Cited decision"]["level"] == "Public"
    assert records["Cited decision"]["provenance"]["source_type"] == "manual"
    attachment = made["attachment"]
    assert archive.read(f"attachments/{attachment['id']}/diagram.txt") == b"boxes and arrows"
    assert not any("salaries" in name for name in names)

    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["format_version"] == 1
    # Whether anything was left out is not said: it would reveal that it exists.
    assert manifest["access_note"] == service.ACCESS_NOTE
    assert "partial" not in manifest
    assert {project["name"] for project in manifest["projects"]} == {"General", "Secret"}
    assert [level["name"] for level in manifest["levels"]] == [
        "Public",
        "Internal",
        "Restricted",
        "Confidential",
    ]
    member = next(m for m in manifest["members"] if m["email"] == "viewer@example.com")
    assert set(member) == {"name", "email", "role", "clearance_rank", "status"}
    assert "Board minutes" not in json.dumps(manifest)

    events = await api.audit(world.owner, world.acme, action="export.request")
    assert [event["target_id"] for event in events] == [export["id"]]
    [downloaded] = await api.audit(world.owner, world.acme, action="export.download")
    assert downloaded["actor"]["user_id"] == str(world.admin.id)


async def test_a_name_some_disks_refuse_is_no_path_in_an_export(db: AsyncSession, world: World):
    made = await content(db, world)
    id, name = made["attachment"]["id"], 'What "now"?.txt'
    await db.execute(
        update(Attachment).where(Attachment.id == uuid.UUID(id)).values(file_name=name)
    )
    await db.commit()
    archive = await download(world.admin, await build(await request(world.admin, world.acme)))
    path = f"attachments/{id}/What _now__.txt"
    assert archive.read(path) == b"boxes and arrows"
    [line] = archive.read("attachments/index.jsonl").decode().splitlines()
    assert (json.loads(line)["path"], json.loads(line)["file_name"]) == (path, name)


async def test_conversations_are_exported_only_as_what_they_add_to_the_memory_of_the_requester(
    world: World,
) -> None:
    public = await create_channel(world.editor, world.general, "Launch", level_rank=0)
    theirs = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    mine = await create_channel(world.admin, world.general, "Board", is_private=True)
    for conversation, word in ((public, "kestrel"), (theirs, "heron"), (mine, "osprey")):
        author = world.admin if conversation is mine else world.editor
        await post(author, conversation, f"the {word} supplier is late")
        await messaging_tasks.sync_memory.func(conversation_id=conversation["id"])

    archive = await download(world.admin, await build(await request(world.admin, world.acme)))

    everything = b"".join(archive.read(name) for name in archive.namelist()).decode(
        errors="replace"
    )
    assert "kestrel" in everything
    assert "osprey" in everything
    # A private channel the requester is not in: neither its text nor its name or id.
    assert "heron" not in everything
    assert "Reorg" not in everything
    assert theirs["id"] not in everything
    # Only the memory holds conversation text: the conversations are not exported.
    holding = {name for name in archive.namelist() if b"kestrel" in archive.read(name)}
    assert holding == {"memory/items.jsonl"}


async def test_the_owner_in_the_audience_gets_everything(db: AsyncSession, world: World) -> None:
    await content(db, world)
    export = await build(await request(world.owner, world.acme))

    archive = await download(world.owner, export)

    records = items_of(archive)
    assert set(records) == {
        "Cited decision",
        "Board minutes",
        "Direct conversation",
        "Derived fact",
    }
    assert records["Direct conversation"]["restricted_to_audience"] is True
    assert json.loads(archive.read("manifest.json"))["access_note"] == service.ACCESS_NOTE
    assert "pages/general/Restricted page.md" in archive.namelist()


async def test_only_the_requester_downloads_with_a_session(
    api: Api, db: AsyncSession, world: World
) -> None:
    export = await build(await request(world.admin, world.acme))

    assert (await world.owner.client.get(f"/exports/{export['id']}")).status_code == 404
    await download(world.owner, export, 404)
    token_client, _ = await api.token(world.admin)
    response = await token_client.get(f"/exports/{export['id']}/download")
    assert response.status_code == 403
    assert (
        await token_client.post(f"/workspaces/{world.acme}/exports", json={})
    ).status_code == 403
    await request(world.editor, world.acme, 403)
    await request(world.outsider, world.acme, 404)
    listed = await world.admin.client.get(f"/workspaces/{world.acme}/exports")
    assert [item["id"] for item in listed.json()] == [export["id"]]
    assert (await world.owner.client.get(f"/workspaces/{world.acme}/exports")).json() == []

    # Losing the admin role stops the download, as if the export did not exist.
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"role": "editor"}
    )
    assert response.status_code == 200, response.text
    assert (await download(world.admin, export, 404))["code"] == "export.not_found"
    assert (await world.admin.client.get(f"/exports/{export['id']}")).status_code == 404


async def test_an_export_is_gone_once_the_requester_no_longer_reads_all_of_it(
    db: AsyncSession, world: World
) -> None:
    await create(world.owner, world.general, "Restricted plan", level_rank=20)
    export = await build(await request(world.admin, world.acme))
    member = f"/workspaces/{world.acme}/members/{world.admin.id}"

    # The admin's clearance (Restricted, 20) is lowered below a page in the export.
    lowered = await world.owner.client.patch(member, json={"clearance_rank": 10})
    assert lowered.status_code == 200, lowered.text

    assert (await world.admin.client.get(f"/exports/{export['id']}")).status_code == 404
    assert (await download(world.admin, export, 404))["code"] == "export.not_found"
    listed = (await world.admin.client.get(f"/workspaces/{world.acme}/exports")).json()
    assert [item["download_path"] for item in listed] == [None]

    restored = await world.owner.client.patch(member, json={"clearance_rank": 20})
    assert restored.status_code == 200
    await download(world.admin, export)

    # Removed from the workspace: nothing about the export answers any more.
    removed = await world.owner.client.delete(member)
    assert removed.status_code == 204, removed.text
    assert (await world.admin.client.get(f"/exports/{export['id']}")).status_code == 404


async def test_an_export_is_gone_once_the_requester_leaves_a_private_channel_in_it(
    world: World,
) -> None:
    board = await create_channel(world.editor, world.general, "Board", is_private=True)
    assert (await add_member(world.editor, board, world.admin)).status_code == 200
    await post(world.editor, board, "the osprey supplier is late")
    await messaging_tasks.sync_memory.func(conversation_id=board["id"])
    export = await build(await request(world.admin, world.acme))
    assert "osprey" in (await download(world.admin, export)).read("memory/items.jsonl").decode()

    removed = await world.editor.client.delete(
        f"/conversations/{board['id']}/members/{world.admin.id}"
    )
    assert removed.status_code == 204, removed.text

    assert (await download(world.admin, export, 404))["code"] == "export.not_found"
    assert (await world.admin.client.get(f"/exports/{export['id']}")).status_code == 404


async def test_an_export_ready_before_its_contents_were_recorded_is_not_downloadable(
    db: AsyncSession, world: World
) -> None:
    export = await build(await request(world.admin, world.acme))
    await db.execute(
        update(Export).where(Export.id == uuid.UUID(export["id"])).values(contents=None)
    )
    await db.commit()

    assert (await download(world.admin, export, 404))["code"] == "export.not_found"


async def test_one_export_at_a_time_and_progress(db: AsyncSession, world: World) -> None:
    export = await request(world.admin, world.acme)
    assert (export["status"], export["download_path"]) == ("queued", None)
    again = await request(world.admin, world.acme, 409)
    assert again["code"] == "export.in_progress"
    assert (await download(world.admin, export, 409))["code"] == "export.not_ready"

    await build(export)
    ready = await status_of(world.admin, export)
    assert ready["download_path"] == f"/exports/{export['id']}/download"
    assert ready["expires_at"] is not None
    await request(world.admin, world.acme)


async def test_a_person_prepares_two_exports_at_a_time(db: AsyncSession, world: World) -> None:
    await request(world.owner, world.acme)
    second = await request(world.owner, world.acme, project_id=world.general)

    third = await request(world.owner, world.acme, 409, project_id=world.secret)

    assert (third["code"], third["params"]) == ("export.too_many", {"limit": 2})
    # Other people are not held back.
    await request(world.admin, world.acme)
    await build(second)
    await request(world.owner, world.acme, project_id=world.secret)


async def test_exports_kept_for_download_are_limited(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "export_max_ready_per_person", 2)
    monkeypatch.setattr(get_settings(), "export_max_ready_per_workspace", 3)
    first = await build(await request(world.owner, world.acme))
    await build(await request(world.owner, world.acme, project_id=world.general))

    held = await request(world.owner, world.acme, 409, project_id=world.secret)

    assert (held["code"], held["params"]) == ("export.too_many_ready", {"limit": 2})
    assert "2 exports" in held["detail"]
    # Another workspace counts too: the limit is per person.
    other = await request(world.owner, world.other, 409)
    assert other["code"] == "export.too_many_ready"
    # Once one has expired, there is room again.
    await db.execute(
        update(Export)
        .where(Export.id == uuid.UUID(first["id"]))
        .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db.commit()
    await request(world.owner, world.acme, project_id=world.secret)

    # Three exports of the workspace kept or being prepared: nobody adds a fourth.
    await request(world.admin, world.acme)
    full = await request(world.admin, world.acme, 409, project_id=world.general)
    assert (full["code"], full["params"]) == ("export.workspace_too_many_ready", {"limit": 3})


async def test_an_export_requested_while_a_page_of_the_requester_is_mirrored(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job holds the workspace and the page and is about to create the missing mirror,
    whose author is the requester: the request does not wait for the job while it holds
    the requester, so neither waits for the other."""
    page = await create(world.owner, world.general, "Plan")
    await db.execute(
        delete(MemoryItem).where(MemoryItem.id == (await mirror_of(db, page["id"])).id)
    )
    await db.commit()
    holding, go_on = asyncio.Event(), asyncio.Event()
    mirror_now = page_mirror._mirror

    async def held(session: AsyncSession, row, writer) -> None:
        holding.set()
        await go_on.wait()
        await mirror_now(session, row, writer)

    monkeypatch.setattr(page_mirror, "_mirror", held)
    job = asyncio.create_task(page_tasks.sync_memory.func(page_id=page["id"]))
    await asyncio.wait_for(holding.wait(), 5)

    requested = asyncio.create_task(request(world.owner, world.acme))
    await wait_until_blocked(requested)
    go_on.set()
    await job
    await requested
    assert await mirror_of(db, page["id"]) is not None


async def test_files_in_the_exports_folder_without_an_export_are_removed(
    db: AsyncSession, world: World, storage_dir: Path, tmp_path: Path
) -> None:
    ready = await build(await request(world.admin, world.acme))
    preparing = await request(world.owner, world.acme)
    folder = storage_dir / "exports"
    kept = folder / uuid.UUID(ready["id"]).hex
    being_written = folder / uuid.UUID(preparing["id"]).hex
    being_written.write_bytes(b"zip")
    orphan = folder / uuid.uuid4().hex
    orphan.write_bytes(b"left behind")
    attachment = storage_dir / "attachments" / "a1"
    attachment.parent.mkdir(parents=True)
    attachment.write_bytes(b"not an export")
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"keep me")
    linked = folder / uuid.uuid4().hex
    linked.symlink_to(outside)
    outside_folder = tmp_path / "elsewhere"
    outside_folder.mkdir()
    (outside_folder / uuid.uuid4().hex).write_bytes(b"keep me too")
    (folder / "linked-folder").symlink_to(outside_folder, target_is_directory=True)

    await tasks.expire_exports.func()

    assert kept.exists()
    assert being_written.exists()
    assert attachment.exists()
    assert not orphan.exists()
    # A link is removed, never what it points to.
    assert not linked.is_symlink()
    assert outside.read_bytes() == b"keep me"
    assert [path.read_bytes() for path in outside_folder.iterdir()] == [b"keep me too"]
    await download(world.admin, ready)


async def test_exports_expire_and_their_file_is_removed(
    db: AsyncSession, world: World, storage_dir: Path
) -> None:
    page = await create(world.owner, world.general, "Exported", level_rank=0)
    export = await build(await request(world.admin, world.acme))
    blob = storage_dir / "exports" / uuid.UUID(export["id"]).hex
    assert blob.exists()

    await db.execute(
        update(Export)
        .where(Export.id == uuid.UUID(export["id"]))
        .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db.commit()
    assert (await download(world.admin, export, 409))["code"] == "export.expired"

    await tasks.expire_exports.func()

    assert not blob.exists()
    archived = await db.get_one(Export, uuid.UUID(export["id"]), populate_existing=True)
    assert (archived.counts, archived.size_bytes) == ({}, None)
    # Previously expired exports still have metadata on disk.
    archived.counts, archived.size_bytes = {"pages": 1}, 100
    await db.commit()
    private = await world.owner.client.put(
        f"/pages/{page['id']}/privacy", json={"mode": "author", "confirm": True}
    )
    assert private.status_code == 200
    detail = await status_of(world.admin, export)
    listed = (await world.admin.client.get(f"/workspaces/{world.acme}/exports")).json()
    for shown in (detail, listed[0]):
        assert (shown["status"], shown["counts"], shown["size_bytes"]) == ("expired", {}, None)
    assert (await download(world.admin, export, 409))["code"] == "export.expired"


async def test_expired_export_hides_captured_totals_while_a_project_is_trashed(
    db: AsyncSession, world: World
) -> None:
    await create(world.owner, world.general, "Retained in export totals", level_rank=0)
    export = await build(await request(world.owner, world.acme))
    await db.execute(
        update(Export)
        .where(Export.id == uuid.UUID(export["id"]))
        .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db.commit()
    await tasks.expire_exports.func()
    expired = await status_of(world.owner, export)
    assert expired["status"] == "expired"
    trash = f"/trash/project/{world.general}"
    assert (await world.owner.client.post(trash, json={"name": "General"})).status_code == 200
    assert (await world.owner.client.get(f"/exports/{export['id']}")).status_code == 404
    assert (await world.owner.client.post(f"{trash}/restore")).status_code == 204
    assert await status_of(world.owner, export) == expired


async def test_a_project_admin_exports_their_project(
    api: Api, db: AsyncSession, world: World
) -> None:
    await create(world.owner, world.general, "General page", level_rank=0)
    await create(world.owner, world.secret, "Secret plan", level_rank=0)
    response = await world.owner.client.post(
        f"/projects/{world.general}/members",
        json={"user_id": str(world.editor.id), "role": "admin"},
    )
    assert response.status_code == 201, response.text

    await request(world.editor, world.acme, 403)
    await request(world.editor, world.acme, 404, project_id=world.secret)
    await request(world.editor, world.other, 404, project_id=world.general)
    export = await build(await request(world.editor, world.acme, project_id=world.general))

    archive = await download(world.editor, export)
    assert [name for name in archive.namelist() if name.startswith("pages/")] == [
        "pages/general/General page.md"
    ]
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["project_id"] == world.general
    assert {project["name"] for project in manifest["projects"]} == {"General"}
    assert "viewer@example.com" in {member["email"] for member in manifest["members"]}


@pytest.mark.parametrize("kind", ["project", "workspace"])
async def test_queued_export_waits_for_restore(db: AsyncSession, world: World, kind: str) -> None:
    export = await request(world.owner, world.acme, project_id=world.general)
    target, name = (world.general, "General") if kind == "project" else (world.acme, "Acme")
    path = f"/trash/{kind}/{target}"
    assert (await world.owner.client.post(path, json={"name": name})).is_success
    from .search_support import run_jobs

    await run_jobs()
    row = await db.get_one(Export, uuid.UUID(export["id"]))
    assert row.status == "queued"
    assert row.error_code is None
    assert (await world.owner.client.post(path + "/restore")).is_success
    await run_jobs()
    await download(world.owner, export)
    await db.refresh(row)
    row.contents = {
        key: value for key, value in row.contents.items() if key != "source_projects_recorded"
    }
    await db.commit()
    await download(world.owner, export, 404)


async def test_failures_are_explained(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await create(world.owner, world.general, "Some page", level_rank=0)
    monkeypatch.setattr(service, "limit_bytes", lambda: 10)
    too_large = await build(await request(world.admin, world.acme))
    state = await status_of(world.admin, too_large)
    assert state["status"] == "failed"
    assert state["error"]["code"] == "too_large"
    assert "export one project at a time" in state["error"]["message"]
    monkeypatch.undo()

    stopped = await request(world.admin, world.acme)
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"role": "viewer"}
    )
    assert response.status_code == 200
    await build(stopped)
    # No longer an admin: the export itself answers 404, the list still says why.
    assert (await world.admin.client.get(f"/exports/{stopped['id']}")).status_code == 404
    listed = (await world.admin.client.get(f"/workspaces/{world.acme}/exports")).json()
    state = next(item for item in listed if item["id"] == stopped["id"])
    assert (state["status"], state["error"]["code"]) == ("failed", "no_access")


async def test_databases_and_whiteboards_are_exported_as_the_requester_reads_them(
    db: AsyncSession, world: World
) -> None:
    owner = world.owner
    customers = await create_database(owner, world.general, "Customers", level_rank=0)
    stage = await add_property(owner, customers, "Stage", "text")
    await create_row(owner, customers, "Acme Corp", values={stage["id"]: "Signed"})
    await create_row(owner, customers, "Hidden Corp", level_rank=30, values={stage["id"]: "Lead"})
    board = await create_board(owner, world.general, "Architecture", level_rank=0)
    assert (await put_scene(owner, board, [label("t1", "Load balancer")])).status_code == 200
    hidden_board = await create_board(owner, world.general, "Reorg", level_rank=30)
    assert (await put_scene(owner, hidden_board, [label("t2", "Who leaves")])).status_code == 200

    export = await build(await request(world.admin, world.acme))

    state = await status_of(world.admin, export)
    assert (state["counts"]["databases"], state["counts"]["whiteboards"]) == (1, 1)
    archive = await download(world.admin, export)
    names = archive.namelist()
    rows = archive.read("pages/general/Customers.csv").decode().splitlines()
    assert rows == ["Name,Stage", "Acme Corp,Signed"]
    assert 'rows_file: "Customers.csv"' in page_file(archive, "general/Customers.md")
    assert "pages/general/Customers/Acme Corp.md" in names
    assert not any("Hidden" in name or "Reorg" in name for name in names)
    scene = json.loads(archive.read("whiteboards/general/Architecture.json"))
    assert (scene["id"], scene["level"]) == (board["id"], "Public")
    assert [element["text"] for element in scene["elements"]] == ["Load balancer"]
    assert "Who leaves" not in json.dumps([archive.read(name).decode() for name in names])


async def test_export_includes_only_readable_html_sources_next_to_their_pages(world: World) -> None:
    parent = await create(world.owner, world.general, "Handbook", level_rank=0)
    source = "<!doctype html>\n<h1>Calendário</h1><script>document.title = 'Hello';</script>\n"
    for title, level in (("Calendar", 0), ("Private schedule", 30)):
        page = await create(
            world.owner, world.general, title, kind="html", parent_id=parent["id"], level_rank=level
        )
        response = await world.owner.client.put(
            f"/html-pages/{page['id']}/source", json={"html": source, "base_revision": 0}
        )
        assert response.is_success, response.text

    export = await build(await request(world.admin, world.acme))
    archive = await download(world.admin, export)
    assert page_file(archive, "Handbook/Calendar.html") == source
    markdown = page_file(archive, "Handbook/Calendar.md")
    assert 'kind: "html"' in markdown
    assert 'html_file: "Calendar.html"' in markdown
    assert source not in markdown
    assert not any("Private schedule" in name for name in archive.namelist())


async def test_nested_whiteboards_stay_with_their_page_and_embeds_are_links(
    db: AsyncSession, world: World
) -> None:
    owner = world.owner
    handbook = await create(owner, world.general, "Handbook", level_rank=0)
    sketch = await create_board(
        owner, world.general, "Sketch", level_rank=0, parent_page_id=handbook["id"]
    )
    reorg = await create_board(
        owner, world.general, "Reorg", level_rank=30, parent_page_id=handbook["id"]
    )
    assert (await put_scene(owner, reorg, [label("t1", "Who leaves")])).status_code == 200
    customers = await create_database(owner, world.general, "Customers", level_rank=0)
    payroll = await create_database(owner, world.general, "Payroll", level_rank=30)
    await create_row(owner, payroll, "Salary of Ada")
    await store(
        handbook["id"],
        embed(sketch["id"]),
        embed(reorg["id"]),
        view_block(customers["id"]),
        view_block(payroll["id"]),
    )

    archive = await download(world.admin, await build(await request(world.admin, world.acme)))

    names = archive.namelist()
    assert "pages/general/Handbook/Sketch.json" in names
    assert not any("whiteboards/" in name for name in names)
    scene = json.loads(archive.read("pages/general/Handbook/Sketch.json"))
    assert (scene["id"], scene["parent_page_id"]) == (sketch["id"], handbook["id"])
    text = page_file(archive, "general/Handbook.md")
    assert "[Sketch](Handbook/Sketch.json)" in text
    assert "[Customers](Customers.md)" in text
    assert "(not included in this export)" not in text
    everything = text + " ".join(names) + archive.read("manifest.json").decode()
    for hidden in ("Reorg", "Payroll", "Salary", reorg["id"], payroll["id"]):
        assert hidden not in everything

    whole = await download(owner, await build(await request(owner, world.acme)))
    text = page_file(whole, "general/Handbook.md")
    assert "[Reorg](Handbook/Reorg.json)" in text
    assert "[Payroll](Payroll.md)" in text
    assert "(not included in this export)" not in text
    assert "Who leaves" not in text
    assert "Salary of Ada" not in text


async def test_an_export_is_gone_once_the_requester_no_longer_reads_a_nested_whiteboard_in_it(
    db: AsyncSession, world: World
) -> None:
    owner = world.owner
    handbook = await create(owner, world.general, "Handbook", level_rank=0)
    before = await build(await request(world.admin, world.acme))
    # The only content above Internal: a whiteboard under the page, named by an embed line.
    reorg = await create_board(
        owner, world.general, "Reorg", level_rank=20, parent_page_id=handbook["id"]
    )
    await store(handbook["id"], embed(reorg["id"]))
    export = await build(await request(world.admin, world.acme))
    archive = await download(world.admin, export)
    assert "[Reorg](Handbook/Reorg.json)" in page_file(archive, "general/Handbook.md")
    recorded = await db.get(Export, uuid.UUID(export["id"]), populate_existing=True)
    assert recorded.contents["level_rank"] == 20

    member = f"/workspaces/{world.acme}/members/{world.admin.id}"
    lowered = await owner.client.patch(member, json={"clearance_rank": 10})
    assert lowered.status_code == 200, lowered.text
    assert (await world.admin.client.get(f"/exports/{export['id']}")).status_code == 404
    assert (await download(world.admin, export, 404))["code"] == "export.not_found"
    # The file built before the whiteboard existed holds nothing they lost.
    await download(world.admin, before)


async def test_a_workspace_that_requires_two_step_verification(
    api: Api, db: AsyncSession, world: World
) -> None:
    await create(world.owner, world.general, "Policy", level_rank=0)
    await require_two_step(world)

    held = await request(world.admin, world.acme, 403)
    assert held["code"] == "workspace.two_step_required"
    export = await build(await request(world.owner, world.acme))

    assert (await status_of(world.owner, export))["status"] == "ready"
    archive = await download(world.owner, export)
    assert "pages/general/Policy.md" in archive.namelist()


async def test_an_admin_signed_in_with_single_sign_on_exports_a_workspace_requiring_two_step(
    db: AsyncSession, world: World
) -> None:
    """The admin has a password but no two-step verification: the identity provider
    vouches for the second factor of this session, and so for the export it requests."""
    await create(world.owner, world.general, "Policy", level_rank=0)
    await require_two_step(world)
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == world.admin.id)
        .values(method=SessionMethod.OIDC)
    )
    await db.commit()

    export = await build(await request(world.admin, world.acme))

    assert (await status_of(world.admin, export))["status"] == "ready"
    assert "pages/general/Policy.md" in (await download(world.admin, export)).namelist()

    # Only that requirement is taken from the request: the role is read again at build time.
    stopped = await request(world.admin, world.acme, project_id=world.general)
    demoted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"role": "editor"}
    )
    assert demoted.status_code == 200, demoted.text
    await build(stopped)
    stored = await db.get_one(Export, uuid.UUID(stopped["id"]), populate_existing=True)
    assert (stored.status, stored.error_code) == ("failed", "no_access")
