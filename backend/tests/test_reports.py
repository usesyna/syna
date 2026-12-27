"""Reporting something: who receives it, what they learn, and what who is reported does not."""

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from syna.db import SessionLocal
from syna.reports import service, tasks
from syna.reports.models import ContentReport

from .conftest import Actor, Api, World
from .messaging import create_channel, join, open_direct, post
from .search_support import run_jobs
from .test_comments import open_thread
from .test_guests import invite_guest
from .test_pages import create as create_page


@pytest.fixture(autouse=True)
def _no_limit() -> None:
    service.hourly.clear()


async def report(actor: Actor, kind: str, target_id, status: int = 204, **fields) -> dict:
    body = {"kind": kind, "target_id": str(target_id), "reason": "harassment", **fields}
    answer = await actor.client.post("/reports", json=body)
    assert answer.status_code == status, answer.text
    return answer.json() if answer.content else {}


async def options(actor: Actor, kind: str, target_id, status: int = 200, **fields) -> dict:
    params = {"kind": kind, "target_id": str(target_id), **fields}
    answer = await actor.client.get("/reports/options", params=params)
    assert answer.status_code == status, answer.text
    return answer.json()


async def received(actor: Actor) -> list[str]:
    answer = await actor.client.get("/notifications")
    assert answer.status_code == 200, answer.text
    items = answer.json()["items"]
    return [item["source"]["id"] for item in items if item["kind"] == "content_reported"]


async def card(actor: Actor, report_id: str, status: int = 200) -> dict:
    answer = await actor.client.get(f"/reports/{report_id}")
    assert answer.status_code == status, answer.text
    return answer.json()


async def close(actor: Actor, report_id: str, status: int = 204) -> None:
    answer = await actor.client.post(f"/reports/{report_id}/close")
    assert answer.status_code == status, answer.text


async def audited(actor: Actor, world: World) -> list[str]:
    answer = await actor.client.get(f"/workspaces/{world.acme}/audit", params={"limit": 100})
    assert answer.status_code == 200, answer.text
    return [e["action"] for e in answer.json()["items"] if e["action"].startswith("report.")]


async def test_a_message_reaches_who_manages_and_is_removed(world: World) -> None:
    channel = await create_channel(world.owner, world.general, "news", level_rank=0)
    for actor in (world.editor, world.viewer, world.admin):
        await join(actor, channel)
    message = await post(world.editor, channel, "Something awful")
    asked = await options(world.viewer, "message", message["id"])
    assert asked == {"reaches_someone": True, "needs_copy": False, "already_reported": False}
    await report(world.viewer, "message", message["id"], note="  Please look  ")
    for manager in (world.owner, world.admin):
        [report_id] = await received(manager)
        seen = await card(manager, report_id)
        assert seen["reason"] == "harassment"
        assert seen["note"] == "Please look"
        assert seen["reporter"]["user_id"] == str(world.viewer.id)
        assert seen["reported"]["user_id"] == str(world.editor.id)
        assert seen["place"] == "news"
        assert message["id"] in seen["path"]
        assert seen["copied"] is None
        assert seen["can_remove"]
        assert not seen["is_gone"]
    # Neither who is reported nor who reports receives it.
    for actor in (world.editor, world.viewer):
        assert await received(actor) == []
        await card(actor, report_id, 404)
        await close(actor, report_id, 404)
    inbox = await world.admin.client.get("/me/inbox", params={"workspace_id": world.acme})
    assert report_id in inbox.text

    removed = await world.admin.client.delete(f"/messages/{message['id']}")
    assert removed.status_code == 204, removed.text
    assert (await card(world.owner, report_id))["is_gone"] is True
    await close(world.admin, report_id)
    await card(world.owner, report_id, 404)
    assert await received(world.owner) == []
    async with SessionLocal() as session:
        kept = await session.scalar(select(ContentReport))
        assert (kept.note, kept.copy, kept.closed_by_id) == (None, None, world.admin.id)


