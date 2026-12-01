from sqlalchemy.ext.asyncio import AsyncSession

from .conftest import Actor, World
from .database_support import add_property, create_database, create_row
from .messaging import create_channel, join, mention, post
from .test_memory_api import extracted, imported, queue_reviews
from .test_notifications import comment_mention, open_thread, page, text


async def inbox(actor: Actor, workspace: str | None = None) -> dict:
    response = await actor.client.get(
        "/me/inbox", params={"workspace_id": workspace} if workspace else {}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_facts_require_current_access_to_fact_and_every_source(
    world: World, db: AsyncSession
) -> None:
    await queue_reviews(world, world.general)
    await queue_reviews(world, world.secret)
    private = await imported(db, world.secret, "private contract", level_rank=0)
    await extracted(db, "Private terms", private)
    source = await imported(db, world.general, "contract", level_rank=0)
    fact = await extracted(db, "Review the contract", source)
    assert [row["id"] for row in (await inbox(world.editor))["facts"]] == [str(fact.id)]
    assert not (await inbox(world.viewer))["facts"]
    assert not (await inbox(world.editor, world.other))["facts"]
    source.level_rank = 20
    await db.commit()
    assert not (await inbox(world.editor))["facts"]


async def test_approval_requires_the_version_the_reviewer_saw(world: World, db: AsyncSession):
    await queue_reviews(world, world.general)
    source = await imported(db, world.general, "Agreement", level_rank=0)
    fact = await extracted(db, "Friday works", source)
    item = f"/memory/items/{fact.id}"
    review = f"/me/inbox/facts/{fact.id}/review"
    [before] = (await inbox(world.editor))["facts"]
    detail = await world.editor.client.get(item)
    assert detail.json()["updated_at"] == before["updated_at"]

    changed = await world.owner.client.patch(item, json={"body": "Monday works"})
    assert changed.status_code == 200, changed.text
    [after] = (await inbox(world.editor))["facts"]
    assert after["updated_at"] != before["updated_at"]
    assert after["updated_at"] == changed.json()["updated_at"]

    missing_version = await world.editor.client.post(review, json={"decision": "approve"})
    assert missing_version.status_code == 422
    stale = await world.editor.client.post(
        review, json={"decision": "approve", "expected_updated_at": before["updated_at"]}
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["code"] == "memory.fact_changed"
    assert (await world.viewer.client.get(item)).status_code == 404

    payload = {"decision": "approve", "expected_updated_at": after["updated_at"]}
    assert (await world.viewer.client.post(review, json=payload)).status_code == 404
    approved = await world.editor.client.post(review, json=payload)
    assert approved.status_code == 204, approved.text
    visible = await world.viewer.client.get(item)
    assert visible.json()["body"] == "Monday works"
    assert not (await inbox(world.editor))["facts"]


async def test_older_task_and_fact_labels_change_the_first_page_revision(
    world: World, db: AsyncSession
):
    async def read_page(**params) -> dict:
        response = await world.editor.client.get("/me/inbox", params={"limit": 1, **params})
        assert response.status_code == 200, response.text
        return response.json()

    await queue_reviews(world, world.general)
    source = await imported(db, world.general, "Agreement", level_rank=0)
    await extracted(db, "Older fact", source)
    older = await create_database(world.owner, world.general, "Old database")
    newer = await create_database(world.owner, world.other_general, "New database")
    for table in (older, newer):
        owner = await add_property(world.owner, table, "Owner", "person")
        due = await add_property(world.owner, table, "Due", "date")
        await create_row(
            world.owner,
            table,
            "Due task",
            values={owner["id"]: [str(world.editor.id)], due["id"]: "2000-01-01"},
        )
    first = await read_page()
    second = await read_page(cursor=first["next_cursor"])
    third = await read_page(cursor=second["next_cursor"])
    assert second["tasks"][0]["database_title"] == "Old database"
    assert third["facts"][0]["title"] == "Older fact"

    database = await world.owner.client.patch(
        f"/pages/{older['id']}", json={"title": "Renamed database"}
    )
    assert database.status_code == 200, database.text
    refreshed = await read_page()
    assert refreshed["tasks"] == first["tasks"]
    assert refreshed["revision"] != first["revision"]
    second = await read_page(cursor=refreshed["next_cursor"])
    assert second["tasks"][0]["database_title"] == "Renamed database"

    project = await world.owner.client.patch(
        f"/projects/{world.general}", json={"name": "Renamed project"}
    )
    assert project.status_code == 200, project.text
    renamed = await read_page()
    assert renamed["tasks"] == first["tasks"]
    assert renamed["revision"] != refreshed["revision"]
    second = await read_page(cursor=renamed["next_cursor"])
    third = await read_page(cursor=second["next_cursor"])
    assert second["tasks"][0]["project_name"] == "Renamed project"
    assert third["facts"][0]["project"] == "Renamed project"

    # Renaming a level only changes the fact metadata, not any task or fact row.
    levels = await world.owner.client.get(f"/workspaces/{world.acme}/levels")
    level = next(level for level in levels.json() if level["name"] == third["facts"][0]["level"])
    renamed_level = await world.owner.client.patch(
        f"/workspaces/{world.acme}/levels/{level['id']}", json={"name": "Review level"}
    )
    assert renamed_level.status_code == 200, renamed_level.text
    assert (await read_page())["revision"] != renamed["revision"]


async def test_only_due_assigned_readable_rows(world: World, monkeypatch) -> None:
    table = await create_database(world.owner, world.general)
    person = await add_property(world.owner, table, "Owner", "person")
    due = await add_property(world.owner, table, "Due", "date")
    mine = {person["id"]: [str(world.editor.id)], due["id"]: "2001-01-01"}
    await create_row(world.owner, table, "Due", values=mine)
    await create_row(world.owner, table, "Hidden", values=mine, level_rank=20)
    await create_row(world.owner, table, "Later", values={**mine, due["id"]: "2099-01-01"})
    await create_row(
        world.owner, table, "No deadline", values={person["id"]: [str(world.editor.id)]}
    )
    other = await create_database(world.owner, world.other_general)
    lead = await add_property(world.owner, other, "Lead", "person")
    deadline = await add_property(world.owner, other, "Deadline", "date")
    await create_row(
        world.owner,
        other,
        "Other workspace",
        values={
            lead["id"]: [str(world.editor.id)],
            deadline["id"]: "2002-01-01",
        },
    )
    assert {r["title"] for r in (await inbox(world.editor))["tasks"]} == {"Due", "Other workspace"}
    assert [r["title"] for r in (await inbox(world.editor, world.other))["tasks"]] == [
        "Other workspace"
    ]
    assert not (await inbox(world.viewer, world.other))["tasks"]
    assert not (await inbox(world.owner))["tasks"]

    from datetime import datetime

    from syna.inbox import router

    class FixedDay(datetime):
        @classmethod
        def now(cls, zone):
            return cls(2026, 11, 21, 12, tzinfo=zone)

    monkeypatch.setattr(router, "datetime", FixedDay)
    await create_row(
        world.owner, table, "Late today", values={**mine, due["id"]: "2026-11-22T01:00:00Z"}
    )
    local = await world.editor.client.get(
        "/me/inbox", params={"workspace_id": world.acme, "time_zone": "America/New_York"}
    )
    assert {row["title"] for row in local.json()["tasks"]} == {"Due", "Late today"}
    assert [row["title"] for row in (await inbox(world.editor, world.acme))["tasks"]] == ["Due"]


async def test_notifications_include_mentions_replies_and_comments_on_my_page(world: World) -> None:
    channel = await create_channel(world.owner, world.general, "inbox", level_rank=0)
    await join(world.editor, channel)
    root = await post(world.editor, channel, "Question")
    await post(world.owner, channel, "Reply", thread_root_id=root["id"])
    await post(world.owner, channel, f"{mention(world.editor)} please check")
    target = await page(world.editor, world.general, "My plan")
    await open_thread(world.owner, target["id"], text("Comment on the plan"))
    rows = (await inbox(world.editor))["notices"]
    assert {r["kind"] for r in rows} == {"mention", "thread_reply", "comment_thread_opened"}
    assert not (await inbox(world.editor, world.other))["notices"]
    await world.editor.client.post("/notifications/read", json={})
    assert not (await inbox(world.editor))["notices"]


async def test_editing_an_older_mention_changes_the_inbox_revision(world: World) -> None:
    channel = await create_channel(world.owner, world.general, "mentions", level_rank=0)
    await join(world.editor, channel)
    tag = mention(world.editor)
    older = await post(world.owner, channel, f"{tag} Friday works")
    await post(world.owner, channel, f"{tag} Please check")

    async def read_page(**params) -> dict:
        response = await world.editor.client.get("/me/inbox", params={"limit": 1, **params})
        assert response.status_code == 200, response.text
        return response.json()

    first = await read_page()
    second = await read_page(cursor=first["next_cursor"])
    [notice] = second["notices"]
    assert notice["target"]["id"] == older["id"]
    assert notice["excerpt"].endswith("Friday works")
    assert second["revision"] == first["revision"]

    edited = await world.owner.client.patch(
        f"/messages/{older['id']}", json={"body": f"{tag} Monday works"}
    )
    assert edited.status_code == 200, edited.text
    refreshed = await read_page()
    assert refreshed["notices"] == first["notices"]
    assert refreshed["revision"] != first["revision"]

    refreshed_second = await read_page(cursor=refreshed["next_cursor"])
    assert refreshed_second["revision"] == refreshed["revision"]
    assert refreshed_second["notices"] == [
        {**notice, "excerpt": notice["excerpt"].replace("Friday works", "Monday works")}
    ]


async def test_comment_edits_and_page_titles_change_the_inbox_revision(world: World) -> None:
    target = await page(world.owner, world.general, "Draft plan")
    tag = comment_mention(world.editor)
    await open_thread(world.owner, target["id"], [tag, *text(" Check Friday")])
    first = await inbox(world.editor)
    [notice] = first["notices"]
    assert notice["excerpt"] == "@ Check Friday"

    edited = await world.owner.client.patch(
        f"/comments/{notice['target']['id']}", json={"body": [tag, *text(" Check Monday")]}
    )
    assert edited.status_code == 200, edited.text
    after_edit = await inbox(world.editor)
    assert after_edit["revision"] != first["revision"]
    assert after_edit["notices"] == [{**notice, "excerpt": "@ Check Monday"}]

    renamed = await world.owner.client.patch(f"/pages/{target['id']}", json={"title": "Plan"})
    assert renamed.status_code == 200, renamed.text
    after_rename = await inbox(world.editor)
    assert after_rename["revision"] != after_edit["revision"]
    assert after_rename["notices"] == [{**after_edit["notices"][0], "place": "Plan"}]


async def test_mixed_channel_evidence_is_hidden_from_all_projections(api, world, db):
    from .test_messaging_memory import items, mirror_now

    await queue_reviews(world, world.general)
    channel = await create_channel(world.editor, world.general, "notes", level_rank=0)
    await post(world.editor, channel, "Design estimates")
    await mirror_now(channel)
    message = (await items(db, channel))["day"]
    regular = await imported(db, world.general, "Design brief", level_rank=0)
    fact = await extracted(db, "Combined estimates", regular, message, title="Combined estimates")
    assert str(fact.id) in str((await inbox(world.editor))["facts"])
    token, _ = await api.token(world.editor, workspace_id=world.acme)
    for endpoint, group in [("home", "reviews"), ("inbox", "facts")]:
        response = await token.get("/me/" + endpoint)
        assert response.status_code == 200
        assert response.json()[group] == []
    project = next(p for p in (await token.get("/me/projects")).json() if p["id"] == world.general)
    assert project["review_count"] == 0

    current = (await world.owner.client.get(f"/memory/items/{fact.id}")).json()
    approved = await world.owner.client.post(
        f"/memory/items/{fact.id}/review",
        json={"decision": "approve", "review_revision": current["review_revision"]},
    )
    assert approved.status_code == 200
    mentioned = await world.owner.client.post(
        "/comment-threads",
        json={
            "target_type": "memory_item",
            "target_id": str(fact.id),
            "body": [comment_mention(world.editor)],
        },
    )
    assert mentioned.status_code == 201
    [notice] = (await inbox(world.editor))["notices"]
    assert notice["place"] == "Combined estimates"
    # Rendering a known id independently must apply the same evidence predicate.
    rendered = await token.patch(f"/notifications/{notice['id']}", json={"read": False})
    assert rendered.status_code == 404
    for endpoint, key in [("home", "mentions"), ("inbox", "notices")]:
        result = await token.get("/me/" + endpoint)
        assert result.status_code == 200
        assert result.json()[key] == []
    assert (await token.get("/me/inbox/counts")).json() == []


async def test_inbox_pages_and_badges_apply_scope_before_rendering(world, db, monkeypatch):
    from syna.notifications import service

    await queue_reviews(world, world.general)
    source = await imported(db, world.general, "source", level_rank=0)
    fact = await extracted(db, "Older review", source)
    for project in (world.general, world.other_general):
        channel = await create_channel(world.owner, project, "mentions", level_rank=0)
        await join(world.editor, channel)
        for _ in range(3):
            await post(world.owner, channel, mention(world.editor))

    rendered = []
    render = service.render

    async def record(session, principal, rows):
        rendered.append(len(rows))
        return await render(session, principal, rows)

    monkeypatch.setattr(service, "render", record)
    params = {"workspace_id": world.acme, "limit": 1}
    first = (await world.editor.client.get("/me/inbox", params=params)).json()
    second = (
        await world.editor.client.get(
            "/me/inbox", params={**params, "cursor": first["next_cursor"]}
        )
    ).json()
    assert first["has_more"]
    assert second["has_more"]
    assert first["notices"][0]["id"] != second["notices"][0]["id"]
    assert first["revision"] == second["revision"]
    assert first["notices"][0]["workspace_id"] == second["notices"][0]["workspace_id"] == world.acme
    badges = await world.editor.client.get("/me/inbox/counts", params={"workspace_id": world.acme})
    assert badges.json() == [
        {
            "workspace_id": world.acme,
            "count": 4,
            "tasks": 0,
            "captures": 0,
            "people": 3,
            "review": 1,
            "approvals": 0,
            "visible_tasks": 0,
        }
    ]
    assert rendered == [1, 1]

    review = await world.editor.client.get("/me/inbox", params={**params, "kind": "review"})
    assert [f["id"] for f in review.json()["facts"]] == [str(fact.id)]
    assert not review.json()["has_more"]
    hidden = first["notices"][0]["id"]
    shown = await world.editor.client.get(
        "/me/inbox", params={**params, "hidden": hidden, "kind": "people"}
    )
    assert shown.json()["notices"] == second["notices"]
    [counts] = (
        await world.editor.client.get(
            "/me/inbox/counts", params={"hidden": hidden, "workspace_id": world.acme}
        )
    ).json()
    assert (counts["count"], counts["people"], counts["review"]) == (3, 2, 1)

    # Reading an older notice changes the revision while leaving page one's boundary in place.
    assert (
        await world.editor.client.patch(
            f"/notifications/{second['notices'][0]['id']}", json={"read": True}
        )
    ).status_code == 200
    refreshed = (await world.editor.client.get("/me/inbox", params=params)).json()
    assert refreshed["notices"] == first["notices"]
    assert refreshed["revision"] != first["revision"]
    # The removed notice can still be used as a position. The next notice is not skipped.
    tail = (
        await world.editor.client.get(
            "/me/inbox", params={**params, "cursor": second["next_cursor"]}
        )
    ).json()
    new_second = (
        await world.editor.client.get(
            "/me/inbox", params={**params, "cursor": refreshed["next_cursor"]}
        )
    ).json()
    assert tail["notices"] == new_second["notices"]
    assert len(tail["notices"]) == 1
    assert tail["revision"] == refreshed["revision"]
