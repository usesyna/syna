"""A create tool called again with the same idempotency key answers with the first result."""

import asyncio
import dataclasses
import uuid

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.mcp import tools
from syna.mcp.models import McpIdempotencyKey
from syna.pages.models import Page

from .conftest import Api, World, wait_until_blocked
from .mcp_support import call, connect, ok


async def _pages(db: AsyncSession, title: str) -> int:
    return await db.scalar(select(func.count()).select_from(Page).where(Page.title == title))


async def test_a_retry_with_the_same_key_creates_once(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        first = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Retried",
            idempotency_key="key-1",
        )
        again = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Retried",
            idempotency_key="key-1",
        )
        other = await ok(
            client,
            "create_page",
            project_id=world.general,
            title="Retried",
            idempotency_key="key-2",
        )
        without = await ok(client, "create_page", project_id=world.general, title="Retried")

    page = first.data["page"]
    assert "replayed" not in first.data
    assert again.data["replayed"] is True
    assert again.data["page"]["id"] == page["id"]
    # Ids only, where the first result held them: names are read again with get_page.
    assert again.data["page"]["project"] == {"id": page["project"]["id"]}
    assert "title" not in again.data["page"]
    assert "Nothing was written" in again.text
    assert other.data["page"]["id"] != page["id"]
    assert without.data["page"]["id"] != page["id"]
    assert await _pages(db, "Retried") == 3


async def test_keys_are_per_token_and_per_tool(api: Api, world: World, db: AsyncSession) -> None:
    _, first_token = await api.token(world.editor)
    _, second_token = await api.token(world.editor)
    async with connect(first_token["token"]) as client:
        await ok(client, "create_page", project_id=world.general, title="Mine", idempotency_key="k")
        reused = await call(
            client,
            "create_note",
            project_id=world.general,
            text="x",
            title="y",
            idempotency_key="k",
        )
    async with connect(second_token["token"]) as client:
        await ok(client, "create_page", project_id=world.general, title="Mine", idempotency_key="k")

    assert reused.error["code"] == "request.invalid"
    assert "create_page" in reused.error["message"]
    assert await _pages(db, "Mine") == 2


async def test_a_refused_call_does_not_use_up_its_key(
    api: Api, world: World, db: AsyncSession
) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        refused = await call(
            client,
            "create_page",
            project_id=world.general,
            title="Later",
            parent_id=str(uuid.uuid4()),
            idempotency_key="k",
        )
        created = await ok(
            client, "create_page", project_id=world.general, title="Later", idempotency_key="k"
        )

    assert refused.is_error
    assert "replayed" not in created.data
    assert await _pages(db, "Later") == 1


async def test_a_key_expires_after_a_day(api: Api, world: World, db: AsyncSession) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        await ok(client, "create_page", project_id=world.general, title="Old", idempotency_key="k")
        await db.execute(
            update(McpIdempotencyKey).values(
                created_at=func.now() - func.make_interval(0, 0, 0, 0, 25)
            )
        )
        await db.commit()
        again = await ok(
            client, "create_page", project_id=world.general, title="Old", idempotency_key="k"
        )

    assert "replayed" not in again.data
    assert await _pages(db, "Old") == 2
    assert await db.scalar(select(func.count()).select_from(McpIdempotencyKey)) == 1


async def test_two_calls_at_the_same_time_with_one_key_create_once(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = tools.TOOLS["create_page"]
    inside = asyncio.Event()
    release = asyncio.Event()

    async def held(call: tools.Call, args: tools.Arguments) -> tools.Outcome:
        inside.set()
        await release.wait()
        return await spec.handler(call, args)

    monkeypatch.setitem(tools.TOOLS, "create_page", dataclasses.replace(spec, handler=held))
    _, token = await api.token(world.editor)
    arguments = {"project_id": world.general, "title": "Once", "idempotency_key": "k"}
    async with connect(token["token"]) as client:
        async with asyncio.timeout(20):
            first = asyncio.create_task(call(client, "create_page", **arguments))
            await inside.wait()
            second = asyncio.create_task(call(client, "create_page", **arguments))
            await wait_until_blocked(second)
            assert not second.done()
            release.set()
            created, replayed = await first, await second

    assert not created.is_error, created.text
    assert not replayed.is_error, replayed.text
    assert replayed.data["replayed"] is True
    assert replayed.data["page"]["id"] == created.data["page"]["id"]
    assert await _pages(db, "Once") == 1


async def test_create_rows_replays_the_ids_of_every_row(api: Api, world: World) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        database = (
            await ok(client, "create_database", project_id=world.general, title="Leads")
        ).data["database"]
        rows = [{"title": "Ada"}, {"title": "Grace"}]
        first = await ok(
            client, "create_rows", database_id=database["id"], rows=rows, idempotency_key="r"
        )
        again = await ok(
            client, "create_rows", database_id=database["id"], rows=rows, idempotency_key="r"
        )
        listed = await ok(client, "query_database", database_id=database["id"])

    assert again.data["database_id"] == first.data["database_id"]
    assert [row["id"] for row in again.data["rows"]] == [row["id"] for row in first.data["rows"]]
    assert len(listed.data["rows"]) == 2


async def test_the_key_is_offered_to_tokens_on_create_tools_only(api: Api, world: World) -> None:
    _, token = await api.token(world.editor)
    async with connect(token["token"]) as client:
        listed = {tool.name: tool.input_schema for tool in (await client.list_tools()).tools}
        bad = await call(
            client, "create_page", project_id=world.general, title="x", idempotency_key=""
        )
        read = await call(client, "list_pages", project_id=world.general, idempotency_key="k")

    assert tools.IDEMPOTENCY_KEY in listed["create_page"]["properties"]
    assert tools.IDEMPOTENCY_KEY in listed["upload_file"]["properties"]
    assert tools.IDEMPOTENCY_KEY not in listed["list_pages"]["properties"]
    assert tools.IDEMPOTENCY_KEY not in listed["create_upload_link"]["properties"]
    # The assistant writes what the person confirmed: its schema does not offer it.
    assert tools.IDEMPOTENCY_KEY not in tools.TOOLS["create_page"].input_schema()["properties"]
    assert bad.error["code"] == "request.invalid"
    assert "idempotency_key" in bad.error["message"]
    assert read.error["code"] == "request.invalid"


async def test_create_database_replays_its_property_and_option_ids(api: Api, world: World) -> None:
    _, token = await api.token(world.editor)
    arguments = {
        "project_id": world.general,
        "title": "Stages",
        "properties": [
            {
                "name": "Stage",
                "type": "select",
                "config": {"options": [{"name": "a"}, {"name": "b"}]},
            }
        ],
        "idempotency_key": "d",
    }
    async with connect(token["token"]) as client:
        first = await ok(client, "create_database", **arguments)
        again = await ok(client, "create_database", **arguments)

    stage = next(p for p in first.data["properties"] if p["name"] == "Stage")
    replayed = {p["id"]: p for p in again.data["properties"]}
    assert again.data["replayed"] is True
    assert again.data["database"]["id"] == first.data["database"]["id"]
    # Property and option ids are short generated strings, kept as they are.
    assert set(replayed) == {p["id"] for p in first.data["properties"]}
    assert replayed[stage["id"]]["config"]["options"] == [
        {"id": option["id"]} for option in stage["config"]["options"]
    ]
    assert [view["id"] for view in again.data["views"]] == [
        view["id"] for view in first.data["views"]
    ]