async def test_reporting_again_adds_to_the_open_report(world: World) -> None:
    page = await create_page(world.editor, world.general, "Plan", level_rank=0)
    await report(world.viewer, "page", page["id"], note="First")
    assert (await options(world.viewer, "page", page["id"]))["already_reported"] is True
    await report(world.viewer, "page", page["id"], reason="spam")
    [report_id] = await received(world.owner)
    seen = await card(world.owner, report_id)
    assert (seen["reason"], seen["note"], seen["place"]) == ("spam", "First", "Plan")
    await close(world.owner, report_id)
    # Once closed, it can be reported again.
    await report(world.viewer, "page", page["id"])
    [again] = await received(world.owner)
    assert again != report_id


async def test_a_comment_is_reported_and_removed(world: World) -> None:
    page = await create_page(world.owner, world.general, "Plan", level_rank=0)
    thread = (await open_thread(world.editor, page["id"]))["thread"]
    comment = thread["comments"][0]
    await report(world.viewer, "comment", comment["id"])
    [report_id] = await received(world.admin)
    seen = await card(world.admin, report_id)
    assert seen["place"] == "Plan"
    assert thread["id"] in seen["path"]
    assert seen["can_remove"]
    removed = await world.admin.client.delete(f"/comments/{comment['id']}")
    assert removed.status_code < 300, removed.text
    # The comment is gone for good: so is its report, for everyone.
    await close(world.admin, report_id, 404)
    assert await received(world.owner) == []
    await tasks.look_again.func()
    async with SessionLocal() as session:
        assert (await session.scalar(select(ContentReport))).closed_at is not None


