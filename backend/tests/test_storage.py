"""Attachments: upload and download through the access scope, limits, trash and purge."""

import hashlib
import uuid
from collections.abc import AsyncIterator
from io import BytesIO
from pathlib import Path

import psycopg
import pytest
from fastapi import UploadFile
from httpx import AsyncClient
from sqlalchemy import event, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from syna.config import get_settings
from syna.db import engine, make_engine
from syna.storage import service, tasks
from syna.storage.backend import BlobNotFound, LocalStorage
from syna.storage.download import content_response
from syna.storage.models import Attachment, AttachmentPurpose

from .conftest import Actor, Api, World


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


async def upload(
    actor: Actor,
    project_id: str,
    content: bytes = b"hello world",
    *,
    name: str = "notes.txt",
    content_type: str = "text/plain",
    level_rank: int | None = None,
):
    data = {} if level_rank is None else {"level_rank": str(level_rank)}
    return await actor.client.post(
        f"/projects/{project_id}/attachments",
        files={"file": (name, content, content_type)},
        data=data,
    )


def _files(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()] if root.exists() else []


async def test_editor_uploads_and_members_download(world: World, storage_dir: Path) -> None:
    response = await upload(world.editor, world.general, b"hello world", name="../../etc/passwd")

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["file_name"] == "passwd"
    assert created["level_rank"] == 10  # the project's default level
    assert created["size_bytes"] == 11
    assert created["sha256"] == hashlib.sha256(b"hello world").hexdigest()
    assert "storage_key" not in created
    [blob] = _files(storage_dir)
    assert blob.read_bytes() == b"hello world"
    assert blob.relative_to(storage_dir).parts[0] == world.acme

    download = await world.admin.client.get(f"/attachments/{created['id']}/content")
    assert download.status_code == 200
    assert download.content == b"hello world"
    assert download.headers["content-type"] == "application/octet-stream"
    assert download.headers["content-disposition"].startswith('attachment; filename="passwd"')
    assert download.headers["x-content-type-options"] == "nosniff"

    meta = await world.editor.client.get(f"/attachments/{created['id']}")
    assert meta.json() == created
    listed = await world.editor.client.get(f"/projects/{world.general}/attachments")
    assert [item["id"] for item in listed.json()] == [created["id"]]


async def test_images_are_shown_inline_and_other_types_downloaded(world: World) -> None:
    png = (
        await upload(
            world.editor, world.general, b"\x89PNG", name="a.png", content_type="image/png"
        )
    ).json()
    svg = (
        await upload(
            world.editor, world.general, b"<svg/>", name="b.svg", content_type="image/svg+xml"
        )
    ).json()

    shown = await world.editor.client.get(f"/attachments/{png['id']}/content")
    downloaded = await world.editor.client.get(f"/attachments/{svg['id']}/content")

    assert shown.headers["content-type"] == "image/png"
    assert shown.headers["content-disposition"].startswith("inline")
    assert svg["content_type"] == "image/svg+xml"
    assert downloaded.headers["content-type"] == "application/octet-stream"
    assert downloaded.headers["content-disposition"].startswith("attachment")


async def test_nobody_uploads_above_their_clearance_or_without_edit_rights(
    api: Api, world: World
) -> None:
    above = await upload(world.editor, world.general, level_rank=20)
    unknown = await upload(world.admin, world.general, level_rank=15)
    viewer = await upload(world.viewer, world.general, level_rank=0)
    private = await upload(world.editor, world.secret)
    outsider = await upload(world.outsider, world.general)
    read_only, _ = await api.token(world.editor, read_only=True)
    token = await read_only.post(
        f"/projects/{world.general}/attachments", files={"file": ("a.txt", b"a", "text/plain")}
    )

    assert above.status_code == 403
    assert unknown.status_code == 422
    assert viewer.status_code == 403
    assert private.status_code == 404
    assert outsider.status_code == 404
    assert token.status_code == 403
    assert (await upload(world.admin, world.general, level_rank=20)).status_code == 201


