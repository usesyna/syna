"""Attachment confidentiality and search filter parity."""

import uuid

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.storage.models import Attachment

from .conftest import Api, World
from .mcp_support import call, connect, ok
from .search_support import imported, note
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
