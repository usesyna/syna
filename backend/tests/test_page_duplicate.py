"""Duplicating a page: what the copy has, what it never has, and who may make one.

Acme's General project has the default level 10: owner (everything), admin (20), editor (10),
viewer (0).
"""

import asyncio
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.config import get_settings
from syna.pages import document, duplicate
from syna.pages.models import PageRevision
from syna.pages.realtime import rooms
from syna.storage.models import Attachment

from .conftest import Actor, Api, World
from .database_support import add_property, create_database, create_row, run_query
from .search_support import note
from .test_database_view_block import view_block
from .test_page_covers import PNG, set_image
from .test_page_memory import mirror_of, run_job
from .test_pages import create
from .test_sharing import cite, link_to, paragraph, person, store, t
from .test_whiteboards_embedding import embed
from .test_whiteboards_nesting import board


@pytest.fixture(autouse=True)
def _storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")


async def duplicate_of(actor: Actor, page_id: str, expect: int = 201, **body: object) -> dict:
    response = await actor.client.post(f"/pages/{page_id}/duplicate", json=body)
    assert response.status_code == expect, response.text
    return response.json()


async def titles(actor: Actor, url: str) -> list[str]:
    response = await actor.client.get(url)
    assert response.status_code == 200, response.text
    return [node["title"] for node in response.json()]


async def content_of(actor: Actor, page_id: str) -> dict:
    response = await actor.client.get(f"/pages/{page_id}/content")
    assert response.status_code == 200, response.text
    return response.json()


def dumped(content: dict | None) -> str:
    return json.dumps(content)


# --- A doc page ----------------------------------------------------------------


async def test_the_copy_sits_right_after_the_original_with_its_icon_width_and_cover(
    world: World,
) -> None:
    parent = await create(world.editor, world.general, "Handbook", level_rank=0)
    first = await create(world.editor, world.general, "First", parent_id=parent["id"])
    await create(world.editor, world.general, "Second", parent_id=parent["id"])
    await world.editor.client.patch(
        f"/pages/{first['id']}",
        json={
            "icon": "📘",
            "full_width": True,
            "show_subpages": False,
            "show_backlinks": False,
            "cover": {"token": "rose"},
        },
    )

    copy = await duplicate_of(world.editor, first["id"])
    assert copy["title"] == "Copy of First"
    assert (copy["project_id"], copy["parent_id"], copy["level_rank"], copy["kind"]) == (
        world.general,
        parent["id"],
        first["level_rank"],
        "doc",
    )
    assert (copy["icon"], copy["full_width"], copy["cover"]["token"]) == ("📘", True, "rose")
    assert (copy["show_subpages"], copy["show_backlinks"]) == (False, False)
    assert (copy["copied_pages"], copy["copied_rows"], copy["skipped"]) == (1, 0, [])
    assert copy["created_by_id"] == str(world.editor.id)
    assert await titles(world.editor, f"/pages/{parent['id']}/children") == [
        "First",
        "Copy of First",
        "Second",
    ]
    # The original is untouched.
    assert (await world.editor.client.get(f"/pages/{first['id']}")).json()["title"] == "First"


async def test_an_untitled_page_is_copied_and_a_long_title_stays_within_its_limit(
    world: World,
) -> None:
    untitled = await create(world.editor, world.general, "", level_rank=0)
    assert (await duplicate_of(world.editor, untitled["id"]))["title"] == "Copy of Untitled"
    long = await create(world.editor, world.general, "x" * 255, level_rank=0)
    assert len((await duplicate_of(world.editor, long["id"]))["title"]) == 255


async def test_the_copy_has_the_content_and_its_own_history(db: AsyncSession, world: World) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    await store(page["id"], paragraph(t("Launch on "), t("Friday", {"type": "bold"})))
    saved = await world.editor.client.post(f"/pages/{page['id']}/revisions", json={"label": "v1"})
    assert saved.status_code == 201

    copy = await duplicate_of(world.editor, page["id"])
    original = await content_of(world.editor, page["id"])
    duplicated = await content_of(world.editor, copy["id"])
    assert duplicated["text"] == original["text"] == "Launch on Friday"
    assert duplicated["content"] == original["content"]
    assert duplicated["version"] == 1
    # The revisions of the original stay with it.
    revisions = (await db.scalars(select(PageRevision.page_id))).all()
    assert str(copy["id"]) not in {str(i) for i in revisions}
    assert (await world.editor.client.get(f"/pages/{copy['id']}/revisions")).json() == []