async def test_attachments_are_visible_only_within_project_access_and_clearance(
    world: World,
) -> None:
    internal = (await upload(world.editor, world.general)).json()
    public = (await upload(world.editor, world.general, level_rank=0)).json()
    restricted = (await upload(world.admin, world.general, level_rank=20)).json()
    secret = (await upload(world.owner, world.secret)).json()

    for actor, visible in (
        (world.viewer, {public["id"]}),
        (world.editor, {public["id"], internal["id"]}),
        (world.admin, {public["id"], internal["id"], restricted["id"]}),
    ):
        listed = await actor.client.get(f"/projects/{world.general}/attachments")
        assert {item["id"] for item in listed.json()} == visible

    hidden = [
        (world.viewer, internal),
        (world.editor, restricted),
        (world.editor, secret),
        (world.outsider, public),
    ]
    for actor, attachment in hidden:
        for path in (
            f"/attachments/{attachment['id']}",
            f"/attachments/{attachment['id']}/content",
        ):
            assert (await actor.client.get(path)).status_code == 404


async def test_attachment_owned_by_another_domain_is_out_of_reach_of_the_access_scope(
    world: World, db: AsyncSession, storage_dir: Path
) -> None:
    class Upload:
        def __init__(self, content: bytes) -> None:
            self.content = content

        async def read(self, size: int = -1) -> bytes:
            content, self.content = self.content, b""
            return content

    owned = await service.create_owned_attachment(
        db,
        Upload(b"between two people"),
        workspace_id=uuid.UUID(world.acme),
        user_id=world.editor.id,
        file_name="private.txt",
        content_type="text/plain",
    )
    await db.commit()

    assert (owned.project_id, owned.level_rank, owned.size_bytes) == (None, None, 18)
    assert owned.purpose is AttachmentPurpose.OWNED
    assert len(_files(storage_dir)) == 1
    # Not even its uploader or the owner of the workspace reaches it as project content.
    for actor in (world.editor, world.owner, world.admin):
        for path in (f"/attachments/{owned.id}", f"/attachments/{owned.id}/content"):
            assert (await actor.client.get(path)).status_code == 404
        assert (await actor.client.delete(f"/attachments/{owned.id}")).status_code == 404
        listed = await actor.client.get(f"/projects/{world.general}/attachments")
        assert listed.json() == []
    assert (await service.usage(db)).bytes == 18
    response = await content_response(owned)
    assert b"".join([chunk async for chunk in response.body_iterator]) == b"between two people"


async def test_blob_cleanup_follows_savepoints(
    world: World, db: AsyncSession, storage_dir: Path
) -> None:
    async def store() -> Path:
        attachment = await service.create_owned_attachment(
            db,
            UploadFile(BytesIO(b"notes")),
            workspace_id=uuid.UUID(world.acme),
            user_id=world.editor.id,
            file_name="notes.txt",
            content_type="text/plain",
        )
        return storage_dir / attachment.storage_key

    committed = await store()
    await db.commit()
    outer = await store()
    savepoint = await db.begin_nested()
    assert (await store()).is_file()
    await savepoint.rollback()
    assert set(_files(storage_dir)) == {committed, outer}
    async with db.begin_nested():
        released = await store()
    assert set(_files(storage_dir)) == {committed, outer, released}
    await db.rollback()
    assert _files(storage_dir) == [committed]


