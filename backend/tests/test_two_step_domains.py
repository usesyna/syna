"""A workspace that requires two-step verification, seen from every content domain."""

from pathlib import Path

import pytest

from syna.config import get_settings

from .conftest import Api, World
from .test_imports import obsidian_vault, run_import
from .test_pages_realtime import Collaborator, Server, create
from .test_pages_realtime import server as server
from .test_two_step import enrol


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


async def test_background_work_started_by_a_verified_person_still_runs(world: World) -> None:
    await require_two_step(world)
    await enrol(world.editor)

    result = await run_import(world.editor, world.general, obsidian_vault())

    assert result["state"] == "done", result