async def test_the_content_keeps_the_ids_it_points_at_and_leaves_the_originals_own_behind(
    world: World,
    db: AsyncSession,
) -> None:
    other = await create(world.editor, world.general, "Other", level_rank=0)
    board_id = (await board(world.editor, world.general, "Sketch"))["id"]
    thread = str(uuid.uuid4())
    item = str((await note(db, world.editor, world.general, "Source", level_rank=0)).id)
    missing = str(uuid.uuid4())
    anchored = t("Friday", {"type": f"commentAnchor--{thread[:8]}", "attrs": {"threadId": thread}})
    living = {
        "type": "blockContainer",
        "attrs": {"id": str(uuid.uuid4())},
        "content": [
            {
                "type": "livingBlock",
                "attrs": {
                    "ruleId": str(uuid.uuid4()),
                    "updatedAt": "",
                    "sources": "[]",
                    "status": "ready",
                    "state": "ready",
                },
            },
            {"type": "blockGroup", "content": [paragraph(t("Generated from memory"))]},
        ],
    }
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    await store(
        page["id"],
        paragraph(
            t("Due "),
            anchored,
            t(" see "),
            link_to(other["id"]),
            t(" and "),
            cite(item),
            cite(missing),
        ),
        paragraph(person(world.editor)),
        embed(board_id),
        living,
        paragraph(t("After")),
    )

    copy = await duplicate_of(world.editor, page["id"])
    duplicated = await content_of(world.editor, copy["id"])
    text = dumped(duplicated["content"])
    # Ids of what the page shows to each reader are the same: the copy shows no more, no less.
    for value in (other["id"], item, board_id, str(world.editor.id)):
        assert value in text
    # What belongs to the original alone is not copied.
    assert missing not in text
    assert thread not in text
    assert "commentAnchor" not in text
    assert "livingBlock" not in text
    assert "Generated from memory" not in duplicated["text"]
    assert duplicated["text"] == "Due Friday see  and \nAfter"
    original = dumped((await content_of(world.editor, page["id"]))["content"])
    assert thread in original
    assert "livingBlock" in original


async def test_the_copy_is_no_more_readable_than_the_original(world: World) -> None:
    parent = await create(world.owner, world.general, "Board", level_rank=20)
    page = await create(
        world.owner, world.general, "Minutes", parent_id=parent["id"], level_rank=30
    )

    copy = await duplicate_of(world.owner, page["id"])
    assert (copy["parent_id"], copy["level_rank"]) == (parent["id"], 30)
    # Whoever cannot read the original cannot read the copy: the same answer as for any page.
    assert (await world.editor.client.get(f"/pages/{copy['id']}")).status_code == 404
    assert (await world.admin.client.get(f"/pages/{copy['id']}")).status_code == 404
    assert (await world.owner.client.get(f"/pages/{copy['id']}")).status_code == 200
    # An editor who cannot read it cannot copy it either.
    refused = await world.editor.client.post(f"/pages/{page['id']}/duplicate", json={})
    assert refused.status_code == 404


