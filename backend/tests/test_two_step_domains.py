"""A workspace that requires two-step verification, seen from every content domain."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.pages import realtime
from syna.search.models import EmbeddingState, IndexedItem
from syna.whiteboards.realtime import rooms as whiteboard_rooms

from .conftest import PASSWORD, Api, World
from .database_support import create_database, create_row
from .search_support import install_embeddings, run_jobs, search, titles
from .test_imports import obsidian_vault, run_import
from .test_pages_realtime import Collaborator, Server, create
from .test_pages_realtime import server as server
from .test_two_step import enrol
from .test_whiteboards import create as create_board


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


async def require_two_step(world: World) -> None:
    await enrol(world.owner)
    response = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
    )
    assert response.status_code == 200, response.text


async def test_every_domain_holds_out_a_credential_without_two_step(
    api: Api, world: World, server: Server
) -> None:
    page = await create(world.owner, world.general, "Plan", level_rank=0)
    await require_two_step(world)
    token, _ = await api.token(world.editor)

    for client in (world.editor.client, token):
        for path in (
            f"/workspaces/{world.acme}/search?q=plan",
            f"/workspaces/{world.acme}/connections",
            f"/projects/{world.general}/files",
            f"/projects/{world.general}/imports",
            f"/projects/{world.general}/whiteboards",
        ):
            held = await client.get(path)
            assert (held.status_code, held.json()["code"]) == (
                403,
                "workspace.two_step_required",
            ), path
        # Searching every workspace leaves Acme out.
        everywhere = await client.get("/search", params={"q": "plan"})
        assert everywhere.status_code == 200, everywhere.text
        assert everywhere.json()["hits"] == []

    # The realtime room of a page refuses the session as it refuses anyone without access.
    refused = await Collaborator.join(server, world.editor, page)
    assert await refused.closed() == 4403

    # Once enrolled, the editor gets back in.
    await enrol(world.editor)
    assert (await world.editor.client.get(f"/projects/{world.general}/files")).status_code == 200
    joined = await Collaborator.join(server, world.editor, page)
    await joined.socket.close()


@pytest.mark.parametrize("target", ["page", "row", "whiteboard"])
@pytest.mark.parametrize("change", ["required", "reset", "disabled"])
async def test_losing_two_step_closes_open_connections_at_once(
    world: World, server: Server, monkeypatch: pytest.MonkeyPatch, change: str, target: str
) -> None:
    # Without the periodic check: only the change itself can trigger the check.
    monkeypatch.setattr(realtime, "ACCESS_RECHECK_SECONDS", 3600)
    if target == "page":
        page = await create(world.owner, world.general, "Plan", level_rank=0)
    elif target == "row":
        page = await create_row(world.owner, await create_database(world.owner, world.general))
    else:
        page = await create_board(world.owner, world.general, "Plan", level_rank=0)
        server.url = server.url.replace("/realtime/pages", "/realtime/whiteboards")
    if change == "required":
        await enrol(world.owner)
    else:
        await require_two_step(world)
        _, recovery_codes = await enrol(world.editor)
    editor = await Collaborator.join(server, world.editor, page)
    owner = await Collaborator.join(server, world.owner, page)
    await editor.synced.wait()

    if change == "required":
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
        )
        assert response.status_code == 200, response.text
    elif change == "reset":
        # The administrator confirms with their password; the person's sessions end.
        response = await world.owner.client.post(
            f"/instance/users/{world.editor.id}/two-step/reset", json={"password": PASSWORD}
        )
        assert response.status_code == 204, response.text
    else:
        response = await world.editor.client.post(
            "/auth/two-step/disable", json={"password": PASSWORD, "code": recovery_codes[0]}
        )
        assert response.status_code == 204, response.text

    assert await editor.closed() == (4401 if change == "reset" else 4403)
    if target == "whiteboard":
        await owner.leave()
        await whiteboard_rooms.shutdown()
    else:
        await owner.type("Still verified")
        await owner.leave()


async def test_background_work_started_by_a_verified_person_still_runs(world: World) -> None:
    await require_two_step(world)
    await enrol(world.editor)

    result = await run_import(world.editor, world.general, obsidian_vault())

    assert result["state"] == "done", result


async def test_embeddings_are_computed_in_a_workspace_that_requires_two_step(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The embedding job acts for no person, so the requirement never holds it out."""
    embedder = install_embeddings(monkeypatch)
    await require_two_step(world)
    created = await world.owner.client.post(
        "/memory/items",
        json={"project_id": world.general, "title": "Car maintenance", "body": "Oil yearly"},
    )
    assert created.status_code == 201, created.text

    await run_jobs()

    state = await db.scalar(
        select(IndexedItem.embedding_state).where(
            IndexedItem.item_id == uuid.UUID(created.json()["id"])
        )
    )
    assert state is EmbeddingState.EMBEDDED
    assert embedder.sent("Oil yearly")
    found = await search(world.owner.client, "automobile", path=f"/workspaces/{world.acme}/search")
    assert (found["mode"], titles(found)) == ("hybrid", ["Car maintenance"])
