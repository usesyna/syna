import json
import uuid
from datetime import UTC, datetime, timedelta

from pydantic_core import to_json
from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages.models import Page, PageKind
from syna.workspaces.models import Project, Workspace

from .conftest import Api, World
from .database_support import create_database, create_row
from .mcp_support import Result, call, connect, ok
from .search_support import note


def _compact_text(result: Result) -> dict:
    _, payload = result.text.split("\n```json\n", 1)
    return json.loads(payload.removesuffix("\n```"))


def _compact_size(result: Result) -> int:
    return len(
        to_json(
            {
                "content": [{"type": "text", "text": result.text}],
                "structuredContent": result.data,
            }
        )
    )


async def test_recent_changes_compact_response_fits_client_budget(
    api: Api, world: World, db: AsyncSession
) -> None:
    since = datetime.now(UTC)
    for index in range(101):
        db.add(
            Page(
                workspace_id=uuid.UUID(world.acme),
                project_id=uuid.UUID(world.general),
                kind=PageKind.DOC,
                level_rank=10,
                title=f"Release planning item {index:03d}",
                created_at=since - timedelta(days=1) if index == 100 else since,
                updated_at=since + timedelta(microseconds=index + 1),
            )
        )
    await db.commit()
    _, credential = await api.token(world.editor)
    async with connect(credential["token"]) as client:
        options = {"since": since.isoformat(), "project_id": world.general, "limit": 100}
        compact = await ok(client, "recent_changes", **options)
        detailed = await ok(client, "recent_changes", **options, compact=False)
        last = await ok(
            client, "recent_changes", **options, compact=False, cursor=detailed.data["next_cursor"]
        )

    assert _compact_size(compact) < 14_000
    assert compact.data["columns"] == [
        "id",
        "kind",
        "title",
        "updated_at",
        "change",
        "workspace",
        "project",
    ]
    assert compact.data["places"] == {
        "workspaces": [[world.acme, "Acme"]],
        "projects": [[world.general, "General"]],
    }
    text = _compact_text(compact)
    assert text == {key: value for key, value in compact.data.items() if key != "untrusted_content"}
    rows = text["changes"]
    assert rows
    assert [row[0] for row in rows] == [
        entry["id"] for entry in detailed.data["changes"][: len(rows)]
    ]
    assert rows[0][1:] == [
        "doc",
        "Release planning item 100",
        detailed.data["changes"][0]["at"],
        "updated",
        0,
        0,
    ]
    assert rows[1][4] == "created"
    assert detailed.data["more"] is True
    assert "uri" in detailed.data["changes"][0]
    assert compact.data["untrusted_content"] is True
    assert len(last.data["changes"]) == 1
    assert last.data["changes"][0]["title"] == "Release planning item 000"
    assert last.data["more"] is False


async def test_recent_changes_budgets_escaped_names_titles_and_cursor(
    api: Api, world: World, db: AsyncSession
) -> None:
    since = datetime.now(UTC).replace(microsecond=1) + timedelta(seconds=1)
    workspace_id, project_id = uuid.UUID(world.acme), uuid.UUID(world.general)
    workspace = await db.get(Workspace, workspace_id)
    project = await db.get(Project, project_id)
    assert workspace is not None
    assert project is not None
    workspace.name = project.name = '"' * 120
    pages = [
        Page(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            project_id=project_id,
            kind=PageKind.DOC,
            level_rank=10,
            title='"' * length,
            created_at=since,
            updated_at=since + timedelta(microseconds=8 - index),
        )
        for index, length in enumerate([255] * 6 + [121, 255])
    ]
    db.add_all(pages)
    await db.commit()

    _, credential = await api.token(world.editor)
    options = {"since": since.isoformat(), "project_id": world.general, "limit": 7, "compact": True}
    async with connect(credential["token"]) as client:
        first = await ok(client, "recent_changes", **options)
        assert _compact_size(first) <= 14_000
        payload = _compact_text(first)
        assert payload["changes"] == first.data["changes"]
        assert len(payload["changes"]) == 6
        assert payload["more"] is True
        cursor = payload["next_cursor"]
        assert cursor == first.data["next_cursor"]
        assert cursor.split("|")[1] == payload["changes"][-1][0]
        last = await ok(client, "recent_changes", **options, cursor=cursor)

    assert _compact_size(last) <= 14_000
    assert _compact_text(last)["more"] is False
    assert "next_cursor" not in last.data
    assert [row[0] for row in payload["changes"] + last.data["changes"]] == [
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

    _, credential = await api.token(world.editor)
    options = {"since": since.isoformat(), "project_id": world.general, "limit": 100}
    seen: list[str] = []
    cursor = None
    async with connect(credential["token"]) as client:
        while True:
            result = await ok(client, "recent_changes", **options, cursor=cursor)
            assert _compact_size(result) < 14_000
            payload = _compact_text(result)
            rows = payload["changes"]
            assert rows == result.data["changes"]
            assert rows
            assert all(row[2] == title for row in rows)
            if not seen:
                assert len(rows) < 50
            seen.extend(row[0] for row in rows)
            assert len(seen) == len(set(seen)) <= 50
            if not payload["more"]:
                assert "next_cursor" not in payload
                break
            assert "before advancing 'since'" in result.text
            cursor = payload["next_cursor"]
            assert cursor == result.data["next_cursor"]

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
    assert "Secret board" not in boards.dump()
    assert "Hidden project note" not in continued.dump()
    assert [entry["kind"] for entry in rows.data["changes"]] == ["row", "row"]
    assert rows.data["changes"][-1]["id"] == row["id"]
    assert empty.data == {"changes": [], "more": False, "untrusted_content": True}
    assert invalid.error["code"] == "request.invalid"
