import asyncio
import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from sqlalchemy import event, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto
from syna.backup import alembic_config
from syna.db import SessionLocal, engine
from syna.mcp import content, tools
from syna.mcp.tools import Call, Outcome, RecentChanges, recent_changes
from syna.memory import service as memory
from syna.memory.content import Provenance, SourceItem
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import document
from syna.pages import service as pages
from syna.pages.models import Page, PageKind
from syna.whiteboards import service as boards
from syna.whiteboards.models import Whiteboard
from syna.workspaces.models import Project, Workspace

from .conftest import Api, World
from .database_support import add_property, create_database, create_row, update_row
from .mcp_support import Result, call, connect, ok
from .messaging import create_channel, post
from .migration_support import historical_downgrade
from .search_support import note
from .test_mcp_conversations import revoke
from .test_memory_service import Connection
from .test_messaging_memory import items, mirror_now
from .test_pages import create as create_page
from .test_pages import write as write_page
from .test_whiteboards import create as create_board
from .test_whiteboards import put_scene, rectangle

BEFORE_RECENT_CHANGES = "1a8e679fd821"


async def test_recent_changes_completes_when_concurrent_calls_fill_the_pool(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    call_count = 15
    all_authorized = asyncio.Event()
    release = asyncio.Event()
    authorized = 0
    start = tools.start

    async def pause_after_start(call: Call) -> None:
        nonlocal authorized
        await start(call)
        authorized += 1
        if authorized == call_count:
            all_authorized.set()
        await release.wait()

    monkeypatch.setattr(tools, "start", pause_after_start)
    _, credential = await api.token(world.editor)
    async with (
        connect(credential["token"]) as client,
        asyncio.timeout(10),
        asyncio.TaskGroup() as group,
    ):
        calls = [
            group.create_task(
                ok(
                    client,
                    "recent_changes",
                    since=datetime.now(UTC).isoformat(),
                    project_id=world.general,
                )
            )
            for _ in range(call_count)
        ]
        await all_authorized.wait()
        release.set()

    assert all(task.result().data["checkpoint"] for task in calls)


@pytest.mark.parametrize("revoke_token", [True, False], ids=["credential", "content"])
async def test_recent_changes_rechecks_access_after_reading_the_snapshot(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, revoke_token: bool
) -> None:
    since = datetime.now(UTC)
    title = "A title whose access changes"
    page = Page(
        title=title,
        workspace_id=uuid.UUID(world.acme),
        project_id=uuid.UUID(world.general),
        kind=PageKind.DOC,
        level_rank=0,
    )
    db.add(page)
    await db.commit()
    _, credential = await api.token(world.editor)
    read = tools._read_recent_changes

    async def change_access(call: Call, args: RecentChanges) -> Outcome:
        outcome = await read(call, args)
        assert outcome.data["changes"][0]["title"] == title
        if revoke_token:
            await revoke(credential["id"])
        else:
            page.level_rank = 30
            await db.commit()
        return outcome

    monkeypatch.setattr(tools, "_read_recent_changes", change_access)
    async with connect(credential["token"]) as client:
        result = await call(
            client, "recent_changes", since=since.isoformat(), project_id=world.general
        )

    assert result.error["code"] == ("auth.token_revoked" if revoke_token else "project.not_found")
    assert title not in result.dump()


@pytest.mark.parametrize("lookahead", [False, True], ids=["returned-row", "more"])
async def test_recent_changes_rechecks_access_gained_for_the_snapshot(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, lookahead: bool
) -> None:
    since = datetime.now(UTC).isoformat()
    title = "Private synthetic page"
    db.add(
        Page(
            title=title,
            workspace_id=uuid.UUID(world.acme),
            project_id=uuid.UUID(world.secret),
            kind=PageKind.DOC,
            level_rank=0,
        )
    )
    await db.commit()
    if lookahead:
        db.add(
            Page(
                title="Public synthetic page",
                workspace_id=uuid.UUID(world.acme),
                project_id=uuid.UUID(world.general),
                kind=PageKind.DOC,
                level_rank=0,
            )
        )
        await db.commit()

    _, credential = await api.token(world.editor)
    members_url = f"/projects/{world.secret}/members"
    start = tools.start
    read = tools._read_recent_changes

    async def grant_after_start(call: Call) -> None:
        await start(call)
        granted = await world.owner.client.post(members_url, json={"user_id": str(world.editor.id)})
        assert granted.status_code == 201, granted.text

    async def revoke_after_read(call: Call, args: RecentChanges) -> Outcome:
        outcome = await read(call, args)
        [change] = outcome.data["changes"]
        assert change["title"] == ("Public synthetic page" if lookahead else title)
        assert outcome.data["more"] is lookahead
        revoked = await world.owner.client.delete(f"{members_url}/{world.editor.id}")
        assert revoked.status_code == 204, revoked.text
        return outcome

    monkeypatch.setattr(tools, "start", grant_after_start)
    monkeypatch.setattr(tools, "_read_recent_changes", revoke_after_read)
    async with connect(credential["token"]) as client:
        result = await call(client, "recent_changes", since=since, kinds=["doc"], limit=1)

    assert result.error["code"] == "project.not_found"
    assert title not in result.dump()
    assert "more" not in result.data


def _compact_text(result: Result) -> dict:
    _, payload = result.text.split("\n```json\n", 1)
    return json.loads(payload.removesuffix("\n```"))


def _compact_size(result: Result) -> int:
    """What the client receives, serialized: the result is sent as text only."""
    assert result.raw.structured_content is None
    return result.wire_size


async def test_recent_changes_compact_response_fits_client_budget(
    api: Api, world: World, db: AsyncSession
) -> None:
    since = datetime.now(UTC)
    for index in range(101):
        db.add(
            Page(
                id=uuid.UUID(int=index + 1),
                workspace_id=uuid.UUID(world.acme),
                project_id=uuid.UUID(world.general),
                kind=PageKind.DOC,
                level_rank=10,
                title=f"Release planning item {index:03d}",
                updated_by_id=world.editor.id if index < 100 else None,
                updated_level_rank=10,
            )
        )
    await db.commit()
    _, credential = await api.token(world.editor)
    options = {"since": since.isoformat(), "project_id": world.general, "limit": 100}
    async with connect(credential["token"], structured=False) as client:
        compact = await ok(client, "recent_changes", **options)
    async with connect(credential["token"]) as client:
        detailed = await ok(client, "recent_changes", **options, compact=False)
        last = await ok(
            client, "recent_changes", **options, compact=False, cursor=detailed.data["next_cursor"]
        )

    assert _compact_size(compact) < 14_000
    text = _compact_text(compact)
    assert text["columns"] == [
        "id",
        "kind",
        "title",
        "updated_at",
        "change",
        "workspace",
        "project",
        "by",
    ]
    assert text["people"] == [{"name": "Editor", "agent": False, "client": None}]
    assert text["places"] == {
        "workspaces": [[world.acme, "Acme"]],
        "projects": [[world.general, "General"]],
    }
    rows = text["changes"]
    assert rows
    assert [row[0] for row in rows] == [
        entry["id"] for entry in detailed.data["changes"][: len(rows)]
    ]
    assert rows[0][1:] == [
        "doc",
        "Release planning item 100",
        detailed.data["changes"][0]["at"],
        "created",
        0,
        0,
        None,
    ]
    assert rows[1][4] == "created"
    assert all(row[-1] == 0 for row in rows[1:])
    assert detailed.data["more"] is True
    assert "uri" in detailed.data["changes"][0]
    assert compact.text.startswith(content.UNTRUSTED_PREFACE)
    assert len(last.data["changes"]) == 1
    assert last.data["changes"][0]["title"] == "Release planning item 000"
    assert last.data["more"] is False


async def test_recent_changes_budgets_escaped_names_titles_and_cursor(
    api: Api, world: World, db: AsyncSession
) -> None:
    count = 14
    since = datetime.now(UTC).replace(microsecond=1) - timedelta(seconds=1)
    workspace_id, project_id = uuid.UUID(world.acme), uuid.UUID(world.general)
    workspace = await db.get(Workspace, workspace_id)
    project = await db.get(Project, project_id)
    assert workspace is not None
    assert project is not None
    workspace.name = project.name = '"' * 120
    pages = [
        Page(
            id=uuid.UUID(int=count - index),
            workspace_id=workspace_id,
            project_id=project_id,
            kind=PageKind.DOC,
            level_rank=10,
            title='"' * length,
            updated_by_agent={
                "agent": "mcp",
                "user_id": str(world.editor.id),
                "client_name": f'Client "{index}"',
                "level_rank": 10,
            },
            created_at=since,
        )
        for index, length in enumerate([255] * (count - 2) + [121, 255])
    ]
    db.add_all(reversed(pages))
    await db.commit()

    _, credential = await api.token(world.editor)
    options = {
        "since": since.isoformat(),
        "project_id": world.general,
        "limit": count - 1,
        "compact": True,
    }
    async with connect(credential["token"], structured=False) as client:
        first = await ok(client, "recent_changes", **options)
        assert _compact_size(first) <= 14_000
        payload = _compact_text(first)
        assert 0 < len(payload["changes"]) < options["limit"]
        assert payload["more"] is True
        cursor = payload["next_cursor"]
        assert cursor.split("|")[1] == payload["changes"][-1][0]
        last = await ok(client, "recent_changes", **options, cursor=cursor)

    assert _compact_size(last) <= 14_000
    rest = _compact_text(last)
    for batch in (payload, rest):
        assert [row[-1] for row in batch["changes"]] == list(range(len(batch["people"])))
        for row, person in zip(batch["changes"], batch["people"], strict=True):
            index = count - uuid.UUID(row[0]).int
            assert person == {"name": "Editor", "agent": True, "client": f'Client "{index}"'}
    assert rest["more"] is False
    assert "next_cursor" not in rest
    assert [row[0] for row in payload["changes"] + rest["changes"]] == [
        str(page.id) for page in pages
    ]


async def test_recent_changes_drains_truncated_pages_with_tied_timestamps(
    api: Api, world: World, db: AsyncSession
) -> None:
    since = datetime.now(UTC)
    at = since + timedelta(seconds=1)
    ids = [uuid.uuid4() for _ in range(50)]
    title = '"release" \\' + "x" * 244
    db.add_all(
        Page(
            id=page_id,
            workspace_id=uuid.UUID(world.acme),
            project_id=uuid.UUID(world.general),
            kind=PageKind.DOC,
            level_rank=10,
            title=title,
            created_at=since,
            updated_at=at,
        )
        for page_id in ids
    )
    await db.commit()
    await db.execute(text("UPDATE pages SET change_at = :at"), {"at": at})
    await db.commit()

    _, credential = await api.token(world.editor)
    options = {"since": since.isoformat(), "project_id": world.general, "limit": 100}
    seen: list[str] = []
    cursor = None
    async with connect(credential["token"], structured=False) as client:
        while True:
            result = await ok(client, "recent_changes", **options, cursor=cursor)
            assert _compact_size(result) < 14_000
            payload = _compact_text(result)
            rows = payload["changes"]
            assert rows
            assert all(row[2] == title for row in rows)
            if not seen:
                assert len(rows) < 50
            seen.extend(row[0] for row in rows)
            assert len(seen) == len(set(seen)) <= 50
            if not payload["more"]:
                assert "next_cursor" not in payload
                break
            assert "same starting point and filters" in result.text
            assert "checkpoint" not in payload
            cursor = payload["next_cursor"]

        invalid = await call(client, "recent_changes", **options, cursor="invalid")

    assert seen == [str(page_id) for page_id in sorted(ids, reverse=True)]
    assert invalid.error["code"] == "request.invalid"


async def test_recent_changes_filters_before_limiting_and_respects_scope(
    api: Api, world: World, db: AsyncSession
) -> None:
    since = "2000-01-01T00:00:00+00:00"
    source = await note(db, world.owner, world.general, "Visible note", level_rank=0)
    _, owner_token = await api.token(world.owner)
    async with connect(owner_token["token"]) as client:
        page = await ok(client, "create_page", project_id=world.general, title="Visible page")
        board = await ok(
            client, "create_whiteboard", project_id=world.general, title="Visible board"
        )
        await ok(
            client,
            "create_whiteboard",
            project_id=world.general,
            title="Secret board",
            level_rank=30,
        )
    database = await create_database(world.owner, world.general)
    row = await create_row(world.owner, database)
    await create_row(world.owner, database, "Newer row")
    await note(db, world.owner, world.secret, "Hidden project note", level_rank=0)

    _, credential = await api.token(world.editor, project_ids=[world.general])
    async with connect(credential["token"]) as client:
        latest = await ok(client, "recent_changes", since=since, limit=1)
        options = {"since": since, "kinds": ["doc", "source"], "limit": 1, "compact": True}
        filtered = await ok(client, "recent_changes", **options)
        continued = await ok(
            client, "recent_changes", **options, cursor=filtered.data["next_cursor"]
        )
        boards = await ok(client, "recent_changes", since=since, kinds=["whiteboard"], compact=True)
        rows = await ok(client, "recent_changes", since=since, kinds=["row"])
        empty = await ok(client, "recent_changes", since=since, kinds=[])
        invalid = await call(client, "recent_changes", since=since, kinds=["unknown"])

    assert latest.data["changes"][0]["kind"] == "row"
    assert [entry[:2] for entry in filtered.data["changes"]] == [
        [page.data["page"]["id"], "doc"],
    ]
    assert filtered.data["more"] is True
    assert [entry[:2] for entry in continued.data["changes"]] == [
        [str(source.id), "source"],
    ]
    assert continued.data["more"] is False
    assert [entry[:2] for entry in boards.data["changes"]] == [
        [board.data["whiteboard"]["id"], "whiteboard"]
    ]
    assert boards.data["more"] is False
    [writer] = boards.data["people"]
    assert writer["name"] == "Olivia Owner"
    assert writer["agent"] is True
    assert writer["client"].startswith("mcp")
    assert boards.data["changes"][0][-1] == 0
    assert "Secret board" not in boards.dump()
    assert "Hidden project note" not in continued.dump()
    assert [entry["kind"] for entry in rows.data["changes"]] == ["row", "row"]
    assert rows.data["changes"][-1]["id"] == row["id"]
    assert empty.data["changes"] == []
    assert empty.data["more"] is False
    assert empty.data["checkpoint"]
    assert invalid.error["code"] == "request.invalid"


async def test_manual_writer_hidden_after_lowering(api: Api, world: World) -> None:
    since = datetime.now(UTC).isoformat()
    page = await create_page(world.editor, world.general, "Original", level_rank=0)
    page_id = page["id"]
    raised = await world.owner.client.put(f"/pages/{page_id}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text
    renamed = await world.owner.client.patch(f"/pages/{page_id}", json={"title": "Released"})
    assert renamed.status_code == 200, renamed.text
    lowered = await world.owner.client.put(
        f"/pages/{page_id}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    options = {"since": since, "project_id": world.general, "kinds": ["doc"]}
    for actor, expected in ((world.owner, "Olivia Owner"), (world.viewer, None)):
        _, credential = await api.token(actor)
        async with connect(credential["token"]) as client:
            result = await ok(client, "recent_changes", **options)
        [row] = result.data["changes"]
        assert (row["id"], row["title"], row["by"]) == (
            page_id,
            "Released",
            {"name": expected, "agent": False, "client": None},
        )
        if expected is None:
            assert "Olivia Owner" not in result.dump()


async def test_fact_change_credits_the_last_editor(api: Api, world: World) -> None:
    since = datetime.now(UTC).isoformat()
    pat, credential = await api.token(world.editor)
    async with connect(credential["token"]) as client:
        created = await ok(client, "add_fact", project_id=world.general, text="Announcement")
        agent_fact = created.data["item"]["id"]
        human = await world.owner.client.post(
            "/memory/items", json={"kind": "fact", "project_id": world.general, "body": "Schedule"}
        )
        assert human.status_code == 201, human.text
        human_fact = human.json()["id"]
        verified = await world.owner.client.put(
            f"/memory/items/{agent_fact}/verified", json={"verified": True}
        )
        assert verified.status_code == 200, verified.text
        edited = await pat.patch(f"/memory/items/{human_fact}", json={"body": "Revised schedule"})
        assert edited.status_code == 200, edited.text
        options = {"since": since, "project_id": world.general, "kinds": ["fact"]}
        full = await ok(client, "recent_changes", compact=False, **options)
        compact = await ok(client, "recent_changes", compact=True, **options)

    expected = {
        agent_fact: {"name": "Olivia Owner", "agent": False, "client": None},
        human_fact: {"name": "Editor", "agent": True, "client": None},
    }
    assert {row["id"]: row["by"] for row in full.data["changes"]} == expected
    assert " by Olivia Owner" in full.text
    assert " by Editor (agent)" in full.text
    payload = _compact_text(compact)
    assert {row[0]: payload["people"][row[-1]] for row in payload["changes"]} == expected


async def test_browser_edits_replace_board_and_row_agents(api: Api, world: World) -> None:
    since = datetime.now(UTC).isoformat()
    database = await create_database(world.owner, world.general)
    prop = await add_property(world.owner, database, "Points", "number")
    _, credential = await api.token(world.editor)
    async with connect(credential["token"]) as client:
        created = await ok(client, "create_whiteboard", project_id=world.general, title="Design")
        board_id = created.data["whiteboard"]["id"]
        added = await ok(
            client, "create_rows", database_id=database["id"], rows=[{"title": "Task"}]
        )
        [row] = added.data["rows"]
        await ok(client, "update_page", id=row["id"], base_version=0, markdown="Description")
        options = {"since": since, "kinds": ["row", "whiteboard"], "project_id": world.general}
        before = await ok(client, "recent_changes", **options)
        assert all(
            change["by"]["agent"] and change["by"]["name"] == "Editor"
            for change in before.data["changes"]
        )
        renamed = await world.owner.client.patch(
            f"/whiteboards/{board_id}", json={"title": "Revised design"}
        )
        assert renamed.status_code == 200, renamed.text
        await update_row(world.owner, row, {prop["id"]: 3})
        after = await ok(client, "recent_changes", **options)
        assert {change["id"] for change in after.data["changes"]} == {board_id, row["id"]}
        assert all(
            change["by"] == {"name": "Olivia Owner", "agent": False, "client": None}
            for change in after.data["changes"]
        )
        await ok(client, "update_row", row_id=row["id"], values={"Points": 4})
        again = await ok(client, "recent_changes", **options)
        assert again.data["changes"][0]["id"] == row["id"]
        assert again.data["changes"][0]["by"]["agent"] is True


async def test_token_edits_stamp_the_token_and_each_objects_level(
    api: Api, world: World, db: AsyncSession
) -> None:
    pat, credential = await api.token(world.owner, name="Publishing script")
    actor = replace(world.owner, client=pat)
    page = await create_page(world.owner, world.general, "Outline")
    board = await create_board(world.owner, world.general)
    database = await create_database(world.owner, world.general, level_rank=0)
    prop = await add_property(world.owner, database, "Points", "number")
    rows = [await create_row(world.owner, database, level_rank=rank) for rank in (0, 30)]
    options = {"since": datetime.now(UTC).isoformat(), "project_id": world.general}
    by = {"name": "Olivia Owner", "agent": True, "client": "Publishing script"}
    async with connect(credential["token"]) as client:
        await write_page(actor, page, "Revised outline")
        renamed = await pat.patch(f"/whiteboards/{board['id']}", json={"title": "Design"})
        assert renamed.status_code == 200, renamed.text
        await update_row(actor, rows[0], {prop["id"]: 1})
        result = await ok(client, "recent_changes", **options)
        assert {entry["id"]: entry["by"] for entry in result.data["changes"]} == {
            obj["id"]: by for obj in (page, board, rows[0])
        }

        scene = await put_scene(actor, board, [rectangle("r")])
        assert scene.status_code == 200, scene.text
        bulk = await pat.post(
            f"/databases/{database['id']}/rows/bulk-update",
            json={"row_ids": [r["id"] for r in rows], "values": {prop["id"]: 2}},
        )
        assert bulk.status_code == 200, bulk.text
        result = await ok(client, "recent_changes", checkpoint=result.data["checkpoint"])
        assert {entry["id"]: entry["by"] for entry in result.data["changes"]} == {
            obj["id"]: by for obj in (board, *rows)
        }
    for row, rank in zip(rows, (0, 30), strict=True):
        level, writer = (
            await db.execute(
                select(Page.updated_level_rank, Page.updated_by_agent).where(
                    Page.id == uuid.UUID(row["id"])
                )
            )
        ).one()
        assert level == writer["level_rank"] == rank
        assert writer["token_id"] == credential["id"]


async def test_system_rewrites_publish_without_a_writer(
    api: Api, world: World, db: AsyncSession
) -> None:
    pat, credential = await api.token(world.owner)
    actor = replace(world.owner, client=pat)
    page = await create_page(actor, world.general, "Document")
    board = await create_board(actor, world.general)
    since = datetime.now(UTC).isoformat()
    for model, service, obj, snapshot in (
        (Page, pages, page, None),
        (Whiteboard, boards, board, {"elements": [], "files": {}}),
    ):
        obj_id = uuid.UUID(obj["id"])
        await service.store_content(
            db,
            obj_id,
            state=document.load(None).get_update(),
            text="",
            snapshot=snapshot,
            editor_id=None,
        )
        assert (
            await db.execute(
                select(model.updated_by_id, model.updated_level_rank, model.updated_by_agent).where(
                    model.id == obj_id
                )
            )
        ).one() == (None, None, None)
    await db.commit()
    async with connect(credential["token"]) as client:
        result = await ok(client, "recent_changes", since=since, project_id=world.general)
    assert {row["id"]: row["by"] for row in result.data["changes"]} == {
        obj["id"]: {"name": None, "agent": False, "client": None} for obj in (page, board)
    }


async def test_legacy_fact_verification_does_not_credit_creation(
    api: Api, world: World, db: AsyncSession
) -> None:
    fact = await memory.create_fact(
        db, world.editor.principal, body="Minutes", project_id=uuid.UUID(world.general)
    )
    await db.commit()
    _, credential = await api.token(world.owner)
    async with connect(credential["token"]) as client:
        options = {"kinds": ["fact"], "project_id": world.general}
        result = await ok(client, "recent_changes", since=fact.created_at.isoformat(), **options)
        assert result.data["changes"][0]["by"]["name"] == "Editor"
        await memory.set_verified(db, world.owner.principal, fact.id, True)
        fact.updated_by_user_id = fact.updated_by_is_agent = None
        await db.commit()
        changed = await ok(
            client, "recent_changes", checkpoint=result.data["checkpoint"], **options
        )
    [entry] = changed.data["changes"]
    assert entry["id"] == str(fact.id)
    assert entry["by"] == {"name": None, "agent": False, "client": None}


async def test_evidence_changes_credit_the_editor_on_the_fact(
    api: Api, world: World, db: AsyncSession
) -> None:
    source = await note(db, world.owner, world.general, "Agenda", "Draft")
    fact = await memory.create_fact(
        db, world.owner.principal, evidence_ids=[source.id], body="Minutes"
    )
    await db.commit()
    pat, credential = await api.token(world.editor)
    since = datetime.now(UTC).isoformat()
    response = await pat.patch(f"/memory/items/{source.id}", json={"body": "Final"})
    assert response.status_code == 200, response.text
    await db.refresh(fact)
    assert fact.evidence_changed
    async with connect(credential["token"]) as client:
        result = await ok(client, "recent_changes", since=since, project_id=world.general)
    assert {row["id"]: row["by"] for row in result.data["changes"]} == {
        str(obj.id): {"name": "Editor", "agent": True, "client": None} for obj in (source, fact)
    }


async def test_reimport_credits_the_client_that_changed_evidence(
    api: Api, world: World, db: AsyncSession
) -> None:
    options = {
        "connection_id": uuid.uuid4(),
        "project_id": uuid.UUID(world.general),
        "level_rank": 0,
        "source_type": "import",
    }
    source = SourceItem(external_id="agenda", body="Draft")
    created = await memory.upsert_source_item(db, item=source, **options)
    fact = await memory.create_fact(
        db, world.owner.principal, evidence_ids=[created.item.id], body="Minutes"
    )
    await db.commit()
    _, credential = await api.token(world.editor)
    since = datetime.now(UTC).isoformat()
    await memory.upsert_source_item(
        db,
        item=source.model_copy(update={"body": "Final"}),
        provenance=Provenance(world.editor.id, uuid.UUID(credential["id"]), "Importer"),
        **options,
    )
    await db.commit()
    async with connect(credential["token"]) as client:
        result = await ok(client, "recent_changes", since=since, project_id=world.general)
    assert {row["id"]: row["by"] for row in result.data["changes"]} == {
        str(obj.id): {"name": "Editor", "agent": True, "client": "Importer"}
        for obj in (created.item, fact)
    }


async def test_audience_changes_replace_the_writer_on_sources_and_facts(
    api: Api, world: World, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Planning", level_rank=0)
    await post(world.editor, channel, "Agenda")
    await mirror_now(channel)
    source = (await items(db, channel))["day"]
    fact = await memory.create_fact(
        db, world.owner.principal, evidence_ids=[source.id], body="Minutes"
    )
    await db.commit()
    _, credential = await api.token(world.editor, include_conversations=True)
    since = datetime.now(UTC).isoformat()
    closed = await world.editor.client.patch(
        f"/conversations/{channel['id']}", json={"is_private": True}
    )
    assert closed.status_code == 200, closed.text
    async with connect(credential["token"]) as client:
        result = await ok(client, "recent_changes", since=since, project_id=world.general)
        assert {row["id"]: row["by"] for row in result.data["changes"]} == {
            str(obj.id): {"name": "Editor", "agent": False, "client": None}
            for obj in (source, fact)
        }
        await db.refresh(source)
        assert await memory.set_audience(db, [source.id], None) == 2
        await db.commit()
        cleared = await ok(client, "recent_changes", checkpoint=result.data["checkpoint"])
    assert {row["id"]: row["by"] for row in cleared.data["changes"]} == {
        str(obj.id): {"name": None, "agent": False, "client": None} for obj in (source, fact)
    }


async def test_recent_changes_names_writers_in_each_workspace(
    api: Api, world: World, db: AsyncSession
) -> None:
    since = datetime.now(UTC).isoformat()
    visible = await note(db, world.outsider, world.other_general, "Visible writer", level_rank=0)
    hidden = MemoryItem(
        kind=MemoryKind.SOURCE,
        source_type="ingest",
        item_type="note",
        content_hash="",
        title="Former member",
        workspace_id=uuid.UUID(world.acme),
        project_id=uuid.UUID(world.general),
        level_rank=0,
        created_by_user_id=world.outsider.id,
        created_by_token_id=uuid.uuid4(),
        client_name="Import client",
    )
    fields = {
        "workspace_id": uuid.UUID(world.acme),
        "project_id": uuid.UUID(world.general),
        "kind": PageKind.DOC,
        "level_rank": 0,
        "updated_by_id": world.editor.id,
    }
    manual = Page(title="Manual edit", updated_level_rank=0, **fields)
    legacy = Page(title="Legacy edit", **fields)
    legacy_board = Whiteboard(
        title="Legacy board", **{k: v for k, v in fields.items() if k != "kind"}
    )
    writer = {"agent": "mcp", "user_id": str(world.admin.id), "client_name": "Page client"}
    agent = Page(title="Agent edit", updated_by_agent={**writer, "level_rank": 0}, **fields)
    restricted = Page(
        title="Lowered level", updated_by_agent={**writer, "level_rank": 30}, **fields
    )
    db.add_all([hidden, manual, legacy, legacy_board, agent, restricted])
    await db.commit()

    _, credential = await api.token(world.editor)
    async with connect(credential["token"]) as client:
        detailed = await ok(client, "recent_changes", since=since, compact=False)
        compact = await ok(client, "recent_changes", since=since, compact=True)

    unknown = {"name": None, "agent": False, "client": None}
    expected = {
        str(visible.id): {"name": "Outsider", "agent": False, "client": None},
        str(hidden.id): {"name": None, "agent": True, "client": "Import client"},
        str(manual.id): {"name": "Editor", "agent": False, "client": None},
        str(agent.id): {"name": "Admin", "agent": True, "client": "Page client"},
        str(restricted.id): unknown,
        str(legacy.id): unknown,
        str(legacy_board.id): unknown,
    }
    assert {row["id"]: row["by"] for row in detailed.data["changes"]} == expected
    assert {
        row[0]: compact.data["people"][row[-1]] if row[-1] is not None else unknown
        for row in compact.data["changes"]
    } == expected
    assert " by Editor" in detailed.text
    assert " by Admin (agent)" in detailed.text
    assert " by Import client (agent)" in detailed.text


@pytest.mark.parametrize(
    ("model", "kind", "source_fields"),
    [
        (Whiteboard, "whiteboard", {}),
        (Page, "doc", {"kind": PageKind.DOC}),
        (
            MemoryItem,
            "source",
            {
                "kind": MemoryKind.SOURCE,
                "source_type": "manual",
                "item_type": "note",
                "content_hash": "",
            },
        ),
    ],
)
async def test_recent_changes_watermark_seeks_the_requested_scope(
    world: World, db: AsyncSession, model, kind: str, source_fields: dict
) -> None:
    workspace_id, project_id = uuid.UUID(world.acme), uuid.UUID(world.general)
    fields = {"workspace_id": workspace_id, "project_id": project_id, "level_rank": 0}
    db.add_all([model(title=f"Entry {index}", **fields, **source_fields) for index in range(1000)])
    await db.commit()
    last_in_project = await db.scalar(select(func.max(model.change_seq)))
    db.add(model(title="Above clearance", **(fields | {"level_rank": 30}), **source_fields))
    other_fields = {
        "workspace_id": uuid.UUID(world.other),
        "project_id": uuid.UUID(world.other_general),
        "level_rank": 0,
    }
    db.add_all(
        [
            model(title=f"Other entry {index}", **other_fields, **source_fields)
            for index in range(2000)
        ]
    )
    await db.commit()
    last_overall = await db.scalar(select(func.max(model.change_seq)))
    await db.execute(text(f"ANALYZE {model.__tablename__}"))
    await db.commit()

    queries = []

    def capture(_conn, _cursor, statement, parameters, _context, _executemany):
        if "greatest(" in statement:
            queries.append((statement, parameters))

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        result = await recent_changes(
            Call(db, world.editor.principal, None, "recent_changes"),
            RecentChanges(
                since=datetime.now(UTC),
                workspace_id=workspace_id,
                project_id=project_id,
                kinds=[kind],
            ),
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)

    assert result.data["changes"] == []
    assert int(crypto.decrypt(result.data["checkpoint"]).rsplit(":", 1)[1]) == last_in_project
    everywhere = await recent_changes(
        Call(db, world.editor.principal, None, "recent_changes"),
        RecentChanges(since=datetime.now(UTC), kinds=[kind]),
    )
    assert int(crypto.decrypt(everywhere.data["checkpoint"]).rsplit(":", 1)[1]) == last_overall

    [(statement, parameters)] = queries
    conn = await db.connection()
    explained = await conn.exec_driver_sql(
        f"EXPLAIN (ANALYZE, FORMAT JSON) {statement}", parameters
    )

    def nodes(plan: dict) -> list[dict]:
        return [plan, *(node for child in plan.get("Plans", []) for node in nodes(child))]

    plan = nodes(explained.scalar_one()[0]["Plan"])
    # Access checks may read the same table again; the feed's own scan is the index seek.
    index = f"ix_{model.__tablename__}_project_id_change_seq"
    [seek] = [node for node in plan if node.get("Index Name") == index]
    assert seek.get("Relation Name") == model.__tablename__, plan
    assert seek.get("Scan Direction") == "Backward", plan
    assert "project_id =" in seek["Index Cond"], plan
    assert "change_seq >" in seek["Index Cond"], plan
    assert "level_rank" in seek["Filter"], plan
    assert seek["Rows Removed by Filter"] == 1, plan


async def test_recent_changes_checkpoint_catches_late_commits_across_pages(
    api: Api, world: World, db: AsyncSession
) -> None:
    since = await db.scalar(select(func.now()))
    workspace_id, project_id = uuid.UUID(world.acme), uuid.UUID(world.general)
    fields = {"workspace_id": workspace_id, "project_id": project_id, "level_rank": 0}
    original = Page(kind=PageKind.DOC, title="Original", **fields)
    db.add(original)
    await db.commit()

    writer_started = await db.scalar(select(func.now()))
    original.title = "Edited by late writer"
    original.updated_at = writer_started
    late_note = await memory.create_note(
        db, world.editor.principal, project_id=project_id, title="Late note", body="Note"
    )
    late_board = Whiteboard(title="Late board", **fields)
    db.add(late_board)
    await db.flush()

    async with SessionLocal() as other:
        settled = Page(kind=PageKind.DOC, title="Earlier commit", **fields)
        other.add(settled)
        await other.commit()
        polled_at = await other.scalar(select(func.clock_timestamp()))

    _, credential = await api.token(world.editor)
    async with connect(credential["token"]) as client:
        options = {"project_id": world.general, "kinds": ["doc", "source", "whiteboard"]}
        since_options = {"since": since.isoformat(), "limit": 1, **options}
        first = await asyncio.wait_for(ok(client, "recent_changes", **since_options), timeout=5)
        assert first.data["changes"][0]["id"] == str(settled.id)
        assert "checkpoint" not in first.data

        await db.commit()
        assert all(entry.updated_at < polled_at for entry in (original, late_note, late_board))
        last = await ok(client, "recent_changes", **since_options, cursor=first.data["next_cursor"])
        assert last.data["changes"] == []
        assert last.data["more"] is False

        resumed = await ok(client, "recent_changes", checkpoint=last.data["checkpoint"], **options)
        assert {entry["id"]: entry["change"] for entry in resumed.data["changes"]} == {
            str(original.id): "updated",
            str(late_note.id): "created",
            str(late_board.id): "created",
        }
        empty = await ok(client, "recent_changes", checkpoint=resumed.data["checkpoint"], **options)
        assert empty.data["changes"] == []
        invalid = await call(client, "recent_changes", checkpoint="invalid", **options)
        assert invalid.error["code"] == "request.invalid"


async def test_recent_changes_checkpoints_recover_a_batch_stamped_before_since(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, credential = await api.token(world.editor)
    fields = {
        "workspace_id": uuid.UUID(world.acme),
        "project_id": uuid.UUID(world.general),
        "kind": PageKind.DOC,
        "level_rank": 0,
    }
    async with connect(credential["token"]) as client:
        options = {"project_id": world.general, "kinds": ["doc"]}
        initial = await ok(client, "recent_changes", since=datetime.now(UTC).isoformat(), **options)
        first, second = Page(title="First", **fields), Page(title="Second", **fields)
        db.add(first)
        await db.flush()
        # Fire the first deferred trigger, then keep its batch open through the polls.
        await db.execute(text("SET CONSTRAINTS stamp_recent_change IMMEDIATE"))
        await db.execute(text("SET CONSTRAINTS stamp_recent_change DEFERRED"))
        await db.refresh(first)
        db.add(second)
        await db.flush()
        cutoff = await db.scalar(select(func.clock_timestamp()))
        assert first.change_at < cutoff
        polls = [
            await asyncio.wait_for(ok(client, "recent_changes", **start, **options), timeout=5)
            for start in (
                {"since": cutoff.isoformat()},
                {"checkpoint": initial.data["checkpoint"]},
            )
        ]
        assert all(poll.data["changes"] == [] and not poll.data["more"] for poll in polls)
        # Advance the snapshot's upper bound with an independent commit before
        # polling again from the session that still holds the batch open.
        await api.token(world.editor)
        local = await recent_changes(
            Call(db, world.editor.principal, None, "recent_changes"),
            RecentChanges(since=cutoff, project_id=uuid.UUID(world.general), kinds=["doc"]),
        )
        assert local.data["changes"] == []
        await db.commit()
        await db.refresh(second)
        assert second.change_xid == first.change_xid
        assert first.change_xid is not None
        assert second.change_at == first.change_at < cutoff
        for checkpoint in [*(poll.data["checkpoint"] for poll in polls), local.data["checkpoint"]]:
            resumed = await ok(client, "recent_changes", checkpoint=checkpoint, **options)
            assert {row["id"]: row["change"] for row in resumed.data["changes"]} == {
                str(first.id): "created",
                str(second.id): "created",
            }
            repeated = await ok(
                client, "recent_changes", checkpoint=resumed.data["checkpoint"], **options
            )
            assert repeated.data["changes"] == []


async def test_recent_changes_initial_poll_includes_a_batch_committed_after_since(
    world: World, db: AsyncSession
) -> None:
    assert await db.scalar(text("SHOW track_commit_timestamp")) == "on"
    fields = {
        "workspace_id": uuid.UUID(world.acme),
        "project_id": uuid.UUID(world.general),
        "kind": PageKind.DOC,
        "level_rank": 0,
    }
    older = Page(title="Committed before cutoff", **fields)
    db.add(older)
    await db.commit()

    first = Page(title="Published before cutoff", **fields)
    db.add(first)
    await db.flush()
    await db.execute(text("SET CONSTRAINTS stamp_recent_change IMMEDIATE"))
    await db.execute(text("SET CONSTRAINTS stamp_recent_change DEFERRED"))
    cutoff = await db.scalar(select(func.clock_timestamp()))
    second = Page(title="Published after cutoff", **fields)
    db.add(second)
    await db.commit()
    await db.refresh(first)
    await db.refresh(second)
    assert first.change_at == second.change_at < cutoff

    call = Call(db, world.editor.principal, None, "recent_changes")
    options = {"project_id": fields["project_id"], "kinds": ["doc"]}
    initial = await recent_changes(call, RecentChanges(since=cutoff, **options))
    assert {row["id"]: row["change"] for row in initial.data["changes"]} == {
        first.id: "created",
        second.id: "created",
    }
    resumed = await recent_changes(
        call, RecentChanges(checkpoint=initial.data["checkpoint"], **options)
    )
    assert resumed.data["changes"] == []


async def test_recent_changes_checkpoint_recovers_own_insert_after_savepoint_rollback(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, credential = await api.token(world.editor)
    project_id = uuid.UUID(world.general)
    await db.execute(
        text("SET CONSTRAINTS stamp_recent_change, stamp_recent_change_update IMMEDIATE")
    )
    since = await db.scalar(select(func.clock_timestamp()))
    page = Page(
        title="Original title",
        workspace_id=uuid.UUID(world.acme),
        project_id=project_id,
        kind=PageKind.DOC,
        level_rank=0,
    )
    db.add(page)
    await db.flush()
    await db.refresh(page)
    original_position = page.change_seq
    page_id = page.id

    savepoint = await db.begin_nested()
    page.title = "Temporary title"
    page.updated_at = await db.scalar(select(func.clock_timestamp()))
    await db.flush()
    await db.refresh(page)
    assert page.change_seq > original_position

    poll = await recent_changes(
        Call(db, world.editor.principal, None, "recent_changes"),
        RecentChanges(since=since, project_id=project_id, kinds=["doc"]),
    )
    assert poll.data["changes"] == []
    await savepoint.rollback()
    await db.commit()
    await db.refresh(page)
    assert page.change_seq == original_position

    async with connect(credential["token"]) as client:
        resumed = await ok(
            client,
            "recent_changes",
            checkpoint=poll.data["checkpoint"],
            project_id=world.general,
            kinds=["doc"],
        )
    assert [(row["id"], row["title"], row["change"]) for row in resumed.data["changes"]] == [
        (str(page_id), "Original title", "created"),
    ]


async def test_recent_changes_reads_the_committed_title_during_a_savepoint(
    world: World, db: AsyncSession
) -> None:
    since = datetime.now(UTC)
    project_id = uuid.UUID(world.general)
    page = Page(
        title="Committed title",
        workspace_id=uuid.UUID(world.acme),
        project_id=project_id,
        kind=PageKind.DOC,
        level_rank=0,
    )
    db.add(page)
    await db.commit()
    await db.refresh(page)
    committed_position = page.change_seq
    page_id = page.id

    call = Call(db, world.editor.principal, None, "recent_changes")
    options = {"project_id": project_id, "kinds": ["doc"]}
    savepoint = await db.begin_nested()
    page.title = "Temporary title"
    page.updated_at = await db.scalar(select(func.clock_timestamp()))
    await db.flush()
    assert page.change_seq == committed_position

    poll = await recent_changes(call, RecentChanges(since=since, **options))
    assert [(row["id"], row["title"]) for row in poll.data["changes"]] == [
        (page_id, "Committed title"),
    ]
    assert (Page, (page_id,)) in call.authorization.loaded
    assert page.title == "Temporary title"
    await savepoint.rollback()
    resumed = await recent_changes(
        call, RecentChanges(checkpoint=poll.data["checkpoint"], **options)
    )
    assert resumed.data["changes"] == []


async def test_recent_changes_rejects_legacy_cursors_and_checkpoints(
    api: Api, world: World, db: AsyncSession
) -> None:
    since = datetime.now(UTC) - timedelta(seconds=1)
    fields = {
        "workspace_id": uuid.UUID(world.acme),
        "project_id": uuid.UUID(world.general),
        "kind": PageKind.DOC,
        "level_rank": 0,
    }
    older = Page(title="Older", updated_at=since + timedelta(seconds=1), **fields)
    boundary = Page(title="Boundary", updated_at=since + timedelta(seconds=2), **fields)
    db.add_all([older, boundary])
    await db.commit()
    await db.refresh(boundary)
    cursor = f"{boundary.updated_at.isoformat()}|{boundary.id}"
    old_checkpoint = crypto.encrypt(f"recent-changes:{boundary.change_seq:020d}")

    late = Page(title="Late write", updated_at=since + timedelta(seconds=3), **fields)
    db.add(late)
    await db.commit()
    _, credential = await api.token(world.editor)
    async with connect(credential["token"]) as client:
        options = {"since": since.isoformat(), "project_id": world.general, "kinds": ["doc"]}
        for legacy_cursor in (cursor, f"{cursor}|{old_checkpoint}"):
            result = await call(client, "recent_changes", **options, cursor=legacy_cursor)
            assert result.error["code"] == "request.invalid"
            assert "Restart with since" in result.text
        result = await call(client, "recent_changes", checkpoint=old_checkpoint)
        assert result.error["code"] == "request.invalid"
        assert "Restart with since" in result.text

        restarted = await ok(client, "recent_changes", **options)
        assert [entry["id"] for entry in restarted.data["changes"]] == [
            str(late.id),
            *sorted((str(boundary.id), str(older.id)), reverse=True),
        ]


async def test_recent_changes_rejects_previous_generation_after_sequence_recreation(
    api: Api, world: World, db: AsyncSession
) -> None:
    since = datetime.now(UTC).isoformat()
    fields = {
        "workspace_id": uuid.UUID(world.acme),
        "project_id": uuid.UUID(world.general),
        "kind": PageKind.DOC,
        "level_rank": 0,
    }
    db.add_all([Page(title=f"Before {index}", **fields) for index in range(3)])
    await db.commit()
    _, credential = await api.token(world.editor)
    async with connect(credential["token"]) as client:
        options = {"project_id": world.general, "kinds": ["doc"]}
        first = await ok(client, "recent_changes", since=since, limit=1, **options)
        complete = await ok(client, "recent_changes", since=since, **options)
        old_position = await db.scalar(select(func.max(Page.change_seq)))
        await db.commit()

        config = alembic_config()
        try:
            await asyncio.to_thread(historical_downgrade, config, BEFORE_RECENT_CHANGES)
        finally:
            await asyncio.to_thread(command.upgrade, config, "head")

        after = Page(title="After recreation", **fields)
        db.add(after)
        await db.commit()
        await db.refresh(after)
        assert 0 < after.change_seq <= old_position

        for old_start in (
            {"checkpoint": complete.data["checkpoint"]},
            {"since": since, "cursor": first.data["next_cursor"]},
        ):
            result = await call(client, "recent_changes", **old_start, **options)
            assert result.error["code"] == "request.invalid"
            assert "Restart with since" in result.text

        restarted = await ok(client, "recent_changes", since=since, **options)
        assert restarted.data["changes"][0]["id"] == str(after.id)
        resumed = await ok(
            client, "recent_changes", checkpoint=restarted.data["checkpoint"], **options
        )
        assert resumed.data["changes"] == []


async def test_recent_changes_since_orders_and_labels_writes_by_publication_time(
    api: Api, world: World, db: AsyncSession
) -> None:
    started = await db.scalar(select(func.now()))
    since = await db.scalar(select(func.clock_timestamp()))
    assert started < since
    project_id = uuid.UUID(world.general)
    new_note = await memory.create_note(
        db, world.editor.principal, project_id=project_id, title="New note", body="Note"
    )
    assert new_note.created_at == new_note.updated_at == started

    async with SessionLocal() as other:
        earlier = await memory.create_note(
            other,
            world.editor.principal,
            project_id=project_id,
            title="Earlier commit",
            body="Note",
        )
        await other.commit()
        await other.refresh(earlier)
        assert earlier.updated_at > new_note.updated_at

    await db.commit()
    await db.refresh(new_note)
    assert new_note.created_change_at == new_note.change_at > earlier.change_at >= since

    # Existing rows can have a position but lack the publication timestamp.
    fields = {
        "workspace_id": uuid.UUID(world.acme),
        "project_id": project_id,
        "kind": PageKind.DOC,
        "level_rank": 0,
    }
    legacy = Page(title="Legacy update", created_at=started, updated_at=since, **fields)
    older = Page(title="Older legacy update", created_at=started, updated_at=started, **fields)
    db.add_all([legacy, older])
    await db.commit()
    await db.execute(
        text(
            "UPDATE pages SET change_at = NULL, created_change_at = NULL "
            "WHERE id IN (:legacy, :older)"
        ),
        {"legacy": legacy.id, "older": older.id},
    )
    await db.commit()

    _, credential = await api.token(world.editor)
    async with connect(credential["token"]) as client:
        options = {"project_id": world.general, "kinds": ["source", "doc"]}
        start = {"since": since.isoformat(), **options}
        first = await ok(client, "recent_changes", **start, limit=1)
        [late] = first.data["changes"]
        assert (late["id"], late["change"]) == (str(new_note.id), "created")
        assert datetime.fromisoformat(late["at"]) == new_note.change_at
        cursor = first.data["next_cursor"]
        assert datetime.fromisoformat(cursor.split("|")[0]) == new_note.change_at
        last = await ok(client, "recent_changes", **start, cursor=cursor)
        assert [
            (entry["id"], entry["change"], datetime.fromisoformat(entry["at"]))
            for entry in last.data["changes"]
        ] == [
            (str(earlier.id), "created", earlier.change_at),
            (str(legacy.id), "updated", since),
        ]
        assert datetime.fromisoformat(last.data["changes"][1]["updated_at"]) == since
        compact = await ok(client, "recent_changes", **start, compact=True)
        assert [
            (row[0], row[4], datetime.fromisoformat(row[3])) for row in compact.data["changes"]
        ] == [
            (str(new_note.id), "created", new_note.change_at),
            (str(earlier.id), "created", earlier.change_at),
            (str(legacy.id), "updated", since),
        ]
        repeated = await ok(client, "recent_changes", checkpoint=last.data["checkpoint"], **options)
        assert repeated.data["changes"] == []

        created_at = new_note.created_change_at
        await memory.update_item(db, world.editor.principal, new_note.id, {"body": "Edited note"})
        await db.commit()
        await db.refresh(new_note)
        assert new_note.created_change_at == created_at < new_note.change_at


async def test_recent_changes_since_includes_every_row_published_in_the_same_commit(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, credential = await api.token(world.editor)
    items = [
        {
            "project_id": world.general,
            "title": name,
            "body": name,
            "external_id": name,
            "item_type": "note",
            "level_rank": 0,
        }
        for name in ("First", "Second")
    ]

    async def ingest_batch() -> list[uuid.UUID]:
        response = await world.editor.client.post("/ingest/batch", json={"items": items})
        assert response.status_code == 200, response.text
        return sorted(
            [uuid.UUID(row["item"]["id"]) for row in response.json()["results"]], reverse=True
        )

    ids = await ingest_batch()
    created = [await db.get_one(MemoryItem, item_id) for item_id in ids]
    cutoff = max(item.change_at for item in created)
    assert all(item.change_at == item.created_change_at == cutoff for item in created)
    assert created[0].change_seq != created[1].change_seq

    async with connect(credential["token"]) as client:
        options = {"project_id": world.general, "kinds": ["source"], "limit": 1}
        for expected_change in ("created", "updated"):
            if expected_change == "updated":
                for item in items:
                    item["body"] = "Updated"
                assert await ingest_batch() == ids
                for item in created:
                    await db.refresh(item)
                cutoff = max(item.change_at for item in created)
                assert all(item.created_change_at < cutoff == item.change_at for item in created)
            start = {"since": cutoff.isoformat(), **options}
            first = await ok(client, "recent_changes", **start)
            last = await ok(client, "recent_changes", **start, cursor=first.data["next_cursor"])
            assert [
                (row["id"], row["change"], datetime.fromisoformat(row["at"]))
                for result in (first, last)
                for row in result.data["changes"]
            ] == [(str(item_id), expected_change, cutoff) for item_id in ids]
            assert not last.data["more"]


async def test_recent_changes_ignores_unchanged_connector_resyncs(
    api: Api, world: World, db: AsyncSession
) -> None:
    connector = Connection(db, world.general, level_rank=0)
    since = datetime.now(UTC)
    source = (await connector.upsert("issue-1", body="same", updated_at=since, seen_at=since)).item
    await db.refresh(source)
    publication = (source.updated_at, source.change_at, source.change_seq)
    await db.commit()
    _, credential = await api.token(world.editor)
    async with connect(credential["token"]) as client:
        options = {"project_id": world.general, "kinds": ["source"]}
        initial = await ok(client, "recent_changes", since=since.isoformat(), **options)
        assert [(entry["id"], entry["change"]) for entry in initial.data["changes"]] == [
            (str(source.id), "created")
        ]

        next_sync = since + timedelta(hours=1)
        result = await connector.upsert(
            "issue-1", body="same", updated_at=next_sync, seen_at=next_sync
        )
        assert result.outcome is memory.UpsertOutcome.UNCHANGED
        await db.refresh(source)
        assert source.source_updated_at == source.last_seen_at == next_sync
        assert (source.updated_at, source.change_at, source.change_seq) == publication
        await db.commit()
        unchanged = await ok(
            client, "recent_changes", checkpoint=initial.data["checkpoint"], **options
        )
        assert unchanged.data["changes"] == []

        await connector.upsert("issue-1", body="changed", seen_at=next_sync)
        changed = await ok(
            client, "recent_changes", checkpoint=unchanged.data["checkpoint"], **options
        )
        assert [(entry["id"], entry["change"]) for entry in changed.data["changes"]] == [
            (str(source.id), "updated")
        ]