async def test_an_admin_who_does_not_read_it_never_learns_of_it(world: World) -> None:
    """Level 30: the owner reads it, the admin (20) does not."""
    reader = world.owner
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 30}
    )
    page = await create_page(reader, world.general, "Merger", level_rank=30)
    thread = (await open_thread(reader, page["id"]))["thread"]
    asked = await options(world.editor, "page", page["id"])
    # The owner wrote it, and the only other manager does not read it.
    assert asked["reaches_someone"] is False
    refused = await report(world.editor, "page", page["id"], 409)
    assert refused["code"] == "report.nobody"
    assert (await report(world.editor, "comment", thread["comments"][0]["id"], 409))[
        "code"
    ] == "report.nobody"
    theirs = await create_page(world.editor, world.general, "Merger two", level_rank=30)
    # The editor reports nothing of their own.
    assert (await report(world.editor, "page", theirs["id"], 409))["code"] == "report.your_own"
    assert await received(world.admin) == []

    # Raised after the report: the admin no longer knows there is one.
    low = await create_page(world.editor, world.general, "Lunch", level_rank=0)
    await report(world.viewer, "page", low["id"])
    [report_id] = await received(world.admin)
    assert await audited(world.admin, world) == ["report.create"]
    raised = await world.owner.client.put(f"/pages/{low['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text
    assert await received(world.admin) == []
    await card(world.admin, report_id, 404)
    await close(world.admin, report_id, 404)
    assert await audited(world.admin, world) == []
    await card(world.owner, report_id)


async def test_a_manager_who_is_reported_is_never_told(world: World) -> None:
    page = await create_page(world.admin, world.general, "Rules", level_rank=0)
    await report(world.viewer, "page", page["id"])
    await report(world.viewer, "person", world.admin.id, workspace_id=world.acme)
    assert await received(world.admin) == []
    assert await audited(world.admin, world) == []
    reports = await received(world.owner)
    assert len(reports) == 2
    for report_id in reports:
        await card(world.admin, report_id, 404)
        await card(world.owner, report_id)
    assert await audited(world.owner, world) == ["report.create", "report.create"]


async def test_of_a_direct_conversation_a_copy_is_sent_knowingly(
    world: World, db: AsyncSession
) -> None:
    direct = await open_direct(world.editor, world.acme, world.viewer)
    await post(world.editor, direct, "Before it")
    message = await post(world.editor, direct, "A threat")
    assert (await options(world.viewer, "message", message["id"]))["needs_copy"] is True
    refused = await report(world.viewer, "message", message["id"], 422)
    assert refused["code"] == "report.copy_needed"
    await report(world.viewer, "message", message["id"], send_copy=True)
    [report_id] = await received(world.admin)
    seen = await card(world.admin, report_id)
    assert seen["copied"]["text"] == "A threat"
    assert seen["copied"]["files"] == 0
    # The conversation itself stays closed to them.
    assert (seen["path"], seen["place"], seen["can_remove"]) == (None, None, False)
    assert "Before it" not in str(seen)
    notices = (await world.admin.client.get("/notifications")).text
    assert "A threat" not in notices
    logged = await db.scalars(text("SELECT metadata::text FROM audit_events"))
    assert not any("A threat" in (row or "") for row in logged)
    await close(world.admin, report_id)
    assert await db.scalar(select(ContentReport.copy)) is None


async def test_what_is_hidden_is_answered_like_what_does_not_exist(world: World) -> None:
    secret = await create_page(world.owner, world.secret, "Secret")
    channel = await create_channel(world.owner, world.secret, "hidden")
    message = await post(world.owner, channel, "Hidden")
    thread = (await open_thread(world.owner, secret["id"]))["thread"]
    for kind, target in (
        ("page", secret["id"]),
        ("message", message["id"]),
        ("comment", thread["comments"][0]["id"]),
        ("person", str(world.outsider.id)),
    ):
        fields = {"workspace_id": world.acme} if kind == "person" else {}
        nothing = str(uuid.uuid4())
        assert await report(world.viewer, kind, target, 404, **fields) == await report(
            world.viewer, kind, nothing, 404, **fields
        )
        assert await options(world.viewer, kind, target, 404, **fields) == await options(
            world.viewer, kind, nothing, 404, **fields
        )
    # Nor in a workspace they are not in.
    fields = {"workspace_id": world.other}
    await report(world.viewer, "person", world.outsider.id, 404, **fields)


async def test_the_only_manager_is_reported_to_nobody(world: World) -> None:
    fields = {"workspace_id": world.other}
    asked = await options(world.outsider, "person", world.owner.id, **fields)
    assert asked["reaches_someone"] is False
    refused = await report(world.outsider, "person", world.owner.id, 409, **fields)
    assert refused["code"] == "report.nobody"


async def test_guests_and_the_app_report_and_tokens_do_not(world: World, api: Api) -> None:
    channel = await create_channel(world.owner, world.general, "help", level_rank=0)
    await join(world.editor, channel)
    message = await post(world.editor, channel, "Rude")
    guest = await invite_guest(api, world.owner, world.acme, "guest@example.com", channel)
    await report(guest, "message", message["id"])
    [report_id] = await received(world.owner)
    app = await api.app(world.viewer)
    body = {"kind": "message", "target_id": message["id"], "reason": "other"}
    assert (await app.post("/reports", json=body)).status_code == 204
    token, _ = await api.token(world.owner)
    for answer in (
        await token.post("/reports", json=body),
        await token.get(f"/reports/{report_id}"),
        await token.post(f"/reports/{report_id}/close"),
    ):
        assert answer.status_code == 403
    listed = await token.get("/notifications")
    assert "content_reported" not in listed.text


async def test_reports_are_counted_each_hour(world: World) -> None:
    for _ in range(service.hourly.limit):
        await report(world.viewer, "page", uuid.uuid4(), 404)
    assert (await report(world.viewer, "page", uuid.uuid4(), 429))["code"] == "report.too_many"


async def test_a_new_manager_is_told_and_what_is_gone_ends(world: World, db: AsyncSession) -> None:
    page = await create_page(world.editor, world.general, "Plan", level_rank=0)
    await report(world.viewer, "page", page["id"])
    changed = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"role": "admin"}
    )
    assert changed.status_code == 200, changed.text
    await tasks.look_again.func()
    # Who reported manages now, and is not told of their own.
    assert await received(world.viewer) == []
    [report_id] = await received(world.admin)
    await world.owner.client.delete(f"/pages/{page['id']}")
    assert (await card(world.admin, report_id))["is_gone"] is True
    await world.owner.client.delete(f"/pages/{page['id']}/purge")
    await run_jobs()
    await tasks.look_again.func()
    await db.rollback()
    row = (await db.scalars(select(ContentReport))).one()
    there = await db.scalar(text("SELECT count(*) FROM pages WHERE id = :id"), {"id": page["id"]})
    assert (row.closed_at is None) == bool(there)