async def test_blob_cleanup_goes_on_past_a_blob_it_cannot_remove(
    world: World, db: AsyncSession, storage_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = []
    for name in ("first.txt", "second.txt"):
        attachment = await service.create_owned_attachment(
            db,
            UploadFile(BytesIO(b"notes")),
            workspace_id=uuid.UUID(world.acme),
            user_id=world.editor.id,
            file_name=name,
            content_type="text/plain",
        )
        keys.append(attachment.storage_key)
    delete = LocalStorage.delete

    async def unreliable(self: LocalStorage, key: str) -> None:
        if key == keys[0]:
            raise OSError("storage unavailable")
        await delete(self, key)

    monkeypatch.setattr(LocalStorage, "delete", unreliable)
    await db.rollback()

    assert _files(storage_dir) == [storage_dir / keys[0]]


@pytest.fixture(params=["main", "worker"])
async def commit_engine(request: pytest.FixtureRequest) -> AsyncIterator[AsyncEngine]:
    if request.param == "main":
        yield engine
    else:
        worker_engine = make_engine(pool_size=1, max_overflow=0)
        try:
            yield worker_engine
        finally:
            await worker_engine.dispose()


@pytest.mark.parametrize(
    "committed",
    [True, False, None],
    ids=["lost-acknowledgement", "before-commit", "commit-pending"],
)
async def test_blob_cleanup_after_commit_error(
    world: World,
    db: AsyncSession,
    storage_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    committed: bool | None,
    commit_engine: AsyncEngine,
) -> None:
    async with AsyncSession(commit_engine, expire_on_commit=False) as session:
        await session.execute(select(1))
        attachment = await service.create_owned_attachment(
            session,
            UploadFile(BytesIO(b"notes")),
            workspace_id=uuid.UUID(world.acme),
            user_id=world.editor.id,
            file_name="notes.txt",
            content_type="text/plain",
        )
        key = attachment.storage_key
        if committed is not False:
            do_commit = commit_engine.dialect.do_commit

            def lose_acknowledgement(connection):
                if committed:
                    do_commit(connection)
                else:
                    # The connection drops while the server may still commit. Its transaction
                    # ends here, so that it holds no rows the next tests clean up.
                    connection.rollback()
                raise psycopg.OperationalError("lost commit acknowledgement")

            monkeypatch.setattr(commit_engine.dialect, "do_commit", lose_acknowledgement)
            with pytest.raises(OperationalError, match="lost commit acknowledgement"):
                await session.commit()
        else:

            @event.listens_for(session.sync_session, "before_commit")
            def refuse_commit(_session):
                raise RuntimeError("commit refused")

            with pytest.raises(RuntimeError, match="commit refused"):
                await session.commit()

    stored = await db.scalar(select(Attachment.storage_key).where(Attachment.id == attachment.id))
    blob = storage_dir / key
    if committed is None:
        # Whether the server commits is unknown: the blob stays until it is.
        assert blob.read_bytes() == b"notes"
    elif committed:
        assert stored == key
        assert blob.read_bytes() == b"notes"
    else:
        assert stored is None
        assert not blob.exists()


async def test_uploads_above_the_size_limit_are_refused_without_leftovers(
    world: World, storage_dir: Path, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "upload_max_mb", 1)
    limit = 1024 * 1024

    streamed = await upload(world.editor, world.general, b"x" * (limit + 10))
    announced = await upload(world.editor, world.general, b"x" * (limit + 200 * 1024))
    exact = await upload(world.editor, world.general, b"x" * limit)

    assert streamed.status_code == 413
    assert streamed.json()["detail"] == "The file is larger than the limit of 1 MB"
    assert announced.status_code == 413
    assert exact.status_code == 201
    assert len(_files(storage_dir)) == 1
    assert len((await db.scalars(select(Attachment))).all()) == 1


async def test_oversized_bodies_are_refused_before_anything_reads_them(
    world: World, anonymous: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "upload_max_mb", 1)
    monkeypatch.setattr(get_settings(), "request_max_mb", 1)
    url = f"/projects/{world.general}/attachments"

    async def unannounced() -> AsyncIterator[bytes]:
        yield b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\n'
        for _ in range(40):
            yield b"x" * 64 * 1024
        yield b"\r\n--b--\r\n"

    announced = await anonymous.post(url, files={"file": ("a.txt", b"x" * 2 * 1024 * 1024)})
    chunked = await anonymous.post(
        url, content=unannounced(), headers={"content-type": "multipart/form-data; boundary=b"}
    )
    other = await anonymous.post(
        "/memory/items", content=unannounced(), headers={"content-type": "application/json"}
    )

    # Refused as the body arrives, before authentication and before any parsing.
    assert [response.status_code for response in (announced, chunked, other)] == [413] * 3
    assert "limit of 1 MB" in chunked.json()["detail"]
    # Uploads have their own limit, above the one of other requests.
    monkeypatch.setattr(get_settings(), "upload_max_mb", 3)
    assert (await upload(world.editor, world.general, b"x" * 2 * 1024 * 1024)).status_code == 201


async def test_trash_requires_edit_rights_and_purge_removes_rows_and_blobs(
    api: Api, world: World, db: AsyncSession, storage_dir: Path
) -> None:
    attachment = (await upload(world.editor, world.general, level_rank=0)).json()

    assert (await world.viewer.client.delete(f"/attachments/{attachment['id']}")).status_code == 403
    assert (await world.editor.client.delete(f"/attachments/{attachment['id']}")).status_code == 204
    assert (await world.editor.client.get(f"/attachments/{attachment['id']}")).status_code == 404
    [event] = await api.audit(world.owner, world.acme, action="attachment.trash")
    assert event["target_id"] == attachment["id"]

    # Still within the retention: kept.
    await tasks.purge_trash.func()
    assert len(_files(storage_dir)) == 1

    await db.execute(
        update(Attachment).values(trashed_at=Attachment.trashed_at - service.TRASH_RETENTION)
    )
    await db.commit()
    await tasks.purge_trash.func()

    assert (await db.scalars(select(Attachment))).all() == []
    assert _files(storage_dir) == []


async def test_an_editor_restores_a_trashed_page_file_within_the_retention(
    api: Api, world: World, db: AsyncSession
) -> None:
    attachment = (await upload(world.editor, world.general, level_rank=0)).json()
    url = f"/attachments/{attachment['id']}"
    restore = f"{url}/restore"
    assert (await world.editor.client.post(restore)).status_code == 404  # not in the trash
    assert (await world.editor.client.delete(url)).status_code == 204

    # To a viewer, a file in the trash answers like one that is not there.
    refused = await world.viewer.client.post(restore)
    absent = await world.viewer.client.post(f"/attachments/{uuid.uuid4()}/restore")
    assert (refused.status_code, refused.json()) == (absent.status_code, absent.json())
    assert refused.json()["code"] == "attachment.not_found"
    assert (await world.outsider.client.post(restore)).status_code == 404
    restored = await world.editor.client.post(restore)
    assert restored.status_code == 200, restored.text
    assert (await world.viewer.client.get(f"{url}/content")).status_code == 200
    [event] = await api.audit(world.owner, world.acme, action="attachment.restore")
    assert event["target_id"] == attachment["id"]

    assert (await world.editor.client.delete(url)).status_code == 204
    await db.execute(
        update(Attachment).values(trashed_at=Attachment.trashed_at - service.TRASH_RETENTION)
    )
    await db.commit()
    assert (await world.editor.client.post(restore)).status_code == 404

    await db.execute(update(Attachment).values(trashed_at=func.now(), purpose="cover"))
    await db.commit()
    gone = await world.editor.client.post(restore)
    assert (gone.status_code, gone.json()["code"]) == (404, "attachment.not_found")


@pytest.mark.parametrize("batch", [1, 20])
async def test_a_blob_that_cannot_be_deleted_keeps_its_row_for_the_next_run(
    world: World,
    db: AsyncSession,
    storage_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    batch: int,
) -> None:
    monkeypatch.setattr(tasks, "PURGE_BATCH", batch)
    for content in (b"first", b"second"):
        attachment = (await upload(world.editor, world.general, content)).json()
        await world.editor.client.delete(f"/attachments/{attachment['id']}")
    await db.execute(
        update(Attachment).values(trashed_at=Attachment.trashed_at - service.TRASH_RETENTION)
    )
    await db.commit()
    delete = LocalStorage.delete
    failing = (await db.scalars(select(Attachment.storage_key).limit(1))).one()

    async def unreliable(self: LocalStorage, key: str) -> None:
        if key == failing:
            raise OSError("storage unavailable")
        await delete(self, key)

    monkeypatch.setattr(LocalStorage, "delete", unreliable)
    with pytest.raises(OSError, match="storage unavailable"):
        await tasks.purge_trash.func()

    # What could be deleted is gone; the rest waits, still in the trash, for the next run.
    assert (await db.scalars(select(Attachment.storage_key))).all() == [failing]
    assert len(_files(storage_dir)) == 1
    monkeypatch.setattr(LocalStorage, "delete", delete)
    await tasks.purge_trash.func()
    assert (await db.scalars(select(Attachment))).all() == []
    assert _files(storage_dir) == []


async def test_a_file_added_from_the_editor_is_a_page_file(world: World, db: AsyncSession) -> None:
    attachment = (await upload(world.editor, world.general)).json()
    stored = await db.get_one(Attachment, uuid.UUID(attachment["id"]))
    assert stored.purpose is AttachmentPurpose.PAGE


async def test_uploads_are_audited_without_their_name(api: Api, world: World) -> None:
    attachment = (await upload(world.editor, world.general, name="salaries.xlsx")).json()

    [event] = await api.audit(world.owner, world.acme, action="attachment.create")

    assert event["target_id"] == attachment["id"]
    assert "salaries" not in str(event)


async def test_usage_counts_live_and_trashed_bytes(world: World, db: AsyncSession) -> None:
    kept = (await upload(world.editor, world.general, b"12345")).json()
    trashed = (await upload(world.editor, world.general, b"123")).json()
    await world.editor.client.delete(f"/attachments/{trashed['id']}")

    usage = await service.usage(db)

    assert kept["size_bytes"] == 5
    assert (usage.attachments, usage.bytes, usage.trashed_bytes) == (2, 8, 3)
    assert usage.disk_free_bytes is not None
    by_workspace = {str(w.workspace_id): w for w in usage.workspaces}
    mine = by_workspace[world.acme]
    assert (mine.attachments, mine.bytes, mine.trashed_bytes) == (2, 8, 3)
    # A workspace without files is listed, with zeros.
    empty = by_workspace[world.other]
    assert (empty.attachments, empty.bytes, empty.trashed_bytes) == (0, 0, 0)


async def test_usage_totals_are_the_sum_of_the_workspaces(world: World, db: AsyncSession) -> None:
    await upload(world.editor, world.general, b"1234567")
    trashed = (await upload(world.editor, world.general, b"12")).json()
    await world.editor.client.delete(f"/attachments/{trashed['id']}")
    await upload(world.outsider, world.other_general, b"123456789012")
    gone = (await upload(world.outsider, world.other_general, b"1234")).json()
    await world.outsider.client.delete(f"/attachments/{gone['id']}")

    usage = await service.usage(db)

    by_workspace = {str(w.workspace_id): w for w in usage.workspaces}
    assert (by_workspace[world.acme].bytes, by_workspace[world.acme].trashed_bytes) == (9, 2)
    assert (by_workspace[world.other].bytes, by_workspace[world.other].trashed_bytes) == (16, 4)
    assert [str(w.workspace_id) for w in usage.workspaces[:2]] == [world.other, world.acme]
    assert (usage.attachments, usage.bytes, usage.trashed_bytes) == (4, 25, 6)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("report.pdf", "report.pdf"),
        ("C:\\Users\\me\\report.pdf", "report.pdf"),
        ("../../secret", "secret"),
        ('bad"name\r\n.txt', "bad_name__.txt"),
        ("...", "file"),
        ("", "file"),
        (None, "file"),
        ("a" * 300 + ".txt", "a" * 251 + ".txt"),
    ],
)
def test_file_names_are_sanitized(raw: str | None, expected: str) -> None:
    assert service.safe_file_name(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('What "now"? <1:2>|*.txt', 'What "now"? <1:2>|*.txt'),
        ("../../what?.txt", "what?.txt"),
        ("two\r\nlines.txt", "two__lines.txt"),
        ("bill\u202efdp.exe", "bill_fdp.exe"),
        ("..", "file"),
        (None, "file"),
    ],
)
def test_the_name_a_file_had_elsewhere_is_shown_as_it_was(raw: str | None, expected: str) -> None:
    assert service.shown_file_name(raw) == expected


async def test_local_storage_rejects_keys_outside_its_root(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)

    for key in ("../escape", "/etc/passwd", "a/../../b", "A/b", "a//b", ""):
        with pytest.raises(ValueError, match="Invalid storage key"):
            await storage.delete(key)
    with pytest.raises(BlobNotFound):
        await storage.open("missing/key")


async def test_local_storage_lists_its_keys_but_not_files_being_written(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "store")
    assert [key async for key in storage.list_keys()] == []

    async def chunks() -> AsyncIterator[bytes]:
        yield b"data"

    await storage.write("w1/a", chunks())
    await storage.write("exports/b", chunks())
    (tmp_path / "store" / "w1" / ".a.0123.part").write_bytes(b"partial")

    assert sorted([key async for key in storage.list_keys()]) == ["exports/b", "w1/a"]
