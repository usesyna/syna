"""The project directory uses the viewer's access for every row and indicator."""

import uuid

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.connections.models import Connection, ConnectionState

from .conftest import Actor, World
from .connection_fakes import Scenario, install
from .test_connections_api import create
from .test_memory_api import extracted, imported, queue_reviews


async def directory(actor: Actor, workspace: str | None = None) -> dict:
    response = await actor.client.get(
        "/me/projects", params={"workspace_id": workspace} if workspace else {}
    )
    assert response.status_code == 200, response.text
    return {row["id"]: row for row in response.json()}


async def test_project_directory_applies_each_workspace_scope(world: World, db: AsyncSession):
    for project in (world.general, world.secret, world.other_general):
        await queue_reviews(world, project)
        for level in (0, 20):
            evidence = await imported(db, project, f"{project}-{level}", level_rank=level)
            await extracted(db, "Review me", evidence)

    mixed = await directory(world.editor)
    assert world.secret not in mixed
    assert (mixed[world.general]["role"], mixed[world.general]["review_count"]) == ("editor", 1)
    assert (mixed[world.other_general]["role"], mixed[world.other_general]["review_count"]) == (
        "viewer",
        0,
    )
    assert (await directory(world.owner))[world.secret]["review_count"] == 2
    assert await directory(world.editor, world.other) == {
        world.other_general: mixed[world.other_general]
    }
    assert world.other_general not in await directory(world.viewer)
    assert not await directory(world.viewer, world.other)


async def test_only_readable_failing_sources_mark_the_project(
    world: World, db: AsyncSession, monkeypatch
):
    install(monkeypatch, Scenario())
    for options in ({"level_rank": 20}, {"scope": "personal", "level_rank": 0}):
        source = await create(world.owner, world.acme, project_id=world.general, **options)
        await db.execute(
            update(Connection)
            .where(Connection.id == uuid.UUID(source["id"]))
            .values(state=ConnectionState.ERROR)
        )
    await db.commit()
    assert (await directory(world.owner))[world.general]["sources_need_attention"]
    assert not (await directory(world.editor))[world.general]["sources_need_attention"]

    visible = await create(world.owner, world.acme, project_id=world.general, level_rank=0)
    await db.execute(
        update(Connection)
        .where(Connection.id == uuid.UUID(visible["id"]))
        .values(state=ConnectionState.ACTIVE, consecutive_failures=1)
    )
    await db.commit()
    assert (await directory(world.editor))[world.general]["sources_need_attention"]
    assert not (await directory(world.viewer))[world.general]["sources_need_attention"]


async def test_directory_filters_precede_pagination(world, db):
    await queue_reviews(world, world.general)
    source = await imported(db, world.general, "Pending", level_rank=0)
    await extracted(db, "Review", source)

    async def select_page(**params):
        response = await world.editor.client.get("/me/projects", params={"limit": 1, **params})
        assert response.status_code == 200
        return [p["id"] for p in response.json()]

    assert await select_page(search="ACME", review=True, writable=True) == [world.general]
    assert await select_page(search="ACME", attention=True) == []
    assert await select_page(workspace_id=world.other, writable=True) == []
    assert await select_page(review=True, offset=1) == []
