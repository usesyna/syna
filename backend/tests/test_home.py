"""Home uses each source's current project, clearance, audience and role."""

from sqlalchemy.ext.asyncio import AsyncSession

from .conftest import Actor, World
from .database_support import add_property, create_database, create_row
from .messaging import create_channel, join, mention, post
from .test_favourites import page
from .test_memory_api import extracted, imported, queue_reviews


async def home(actor: Actor, workspace: str | None = None) -> dict:
    response = await actor.client.get(
        "/me/home", params={"workspace_id": workspace} if workspace else {}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_cross_workspace_and_filtered_recent_pages(world: World) -> None:
    parent = await page(world.owner, world.general, "Parent", level_rank=0)
    await page(world.owner, world.general, "Nested", parent_id=parent["id"])
    await page(world.owner, world.secret, "Private project")
    await page(world.owner, world.general, "Above clearance", level_rank=20)
    await page(world.owner, world.other_general, "Elsewhere", level_rank=0)

    async def recent(actor, workspace=None):
        return [item["title"] for item in (await home(actor, workspace))["recent"]]

    assert await recent(world.editor) == ["Elsewhere", "Nested", "Parent"]
    assert await recent(world.editor, world.other) == ["Elsewhere"]
    assert await recent(world.viewer, world.other) == []
    assert await recent(world.viewer) == ["Nested", "Parent"]


async def test_assigned_rows_only_match_active_person_properties_under_current_access(
    world: World,
) -> None:
    db = await create_database(world.owner, world.general)
    person = await add_property(world.owner, db, "Reviewer", "person")
    due = await add_property(world.owner, db, "Deadline", "date")
    stage = await add_property(world.owner, db, "Progress", "status")
    complete = next(o["id"] for o in stage["config"]["options"] if o["group"] == "complete")
    mine = {person["id"]: [str(world.editor.id)], due["id"]: "2026-11-21"}
    await create_row(world.owner, db, "Read this", values=mine)
    await create_row(world.owner, db, "Already done", values={**mine, stage["id"]: complete})
    await create_row(world.owner, db, "Restricted", values=mine, level_rank=20)
    await create_row(
        world.owner, db, "Someone else's", values={person["id"]: [str(world.owner.id)]}
    )
    elsewhere = await create_database(world.owner, world.other_general)
    reviewer = await add_property(world.owner, elsewhere, "Lead", "person")
    await create_row(
        world.owner, elsewhere, "View only", values={reviewer["id"]: [str(world.editor.id)]}
    )
    rows = (await home(world.editor))["assigned"]
    assert [r["title"] for r in rows] == ["View only", "Read this"]
    assert rows[0]["complete_status"] is None
    assert (rows[1]["due"], rows[1]["complete_status"]) == ("2026-11-21", complete)
    deleted = await world.owner.client.delete(f"/databases/{db['id']}/properties/{person['id']}")
    assert deleted.status_code == 200
    assert (await home(world.editor, world.acme))["assigned"] == []


async def test_reviews_and_mentions_follow_current_source_visibility(
    world: World, db: AsyncSession
) -> None:
    await queue_reviews(world, world.general)
    source = await imported(db, world.general, "Readable", level_rank=0)
    fact = await extracted(db, "Check the budget", source)
    high = await imported(db, world.general, "Restricted", level_rank=20)
    await extracted(db, "Restricted budget", high)
    channel = await create_channel(world.owner, world.general, "updates", level_rank=0)
    await join(world.editor, channel)
    await post(world.owner, channel, f"{mention(world.editor)} please confirm")
    data = await home(world.editor)
    assert [r["id"] for r in data["reviews"]] == [str(fact.id)]
    assert [m["place"] for m in data["mentions"]] == ["#updates"]
    assert (await home(world.viewer))["reviews"] == []
    assert (await home(world.editor, world.other))["mentions"] == []
    await world.editor.client.post("/notifications/read", json={})
    assert (await home(world.editor))["mentions"] == []
