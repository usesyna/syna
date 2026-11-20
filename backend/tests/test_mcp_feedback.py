"""``give_feedback``: what agents report about the server, stored apart and read by the instance
admin only."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audit.models import AuditEvent
from syna.mcp import feedback as feedback_tool
from syna.mcp.models import McpFeedback
from syna.mcp.server import INSTRUCTIONS, rate_limit
from syna.mcp.tools import TOOLS
from syna.memory.models import MemoryItem

from .conftest import Api, World
from .mcp_support import Result, call, connect, ok
from .test_mcp_conversations import revoke


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def token(api: Api, actor, **fields) -> dict:
    _, created = await api.token(actor, **fields)
    return created


async def give(client, **arguments) -> Result:
    """The tool with an argument that is called ``tool``, which the helpers of the suite use."""
    return Result(await client.call_tool("give_feedback", arguments))


async def stored(db: AsyncSession) -> list[McpFeedback]:
    await db.rollback()
    return list(await db.scalars(select(McpFeedback).order_by(McpFeedback.created_at)))


async def test_any_token_sends_a_report_even_a_read_only_one(
    api: Api, world: World, db: AsyncSession
) -> None:
    created = await token(api, world.viewer, read_only=True)
    async with connect(created["token"]) as client:
        listed = {tool.name for tool in (await client.list_tools()).tools}
        sent = await give(
            client,
            kind="missing_tool",
            tool="move_database",
            description="There is no tool to move a database to another project.",
            attempt="Reorganise the projects of the workspace.",
        )
    assert "give_feedback" in listed
    assert sent.data["feedback"]["received"] is True
    [report] = await stored(db)
    assert str(report.id) == sent.data["feedback"]["id"]
    assert (report.kind, report.tool, report.done) == ("missing_tool", "move_database", False)
    assert report.description.startswith("There is no tool")
    assert report.attempt == "Reorganise the projects of the workspace."
    assert report.user_id == world.viewer.id
    assert report.client_name
    # The token is known by its id, never by its value.
    assert str(report.token_id) == created["id"]
    row = (await db.execute(text("SELECT row_to_json(f)::text FROM mcp_feedback f"))).scalar_one()
    assert created["token"] not in row


async def test_the_optional_fields_stay_empty(api: Api, world: World, db: AsyncSession) -> None:
    async with connect((await token(api, world.editor))["token"]) as client:
        await ok(client, "give_feedback", kind="other", description="  The listing is slow.  ")
    [report] = await stored(db)
    assert (report.tool, report.attempt, report.description) == (None, None, "The listing is slow.")


@pytest.mark.parametrize(
    "arguments",
    [
        {"kind": "praise", "description": "x"},
        {"kind": "bug"},
        {"kind": "bug", "description": ""},
        {"kind": "bug", "description": "   "},
        {"kind": "bug", "description": "x" * 2001},
        {"kind": "bug", "description": "x", "attempt": "y" * 2001},
        {"kind": "bug", "description": "x", "tool": "t" * 121},
        {"kind": "bug", "description": "x", "token_id": str(uuid.uuid4())},
    ],
)
async def test_a_report_is_bounded(
    api: Api, world: World, db: AsyncSession, arguments: dict
) -> None:
    async with connect((await token(api, world.editor))["token"]) as client:
        refused = await give(client, **arguments)
    assert refused.error["code"] == "request.invalid"
    assert await stored(db) == []


async def test_the_longest_report_is_kept_whole(api: Api, world: World, db: AsyncSession) -> None:
    async with connect((await token(api, world.editor))["token"]) as client:
        await ok(client, "give_feedback", kind="bug", description="d" * 2000, attempt="a" * 2000)
    [report] = await stored(db)
    assert (len(report.description), len(report.attempt)) == (2000, 2000)


async def test_a_token_sends_twenty_reports_a_day(api: Api, world: World, db: AsyncSession) -> None:
    first = await token(api, world.editor)
    second = await token(api, world.viewer, read_only=True)
    async with connect(first["token"]) as client:
        for number in range(20):
            await ok(client, "give_feedback", kind="other", description=f"Report {number}")
        refused = await call(client, "give_feedback", kind="other", description="One more")
    assert refused.error["code"] == "feedback.rate_limited"
    # Another token has its own count.
    async with connect(second["token"]) as client:
        await ok(client, "give_feedback", kind="other", description="Mine")
    assert len(await stored(db)) == 21
    # What was sent more than a day ago no longer counts.
    await db.execute(
        update(McpFeedback)
        .where(McpFeedback.token_id == uuid.UUID(first["id"]))
        .values(created_at=datetime.now(UTC) - timedelta(days=1, minutes=1))
    )
    await db.commit()
    async with connect(first["token"]) as client:
        await ok(client, "give_feedback", kind="other", description="Tomorrow")
    count = await db.scalar(
        select(func.count()).where(McpFeedback.token_id == uuid.UUID(first["id"]))
    )
    assert count == 21


async def test_a_token_revoked_during_the_call_leaves_no_report(
    api: Api, world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = await token(api, world.editor)
    check = feedback_tool.still_authorized

    async def revoked_meanwhile(*args, **kwargs):
        await revoke(created["id"])
        return await check(*args, **kwargs)

    monkeypatch.setattr(feedback_tool, "still_authorized", revoked_meanwhile)
    async with connect(created["token"]) as client:
        await client.list_tools()
        late = await call(client, "give_feedback", kind="bug", description="Late")
    assert late.error["code"] == "auth.token_revoked"
    assert await stored(db) == []


async def test_a_report_never_reaches_memory_search_or_the_audit_log(
    api: Api, world: World, db: AsyncSession
) -> None:
    created = await token(api, world.owner)
    async with connect(created["token"]) as client:
        await ok(
            client,
            "give_feedback",
            kind="missing_tool",
            description="Zanzibar quartz needs a tool",
            attempt="Zanzibar quartz again",
        )
        found = await ok(client, "search", query="Zanzibar quartz")
        asked = await ok(client, "recent_changes", since="2000-01-01T00:00:00+00:00")
    assert found.data["hits"] == []
    assert "Zanzibar" not in asked.dump()
    assert await db.scalar(select(func.count()).where(MemoryItem.body.contains("Zanzibar"))) == 0
    audited = await db.scalars(select(AuditEvent))
    assert "Zanzibar" not in str([event.details for event in audited])
    events = await api.audit(world.owner, world.acme)
    assert "Zanzibar" not in str(events)


def test_the_server_tells_agents_to_use_it_and_not_to_paste_content() -> None:
    description = TOOLS["give_feedback"].description
    assert "Do not paste workspace content" in description
    assert "give_feedback" in INSTRUCTIONS
    assert "never paste workspace content" in INSTRUCTIONS
    assert TOOLS["give_feedback"].writes is False


# --- The instance admin ---------------------------------------------------------


async def report(api: Api, actor, **arguments) -> str:
    async with connect((await token(api, actor))["token"]) as client:
        sent = await give(client, **arguments)
    assert not sent.is_error, sent.text
    return sent.data["feedback"]["id"]


async def test_the_instance_admin_lists_and_filters_the_reports(
    api: Api, world: World, db: AsyncSession
) -> None:
    older = await report(api, world.editor, kind="missing_tool", description="No duplicate page")
    bug = await report(
        api, world.viewer, kind="bug", tool="get_page", description="<script>alert(1)</script>"
    )
    unclear = await report(api, world.editor, kind="unclear_instructions", description="Vague")
    created = await token(api, world.owner)
    first = await world.owner.client.get("/instance/mcp-feedback")
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["total"] == 3
    assert [item["id"] for item in body["items"]] == [unclear, bug, older]
    item = body["items"][1]
    assert (item["kind"], item["tool"], item["done"], item["done_at"]) == (
        "bug",
        "get_page",
        False,
        None,
    )
    # The text comes back exactly as the agent wrote it, as data.
    assert item["description"] == "<script>alert(1)</script>"
    assert (item["user_name"], item["user_id"]) == ("Viewer", str(world.viewer.id))
    assert item["token_id"]
    assert item["client_name"]
    assert created["token"] not in first.text

    only_bugs = (await world.owner.client.get("/instance/mcp-feedback?kind=bug")).json()
    assert [i["id"] for i in only_bugs["items"]] == [bug]
    assert only_bugs["total"] == 1
    paged = (await world.owner.client.get("/instance/mcp-feedback?limit=1&offset=1")).json()
    assert ([i["id"] for i in paged["items"]], paged["total"]) == ([bug], 3)

    done = await world.owner.client.patch(f"/instance/mcp-feedback/{older}", json={"done": True})
    assert done.status_code == 200, done.text
    assert done.json()["done"] is True
    assert done.json()["done_at"]
    open_ones = (await world.owner.client.get("/instance/mcp-feedback?done=false")).json()
    closed = (await world.owner.client.get("/instance/mcp-feedback?done=true")).json()
    assert [i["id"] for i in open_ones["items"]] == [unclear, bug]
    assert [i["id"] for i in closed["items"]] == [older]
    both = (await world.owner.client.get("/instance/mcp-feedback?done=true&kind=bug")).json()
    assert both == {"items": [], "total": 0}

    reopened = await world.owner.client.patch(
        f"/instance/mcp-feedback/{older}", json={"done": False}
    )
    assert (reopened.json()["done"], reopened.json()["done_at"]) == (False, None)
    missing = await world.owner.client.patch(
        f"/instance/mcp-feedback/{uuid.uuid4()}", json={"done": True}
    )
    assert (missing.status_code, missing.json()["code"]) == (404, "feedback.not_found")


async def test_only_the_instance_admin_reads_the_reports(api: Api, world: World) -> None:
    sent = await report(api, world.editor, kind="other", description="Private note")
    rest, _ = await api.token(world.owner)
    for actor in (world.admin, world.editor, world.viewer):
        listed = await actor.client.get("/instance/mcp-feedback")
        changed = await actor.client.patch(f"/instance/mcp-feedback/{sent}", json={"done": True})
        assert (listed.status_code, changed.status_code) == (403, 403)
        assert "Private note" not in listed.text + changed.text
    # A token never reaches an operator endpoint, nor does an agent read what agents wrote.
    through_token = await rest.get("/instance/mcp-feedback")
    assert through_token.status_code == 403
    assert (await world.owner.client.get("/instance/mcp-feedback")).json()["items"][0][
        "done"
    ] is False


async def test_a_report_outlives_its_token(api: Api, world: World, db: AsyncSession) -> None:
    created = await token(api, world.editor)
    async with connect(created["token"]) as client:
        sent = await give(client, kind="other", description="Kept")
    await revoke(created["id"])
    listed = (await world.owner.client.get("/instance/mcp-feedback")).json()
    assert [(i["id"], i["token_id"], i["user_name"]) for i in listed["items"]] == [
        (sent.data["feedback"]["id"], None, "Editor")
    ]
