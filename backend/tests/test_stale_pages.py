"""Knowledge health: stale pages and "still accurate" reviews.

Acme's General project has the default level 10: owner (everything), admin
(20), editor (10), viewer (0). Secret is private to the owner and the admin.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.memory import service as memory
from syna.memory.models import FactOrigin
from syna.pages.models import Page

from .conftest import World
from .database_support import create_database, create_row
from .test_page_memory import create, mirror_of, settle
from .test_two_step_domains import require_two_step


async def age(db: AsyncSession, page: dict, days: int) -> None:
    await db.execute(
        update(Page)
        .where(Page.id == uuid.UUID(page["id"]))
        .values(updated_at=datetime.now(UTC) - timedelta(days=days))
    )
    await db.commit()


async def stale(actor, url: str, expect: int = 200) -> dict:
    response = await actor.client.get(url)
    assert response.status_code == expect, response.text
    return response.json()


def titles(result: dict) -> list[str]:
    return [item["title"] for item in result["items"]]


async def test_stale_pages_are_ranked_by_how_much_they_are_still_used(
    db: AsyncSession, world: World
) -> None:
    owner = world.owner
    cited = await create(owner, world.general, "Cited policy", level_rank=0)
    forgotten = await create(owner, world.general, "Forgotten notes", level_rank=0)
    fresh = await create(owner, world.general, "Fresh page", level_rank=0)
    linking = await create(owner, world.general, "Linking page", level_rank=0)
    citing = await create(owner, world.general, "Citing page", level_rank=0)
    await settle(linking["id"], [("mention", cited["id"])])
    mirror = await mirror_of(db, cited["id"])
    await settle(citing["id"], [("cite", mirror.id)])
    await memory.create_fact(
        db, None, body="Derived", evidence_ids=[mirror.id], origin=FactOrigin.AUTO
    )
    await db.commit()
    for page in (cited, forgotten, linking, citing):
        await age(db, page, 200)
    await age(db, fresh, 10)

    result = await stale(world.editor, f"/workspaces/{world.acme}/health/stale-pages")

    assert result["threshold_days"] == 180
    assert result["total"] == 4
    first = result["items"][0]
    assert (first["title"], first["backlinks"], first["citations"]) == ("Cited policy", 2, 1)
    # Without links or citations, the oldest first.
    assert titles(result) == ["Cited policy", "Forgotten notes", "Linking page", "Citing page"]

    project = await stale(world.editor, f"/projects/{world.general}/health/stale-pages?limit=1")
    assert project["total"] == 4
    assert titles(project) == ["Cited policy"]

    response = await owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"stale_page_days": 365}
    )
    assert response.status_code == 200, response.text
    result = await stale(world.editor, f"/workspaces/{world.acme}/health/stale-pages")
    assert (result["threshold_days"], result["items"]) == (365, [])


async def test_counts_and_lists_follow_the_readers_access(db: AsyncSession, world: World) -> None:
    owner = world.owner
    target = await create(owner, world.general, "Shared target", level_rank=0)
    above = await create(owner, world.general, "Restricted citer", level_rank=20)
    secret = await create(owner, world.secret, "Secret citer", level_rank=0)
    hidden_stale = await create(owner, world.general, "Restricted stale", level_rank=20)
    await settle(above["id"], [("mention", target["id"])])
    await settle(secret["id"], [("mention", target["id"])])
    for page in (target, above, secret, hidden_stale):
        await age(db, page, 400)

    as_editor = await stale(world.editor, f"/workspaces/{world.acme}/health/stale-pages")
    as_admin = await stale(world.admin, f"/workspaces/{world.acme}/health/stale-pages")

    assert titles(as_editor) == ["Shared target"]
    assert as_editor["items"][0]["backlinks"] == 0
    by_title = {item["title"]: item for item in as_admin["items"]}
    assert by_title["Shared target"]["backlinks"] == 2
    assert set(by_title) == {
        "Shared target",
        "Restricted citer",
        "Secret citer",
        "Restricted stale",
    }

    await stale(world.viewer, f"/workspaces/{world.acme}/health/stale-pages", 403)
    await stale(world.viewer, f"/projects/{world.general}/health/stale-pages", 403)
    await stale(world.editor, f"/projects/{world.secret}/health/stale-pages", 404)
    await stale(world.outsider, f"/workspaces/{world.acme}/health/stale-pages", 404)


async def test_marking_a_page_still_accurate_restarts_its_clock(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.owner, world.general, "Handbook", level_rank=0)
    await age(db, page, 300)
    review_url = f"/pages/{page['id']}/review"

    before = await stale(world.viewer, review_url)
    assert before["reviewed_at"] is None
    assert (await world.viewer.client.post(review_url)).status_code == 403

    response = await world.editor.client.post(review_url)
    assert response.status_code == 200, response.text
    assert response.json()["reviewed_by_name"] == "Editor"

    shown = await stale(world.viewer, review_url)
    assert shown["reviewed_at"] is not None
    assert shown["reviewed_by_id"] == str(world.editor.id)
    result = await stale(world.editor, f"/workspaces/{world.acme}/health/stale-pages")
    assert result["items"] == []

    hidden = await create(world.owner, world.secret, "Secret page", level_rank=0)
    assert (await world.editor.client.get(f"/pages/{hidden['id']}/review")).status_code == 404
    assert (await world.editor.client.post(f"/pages/{hidden['id']}/review")).status_code == 404


async def test_databases_and_their_rows_are_not_listed(db: AsyncSession, world: World) -> None:
    database = await create_database(world.owner, world.general, "Customers", level_rank=0)
    row = await create_row(world.owner, database, "Acme Corp")
    doc = await create(world.owner, world.general, "Old notes", level_rank=0)
    for page in (database, row, doc):
        await age(db, page, 400)

    result = await stale(world.editor, f"/workspaces/{world.acme}/health/stale-pages")

    assert (result["total"], titles(result)) == (1, ["Old notes"])


async def test_a_workspace_that_requires_two_step_verification(world: World) -> None:
    await require_two_step(world)

    for url in (
        f"/workspaces/{world.acme}/health/stale-pages",
        f"/projects/{world.general}/health/stale-pages",
    ):
        held = await world.editor.client.get(url)
        assert (held.status_code, held.json()["code"]) == (403, "workspace.two_step_required")
    await stale(world.owner, f"/workspaces/{world.acme}/health/stale-pages")
