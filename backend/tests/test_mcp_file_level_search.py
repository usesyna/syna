"""Attachment confidentiality and search filter parity."""

import uuid

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.storage.models import Attachment

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .search_support import imported, install_embeddings, note
from .test_mcp import token
from .test_mcp_databases import mcp_writes
from .test_project_files import paste, storage_dir, upload  # noqa: F401


async def test_only_uploaded_files_can_be_raised_within_clearance(api: Api, world: World) -> None:
    [file] = await upload(
        world.editor.client, world.general, ("draft.txt", b"Draft"), level_rank="0"
    )
    pasted = await paste(world.editor, world.general, "clip.txt", b"Clip", "text/plain")
    args = {"project_id": world.general, "file_id": file["attachment_id"]}
    async with connect(await token(api, world.viewer)) as viewer:
        assert (await call(viewer, "set_file_level", **args, level_rank=10)).is_error
    async with connect(await token(api, world.editor)) as editor:
        assert (await call(editor, "set_file_level", **args, level_rank=20)).is_error
        await ok(editor, "set_file_level", **args, level_rank=10)
        assert (await call(editor, "set_file_level", **args, level_rank=0)).is_error
        assert (
            await call(
                editor,
                "set_file_level",
                project_id=world.general,
                file_id=pasted["id"],
                level_rank=10,
            )
        ).error["code"] == "file.level_unsupported"
    for path in (f"/attachments/{file['attachment_id']}", f"/memory/items/{file['item']['id']}"):
        assert (await world.editor.client.get(path)).json()["level_rank"] == 10
        assert (await world.viewer.client.get(path)).status_code == 404
    assert len(await mcp_writes(api, world, "set_file_level")) == 1


async def test_raising_the_memory_item_cannot_lower_its_attachment(
    api: Api, world: World, db: AsyncSession
) -> None:
    [file] = await upload(
        world.admin.client, world.general, ("draft.txt", b"Draft"), level_rank="0"
    )
    await db.execute(
        update(Attachment)
        .where(Attachment.id == uuid.UUID(file["attachment_id"]))
        .values(level_rank=20)
    )
    await db.commit()
    async with connect(await token(api, world.admin)) as client:
        refused = await call(
            client,
            "set_file_level",
            project_id=world.general,
            file_id=file["item"]["id"],
            level_rank=10,
        )
        assert refused.error["code"] == "file.lowering"
    assert (await world.admin.client.get(f"/attachments/{file['attachment_id']}")).json()[
        "level_rank"
    ] == 20
    assert (await world.admin.client.get(f"/memory/items/{file['item']['id']}")).json()[
        "level_rank"
    ] == 0


async def test_search_filters_match_rest(api: Api, world: World, db: AsyncSession) -> None:
    connection = uuid.uuid4()
    await imported(
        db,
        world.general,
        "Pump issue",
        "The pump leaks",
        connection_id=connection,
        author={"name": "Maintainer"},
    )
    await note(db, world.editor, world.general, "Pump note", "Fix the pump")
    async with connect(await token(api, world.editor)) as client:
        for filters, expected in [
            ({"source_types": ["github"]}, ["Pump issue"]),
            ({"connection_id": str(connection)}, ["Pump issue"]),
            ({"author": "maintainer"}, ["Pump issue"]),
            ({"author_user_id": str(world.editor.id)}, ["Pump note"]),
            ({"verified": True}, []),
        ]:
            rest = await world.editor.client.get(
                "/search",
                params={
                    "q": "pump",
                    **{
                        ("source_type" if k == "source_types" else k): v for k, v in filters.items()
                    },
                },
            )
            assert rest.status_code == 200
            found = await ok(
                client,
                "search",
                query="pump",
                workspace_id=[world.acme],
                project_id=[world.general],
                **filters,
            )
            assert (
                [h["title"] for h in found.data["hits"]]
                == [h["title"] for h in rest.json()["hits"]]
                == expected
            ), filters


async def test_search_only_sends_connection_query_to_its_provider(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    embedder = install_embeddings(monkeypatch)
    monkeypatch.setattr(get_settings(), "llm_allowed_hosts", ["other.example.test"])
    response = await world.owner.client.put(
        f"/workspaces/{world.other}/models/embedding",
        json={
            "provider": "openai_compatible",
            "model": "text-embedding-3-small",
            "base_url": "https://other.example.test/v1",
            "api_key": "test-key",
        },
    )
    assert response.status_code == 200
    connection = uuid.uuid4()
    await imported(db, world.general, "Pump", connection_id=connection)
    other_connection = uuid.uuid4()
    await imported(db, world.other_general, "Pipeline", connection_id=other_connection)
    async with connect(await token(api, world.editor)) as client:
        await ok(client, "search", query="pipe", connection_id=str(other_connection))
        await ok(client, "search", query="pump", connection_id=str(connection))
        await ok(client, "search", query="elsewhere", connection_id=str(uuid.uuid4()))
    assert list(zip(embedder.inputs, embedder.hosts, strict=True)) == [
        ("pipe", "other.example.test"),
        ("pump", "api.openai.com"),
    ]


async def test_personal_workspace_keeps_both_file_levels(api: Api, world: World) -> None:
    workspaces = (await world.owner.client.get("/workspaces")).json()
    personal = next(w for w in workspaces if w["kind"] == "personal")
    project = await api.default_project(world.owner, personal["id"])
    [file] = await upload(
        world.owner.client, project["id"], ("draft.txt", b"Draft"), level_rank="0"
    )
    async with connect(await token(api, world.owner)) as client:
        result = await call(
            client,
            "set_file_level",
            project_id=project["id"],
            file_id=file["attachment_id"],
            level_rank=10,
        )
        assert result.error["code"] == "file.level_unsupported"
    for path in (f"/attachments/{file['attachment_id']}", f"/memory/items/{file['item']['id']}"):
        assert (await world.owner.client.get(path)).json()["level_rank"] == 0
