import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages.models import Page, PageKind

from .conftest import Api, World
from .database_support import create_database, create_row
from .mcp_support import call, connect, ok
from .search_support import note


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
        await db.execute(
            update(Page).where(Page.project_id == world.general).values(title="x" * 255)
        )
        await db.commit()
        long_titles = await ok(client, "recent_changes", **options)

    assert len(compact.dump()) < 13_500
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
    rows = compact.data["changes"]
    assert len(rows) == 100
    assert compact.data["more"] is detailed.data["more"] is True
    assert [row[0] for row in rows] == [entry["id"] for entry in detailed.data["changes"]]
    assert rows[0][1:] == [
        "doc",
        "Release planning item 100",
        detailed.data["changes"][0]["at"],
        "updated",
        0,
        0,
    ]
    assert rows[-1][2] == "Release planning item 001"
    assert rows[-1][4] == "created"
    assert "uri" in detailed.data["changes"][0]
    assert compact.data["untrusted_content"] is True
    assert len(long_titles.dump()) < 14_000
    assert 0 < len(long_titles.data["changes"]) < 100
    assert long_titles.data["changes"][0][2] == "x" * 255
    assert long_titles.data["more"] is True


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
        filtered = await ok(
            client, "recent_changes", since=since, kinds=["doc", "source"], limit=2, compact=True
        )
        boards = await ok(client, "recent_changes", since=since, kinds=["whiteboard"], compact=True)
        rows = await ok(client, "recent_changes", since=since, kinds=["row"])
        empty = await ok(client, "recent_changes", since=since, kinds=[])
        invalid = await call(client, "recent_changes", since=since, kinds=["unknown"])

    assert latest.data["changes"][0]["kind"] == "row"
    assert [entry[:2] for entry in filtered.data["changes"]] == [
        [page.data["page"]["id"], "doc"],
        [str(source.id), "source"],
    ]
    assert filtered.data["more"] is False
    assert [entry[:2] for entry in boards.data["changes"]] == [
        [board.data["whiteboard"]["id"], "whiteboard"]
    ]
    assert boards.data["more"] is False
    assert "Secret board" not in boards.dump()
    assert "Hidden project note" not in filtered.dump()
    assert [entry["kind"] for entry in rows.data["changes"]] == ["row", "row"]
    assert rows.data["changes"][-1]["id"] == row["id"]
    assert empty.data == {"changes": [], "more": False, "untrusted_content": True}
    assert invalid.error["code"] == "request.invalid"