async def test_the_image_of_a_cover_is_copied_as_the_copys_own(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    image = (await set_image(world.editor, page["id"]))["cover"]["attachment_id"]
    await world.editor.client.patch(f"/pages/{page['id']}", json={"cover": {"offset": 20}})

    copy = await duplicate_of(world.editor, page["id"])
    assert copy["cover"]["kind"] == "image"
    assert copy["cover"]["offset"] == 20
    assert copy["cover"]["attachment_id"] != image
    downloaded = await world.viewer.client.get(
        f"/attachments/{copy['cover']['attachment_id']}/content"
    )
    assert downloaded.content == PNG
    # Removing the cover of the original does not take the copy's image away.
    await world.editor.client.patch(f"/pages/{page['id']}", json={"cover": None})
    assert (
        await world.viewer.client.get(f"/attachments/{copy['cover']['attachment_id']}/content")
    ).status_code == 200
    stored = await db.scalar(
        select(Attachment.level_rank).where(
            Attachment.id == uuid.UUID(copy["cover"]["attachment_id"])
        )
    )
    assert stored == 0


async def test_who_may_duplicate_and_what_cannot_be_duplicated(api: Api, world: World) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    assert (await duplicate_of(world.viewer, page["id"], 403))["code"] == "permission.role_required"
    await duplicate_of(world.admin, page["id"])

    trashed = await create(world.editor, world.general, "Gone", level_rank=0)
    await world.editor.client.delete(f"/pages/{trashed['id']}")
    await duplicate_of(world.editor, trashed["id"], 409)
    await duplicate_of(world.outsider, page["id"], 404)
    await duplicate_of(world.editor, str(uuid.uuid4()), 404)

    database = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    row = await create_row(world.editor, database, "A")
    refused = await duplicate_of(world.editor, row["id"], 409)
    assert refused["code"] == "page.not_duplicable"
    whiteboard_page = await create(
        world.editor, world.general, "Old board", kind="whiteboard", level_rank=0
    )
    assert (await duplicate_of(world.editor, whiteboard_page["id"], 409))["code"] == (
        "page.not_duplicable"
    )

    events = await api.audit(world.owner, world.acme, action="page.duplicate")
    assert len(events) == 1
    assert events[0]["actor"]["user_id"] == str(world.admin.id)
    assert events[0]["metadata"] == {
        "source_id": page["id"],
        "include_subpages": False,
        "pages": 1,
        "rows": 0,
        "skipped": 0,
    }


@pytest.mark.parametrize("include_subpages", [False, True])
async def test_a_duplicate_has_what_editors_just_typed(
    world: World, include_subpages: bool
) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    source = (
        await create(world.editor, world.general, "Details", parent_id=page["id"])
        if include_subpages
        else page
    )
    await store(source["id"], paragraph(t("Saved")))

    # An edit that is still in the room, not stored yet.
    async with rooms.open(uuid.UUID(source["id"])) as room:
        room.apply_measured(
            lambda doc: document.append_content(doc, document.from_text("Typed just now")) or True
        )
        room.dirty = True
        copy = await asyncio.wait_for(
            duplicate_of(world.editor, page["id"], include_subpages=include_subpages), timeout=5
        )

    copied_id = copy["id"]
    if include_subpages:
        response = await world.editor.client.get(f"/pages/{copied_id}/children")
        assert response.is_success, response.text
        [child] = response.json()
        copied_id = child["id"]
    assert "Typed just now" in (await content_of(world.editor, copied_id))["text"]


# --- With sub-pages --------------------------------------------------------------


async def test_sub_pages_are_copied_in_order_each_at_its_own_level(world: World) -> None:
    root = await create(world.owner, world.general, "Handbook", level_rank=0)
    first = await create(world.owner, world.general, "Intro", parent_id=root["id"])
    await create(world.owner, world.general, "Deep", parent_id=first["id"], level_rank=20)
    await create(world.owner, world.general, "Outro", parent_id=root["id"])

    # Without the option, only the page.
    alone = await duplicate_of(world.owner, root["id"])
    assert alone["copied_pages"] == 1
    assert await titles(world.owner, f"/pages/{alone['id']}/children") == []

    copy = await duplicate_of(world.owner, root["id"], include_subpages=True)
    assert copy["copied_pages"] == 4
    assert await titles(world.owner, f"/pages/{copy['id']}/children") == ["Intro", "Outro"]
    intro = (await world.owner.client.get(f"/pages/{copy['id']}/children")).json()[0]
    deep = (await world.owner.client.get(f"/pages/{intro['id']}/children")).json()
    assert [(node["title"], node["level_rank"]) for node in deep] == [("Deep", 20)]
    assert intro["id"] != first["id"]
    # The original tree is as it was.
    assert await titles(world.owner, f"/pages/{root['id']}/children") == ["Intro", "Outro"]


async def test_a_page_with_sub_pages_the_caller_cannot_open_is_not_copied(world: World) -> None:
    root = await create(world.owner, world.general, "Handbook", level_rank=0)
    await create(world.owner, world.general, "Open", parent_id=root["id"])
    await create(world.owner, world.general, "Board only", parent_id=root["id"], level_rank=30)

    copy = await duplicate_of(world.editor, root["id"], include_subpages=True)
    assert await titles(world.editor, f"/pages/{copy['id']}/children") == ["Open"]
    # Without sub-pages there is nothing to hide: the page alone is copied.
    await duplicate_of(world.editor, root["id"])
    siblings = await titles(world.owner, f"/projects/{world.general}/pages")
    assert siblings.count("Copy of Handbook") == 2


async def test_a_duplicate_has_a_size_limit(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    root = await create(world.owner, world.general, "Handbook", level_rank=0)
    for number in range(3):
        await create(world.owner, world.general, f"Page {number}", parent_id=root["id"])
    monkeypatch.setattr(duplicate, "MAX_PAGES", 3)

    refused = await duplicate_of(world.owner, root["id"], 409, include_subpages=True)
    assert refused["code"] == "page.duplicate_too_large"
    assert refused["params"] == {"limit": 3}
    assert await titles(world.owner, f"/projects/{world.general}/pages") == ["Handbook"]


async def test_whiteboards_under_a_page_are_left_out_and_listed(world: World) -> None:
    root = await create(world.owner, world.general, "Handbook", level_rank=0)
    sketch = await board(world.owner, world.general, "Sketch", parent_page_id=root["id"])
    await store(root["id"], embed(sketch["id"]))

    copy = await duplicate_of(world.owner, root["id"], include_subpages=True)
    assert copy["skipped"] == [{"id": sketch["id"], "kind": "whiteboard", "reason": "whiteboard"}]
    assert (await world.owner.client.get(f"/pages/{copy['id']}/children")).json() == []
    # The page still shows the same whiteboard: it is an id.
    assert sketch["id"] in dumped((await content_of(world.owner, copy["id"]))["content"])


# --- Databases ---------------------------------------------------------------------


async def simple_database(actor: Actor, project_id: str, parent_id: str | None = None) -> dict:
    fields = {"parent_id": parent_id} if parent_id else {}
    database = await create_database(actor, project_id, "Tasks", level_rank=0, **fields)
    status = await add_property(actor, database, "Status", "select", options=[{"name": "Open"}])
    await add_property(actor, database, "Done", "checkbox")
    await actor.client.post(
        f"/databases/{database['id']}/views", json={"name": "Open only", "layout": "board"}
    )
    open_id = status["config"]["options"][0]["id"]
    await create_row(actor, database, "First", values={"Status": open_id, "Done": True})
    await create_row(actor, database, "Second", values={"Done": False})
    return database


async def test_a_simple_database_is_copied_with_its_schema_views_and_optionally_its_rows(
    world: World,
) -> None:
    database = await simple_database(world.editor, world.general)

    bare = await duplicate_of(world.editor, database["id"])
    assert bare["kind"] == "database"
    assert bare["title"] == "Copy of Tasks"
    assert (bare["copied_pages"], bare["copied_rows"]) == (1, 0)
    detail = (await world.editor.client.get(f"/databases/{bare['id']}")).json()
    original = (await world.editor.client.get(f"/databases/{database['id']}")).json()
    assert [p["name"] for p in detail["properties"]] == [p["name"] for p in original["properties"]]
    assert [p["id"] for p in detail["properties"]] == [p["id"] for p in original["properties"]]
    assert [(v["name"], v["layout"]) for v in detail["views"]] == [
        (v["name"], v["layout"]) for v in original["views"]
    ]
    assert {v["id"] for v in detail["views"]}.isdisjoint(v["id"] for v in original["views"])
    assert (await run_query(world.editor, bare))["rows"] == []

    full = await duplicate_of(world.editor, database["id"], include_subpages=True)
    assert (full["copied_pages"], full["copied_rows"]) == (1, 2)
    rows = (await run_query(world.editor, full))["rows"]
    assert [(row["title"], row["values"]) for row in rows] == [
        (row["title"], row["values"]) for row in (await run_query(world.editor, database))["rows"]
    ]
    # The rows are the copy's own: changing one leaves the original alone.
    assert {row["id"] for row in rows}.isdisjoint(
        row["id"] for row in (await run_query(world.editor, database))["rows"]
    )
    assert [r["title"] for r in (await run_query(world.editor, database))["rows"]] == [
        "First",
        "Second",
    ]


async def test_what_hangs_under_the_rows_of_a_database_is_copied_by_the_same_rules(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = await create(world.owner, world.general, "Handbook", level_rank=0)
    database = await simple_database(world.owner, world.general, root["id"])
    [first, _] = (await run_query(world.owner, database))["rows"]
    notes = await create(world.owner, world.general, "Notes", parent_id=first["id"], level_rank=0)
    await create(world.owner, world.general, "Deep", parent_id=notes["id"], level_rank=20)
    inner = await simple_database(world.owner, world.general, first["id"])
    linked = await create_database(
        world.owner, world.general, "Linked", level_rank=0, parent_id=first["id"]
    )
    await add_property(world.owner, linked, "Tasks", "relation", database_id=inner["id"])
    sketch = await board(world.owner, world.general, "Sketch", parent_page_id=first["id"])

    copy = await duplicate_of(world.owner, root["id"], include_subpages=True)
    assert {(item["id"], item["kind"], item["reason"]) for item in copy["skipped"]} == {
        (sketch["id"], "whiteboard", "whiteboard"),
        (linked["id"], "database", "linked_database"),
    }
    # The page, the database, the notes and their sub-page, the database inside a row; and the
    # rows of both databases (2 and 2).
    assert (copy["copied_pages"], copy["copied_rows"]) == (5, 4)
    [tasks] = (await world.owner.client.get(f"/pages/{copy['id']}/children")).json()
    [row, _] = (await run_query(world.owner, tasks))["rows"]
    assert row["id"] != first["id"]
    under = (await world.owner.client.get(f"/pages/{row['id']}/children")).json()
    assert sorted((node["title"], node["kind"]) for node in under) == [
        ("Notes", "doc"),
        ("Tasks", "database"),
    ]
    notes_copy = next(node for node in under if node["title"] == "Notes")
    deep = (await world.owner.client.get(f"/pages/{notes_copy['id']}/children")).json()
    assert [(node["title"], node["level_rank"]) for node in deep] == [("Deep", 20)]
    # The original is as it was.
    assert len((await world.owner.client.get(f"/pages/{first['id']}/children")).json()) == 4

    # The size limit counts what hangs under the rows.
    monkeypatch.setattr(duplicate, "MAX_PAGES", 9)
    refused = await duplicate_of(world.owner, root["id"], 409, include_subpages=True)
    assert refused["code"] == "page.duplicate_too_large"
    monkeypatch.setattr(duplicate, "MAX_PAGES", 200)

    await create(world.owner, world.general, "Board only", parent_id=first["id"], level_rank=30)
    copied = await duplicate_of(world.editor, root["id"], include_subpages=True)
    assert "Board only" not in str(copied)


async def test_the_body_of_a_row_shows_the_copy_of_a_database_copied_with_it(
    world: World,
) -> None:
    root = await create(world.owner, world.general, "Handbook", level_rank=0)
    shown = await simple_database(world.owner, world.general, root["id"])
    # Created after the database it shows: it is copied after it, and before it, both ways.
    holder = await create_database(
        world.owner, world.general, "Holder", level_rank=0, parent_id=root["id"]
    )
    kept = await simple_database(world.owner, world.general)
    row = await create_row(world.owner, holder, "Row")
    view = shown["views"][0]["id"]
    await store(row["id"], view_block(shown["id"], view), view_block(kept["id"]))
    [first, _] = (await run_query(world.owner, shown))["rows"]
    await store(first["id"], view_block(shown["id"], view))

    copy = await duplicate_of(world.owner, root["id"], include_subpages=True)
    copies = {
        node["title"]: node["id"]
        for node in (await world.owner.client.get(f"/pages/{copy['id']}/children")).json()
    }
    assert set(copies) == {"Tasks", "Holder"}
    new_views = (await world.owner.client.get(f"/databases/{copies['Tasks']}")).json()["views"]

    def shown_by(content: dict) -> list[dict]:
        found = []
        pending = [content]
        while pending:
            node = pending.pop()
            if isinstance(node, dict):
                if node.get("type") == "databaseView":
                    found.append(node["attrs"])
                pending.extend(node.get("content") or [])
        return found

    [held] = (await run_query(world.owner, {"id": copies["Holder"]}))["rows"]
    inside = sorted(
        shown_by((await content_of(world.owner, held["id"]))["content"]),
        key=lambda attrs: attrs["databaseId"] == kept["id"],
    )
    # The database copied with the page is shown through its copy, the one kept elsewhere is not.
    assert [attrs["databaseId"] for attrs in inside] == [copies["Tasks"], kept["id"]]
    assert inside[0]["viewId"] == new_views[0]["id"] != view
    # So are the rows of the copied database itself.
    rows = (await run_query(world.owner, {"id": copies["Tasks"]}))["rows"]
    [own] = shown_by(
        (await content_of(world.owner, next(r["id"] for r in rows if r["title"] == "First")))[
            "content"
        ]
    )
    assert (own["databaseId"], own["viewId"]) == (copies["Tasks"], new_views[0]["id"])
    # The original rows still show the original.
    [original] = shown_by((await content_of(world.owner, first["id"]))["content"])
    assert original["databaseId"] == shown["id"]


async def test_a_database_that_leads_to_another_is_not_copied_and_the_answer_says_so(
    world: World,
) -> None:
    root = await create(world.owner, world.general, "Handbook", level_rank=0)
    simple = await simple_database(world.owner, world.general, root["id"])
    linked = await create_database(
        world.owner, world.general, "Linked", level_rank=0, parent_id=root["id"]
    )
    await add_property(world.owner, linked, "Tasks", "relation", database_id=simple["id"])

    copy = await duplicate_of(world.owner, root["id"], include_subpages=True)
    assert copy["skipped"] == [
        {"id": linked["id"], "kind": "database", "reason": "linked_database"}
    ]
    assert (copy["copied_pages"], copy["copied_rows"]) == (2, 2)
    assert await titles(world.owner, f"/pages/{copy['id']}/children") == ["Tasks"]

    refused = await duplicate_of(world.owner, linked["id"], 409)
    assert refused["code"] == "page.not_duplicable"
    assert "another one" in refused["detail"]


async def test_a_database_shown_in_a_page_points_at_its_copy(world: World) -> None:
    root = await create(world.owner, world.general, "Handbook", level_rank=0)
    database = await simple_database(world.owner, world.general, root["id"])
    elsewhere = await simple_database(world.owner, world.general)
    view = database["views"][0]["id"]
    await store(
        root["id"],
        view_block(database["id"], view),
        view_block(elsewhere["id"]),
        embed(str(uuid.uuid4())),
    )

    copy = await duplicate_of(world.owner, root["id"], include_subpages=True)
    [inside] = (await world.owner.client.get(f"/pages/{copy['id']}/children")).json()
    blocks = (await content_of(world.owner, copy["id"]))["content"]["content"][0]["content"]
    shown = [block["content"][0]["attrs"] for block in blocks[:2]]
    # The one that lived under the page follows the copy; the one kept elsewhere stays.
    assert shown[0]["databaseId"] == inside["id"]
    assert shown[0]["viewId"] != view
    new_views = (await world.owner.client.get(f"/databases/{inside['id']}")).json()["views"]
    assert shown[0]["viewId"] == new_views[0]["id"]
    assert shown[1]["databaseId"] == elsewhere["id"]
    # The original still shows its own.
    original = (await content_of(world.owner, root["id"]))["content"]["content"][0]["content"]
    assert original[0]["content"][0]["attrs"]["databaseId"] == database["id"]


async def test_the_copy_of_a_page_is_part_of_the_memory_like_any_page(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    await store(page["id"], paragraph(t("Seals last a year")))
    copy = await duplicate_of(world.editor, page["id"])
    await run_job(copy["id"])

    mirror = await mirror_of(db, copy["id"])
    assert mirror is not None
    assert (mirror.title, mirror.level_rank, mirror.project_id) == (
        "Copy of Plan",
        0,
        uuid.UUID(world.general),
    )
    assert mirror.body == "Seals last a year"
