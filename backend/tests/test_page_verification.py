"""Verification is time-bound, belongs to a reader, and follows the page's access."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages import service, verification
from syna.pages.models import Page
from syna.pages.realtime import rooms

from .ask_support import ask, install_models
from .conftest import Api, World
from .mcp_support import connect, ok
from .search_support import run_jobs, search
from .test_notifications import centre, comment_mention, open_thread, total
from .test_page_memory import build, create, settle


async def expire(db: AsyncSession, page_id: str) -> None:
    now = datetime.now(UTC)
    await db.execute(
        update(Page)
        .where(Page.id == uuid.UUID(page_id))
        .values(
            verified_at=now - timedelta(days=91), verification_expires_at=now - timedelta(days=1)
        )
    )
    await db.commit()


async def test_owner_can_verify_without_editor_access(api: Api, world: World) -> None:
    page = await create(world.owner, world.general, level_rank=0)
    path = f"/pages/{page['id']}"
    assert page["verification"]["state"] == "unverified"
    assert page["verification"]["owner_id"] is None

    response = await world.viewer.client.post(f"{path}/verification")
    assert response.status_code == 403
    response = await world.editor.client.put(
        f"{path}/owner", json={"owner_id": str(world.outsider.id)}
    )
    assert response.status_code == 422
    assert response.json()["code"] == "page.owner_unavailable"

    restricted = await create(world.owner, world.secret, level_rank=20)
    candidates = await world.admin.client.get(f"/pages/{restricted['id']}/eligible-owners")
    assert candidates.is_success
    assert {person["id"] for person in candidates.json()} == {
        str(world.owner.id),
        str(world.admin.id),
    }
    assert (
        await world.viewer.client.get(f"/pages/{restricted['id']}/eligible-owners")
    ).status_code == 404

    response = await world.editor.client.put(
        f"{path}/owner", json={"owner_id": str(world.viewer.id)}
    )
    assert response.is_success
    assert response.json()["verification"]["owner_id"] == str(world.viewer.id)
    assert (await world.viewer.client.get(path)).json()["verification"]["can_verify"] is True
    viewer_token, _ = await api.token(world.viewer, read_only=True)
    assert (await viewer_token.get(path)).json()["verification"]["can_verify"] is False
    assert (await viewer_token.post(f"{path}/verification")).status_code == 403

    response = await world.viewer.client.post(f"{path}/verification")
    assert response.is_success, response.text
    saved = response.json()["verification"]
    assert saved["state"] == "verified"
    assert saved["verified_by_id"] == str(world.viewer.id)
    assert datetime.fromisoformat(saved["expires_at"]) - datetime.fromisoformat(
        saved["verified_at"]
    ) == timedelta(days=90)


async def test_writable_editor_token_cannot_verify_or_assign_an_owner(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = await create(world.owner, world.general, level_rank=0)
    path = f"/pages/{page['id']}"
    editor_token, _ = await api.token(world.editor, read_only=False)
    flush = AsyncMock(wraps=rooms.flush)
    monkeypatch.setattr(rooms, "flush", flush)

    assert (await world.editor.client.get(path)).json()["verification"]["can_verify"] is True
    token_page = await editor_token.get(path)
    assert token_page.is_success, token_page.text

    verify = await editor_token.post(f"{path}/verification")
    assign = await editor_token.put(f"{path}/owner", json={"owner_id": str(world.viewer.id)})
    for response in (verify, assign):
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "auth.session_required"
    flush.assert_not_awaited()
    assert token_page.json()["verification"]["can_verify"] is False
    saved = (await world.editor.client.get(path)).json()["verification"]
    assert saved["state"] == "unverified"
    assert saved["owner_id"] is None


async def test_project_interval_and_opt_in_reset_on_other_peoples_edits(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.owner, world.general, level_rank=0)
    path = f"/pages/{page['id']}"
    client = world.owner.client
    project = f"/projects/{world.general}"

    assert (await client.patch(project, json={"verification_days": 60})).status_code == 422
    verify = (await client.post(f"{path}/verification")).json()["verification"]
    assert verify["owner_id"] == str(world.owner.id)
    assert (await world.editor.client.patch(path, json={"title": "First edit"})).json()[
        "verification"
    ]["state"] == "verified"

    changed = await client.patch(
        project, json={"verification_days": 0, "verification_reset_on_edit": True}
    )
    assert changed.is_success, changed.text
    assert (await client.get(path)).json()["verification"]["expires_at"] == verify["expires_at"]
    assert (await client.post(f"{path}/verification")).json()["verification"]["expires_at"] is None
    assert (await client.patch(path, json={"title": "Owner edit"})).json()["verification"][
        "state"
    ] == "verified"

    state, body, snapshot = build(["Edited copy"])
    await service.store_content(
        db,
        uuid.UUID(page["id"]),
        state=state,
        snapshot=snapshot,
        text=body,
        editor_id=world.editor.id,
    )
    await db.commit()
    saved = (await client.get(path)).json()["verification"]
    assert saved["state"] == "unverified"
    assert saved["verified_at"] is None
    assert saved["owner_id"] == str(world.owner.id)

    await client.post(f"{path}/verification")
    renamed = await world.editor.client.patch(path, json={"title": "Second edit"})
    assert renamed.json()["verification"]["state"] == "unverified"


async def test_expiry_is_listed_and_notifies_only_the_owner_once(
    db: AsyncSession, world: World
) -> None:
    page = await create(world.owner, world.general, "Shared policy", level_rank=0)
    hidden = await create(world.owner, world.secret, "Private policy", level_rank=30)
    path = f"/pages/{page['id']}"
    client = world.owner.client
    await client.put(f"{path}/owner", json={"owner_id": str(world.editor.id)})
    assert (await client.post(f"{path}/verification")).is_success
    assert (await client.post(f"/pages/{hidden['id']}/verification")).is_success
    await expire(db, page["id"])
    await expire(db, hidden["id"])

    # Reads reflect the expiry immediately, before the notification job runs.
    assert (await world.viewer.client.get(path)).json()["verification"]["state"] == "expired"
    health = await world.editor.client.get(f"/workspaces/{world.acme}/health/stale-pages")
    [item] = health.json()["items"]
    assert (item["page_id"], item["verification_state"]) == (page["id"], "expired")
    assert health.json()["total"] == 1

    assert await verification.notify_expired(db) == 2
    await db.commit()
    assert await verification.notify_expired(db) == 0
    await db.commit()
    [notice] = (await centre(world.editor))["items"]
    assert notice["kind"] == "page_verification_expired"
    assert notice["place"] == "Shared policy"
    assert notice["path"].endswith(path)
    assert await total(world.viewer) == 0

    # The title and unread count disappear as soon as the recipient loses clearance.
    await db.execute(update(Page).where(Page.id == uuid.UUID(page["id"])).values(level_rank=30))
    await db.commit()
    assert (await centre(world.editor))["items"] == []
    assert await total(world.editor) == 0
    await db.execute(update(Page).where(Page.id == uuid.UUID(page["id"])).values(level_rank=0))
    await db.commit()

    assert (await client.put(f"{path}/owner", json={"owner_id": str(world.viewer.id)})).is_success
    assert await total(world.editor) == 0
    assert await verification.notify_expired(db) == 1
    await db.commit()
    assert await total(world.viewer) == 1

    await open_thread(world.owner, page["id"], [comment_mention(world.viewer)])
    for owner in (world.editor, world.viewer):
        assert (await client.put(f"{path}/owner", json={"owner_id": str(owner.id)})).is_success
    assert await verification.notify_expired(db) == 1
    await db.commit()
    notices = (await centre(world.viewer))["items"]
    assert len(notices) == 2
    assert await total(world.viewer) == 2

    renewed = await world.viewer.client.post(f"{path}/verification")
    assert renewed.json()["verification"]["state"] == "verified"
    inbox = await centre(world.viewer, limit=1)
    assert not inbox["has_more"]
    assert [item["kind"] for item in inbox["items"]] == ["comment_mention"]
    assert inbox["unread_count"] == await total(world.viewer) == 1
    health = await world.editor.client.get(f"/workspaces/{world.acme}/health/stale-pages")
    assert health.json()["items"] == []


async def test_search_ask_and_mcp_use_current_verification(
    api: Api, db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = install_models(monkeypatch)
    client = world.owner.client
    pages = {
        state: await create(world.owner, world.general, title, level_rank=rank)
        for state, title, rank in (
            ("expired", "Falcon nest", 0),
            ("verified", "Falcon guide", 0),
            ("unverified", "Falcon drafts", 0),
            ("hidden", "Falcon confidential", 30),
        )
    }
    for page in pages.values():
        await settle(page["id"], ["Falcon nesting habitat includes the north tower."])
    await run_jobs()
    for state in ("expired", "verified", "hidden"):
        assert (await client.post(f"/pages/{pages[state]['id']}/verification")).is_success
    await expire(db, pages["expired"]["id"])

    viewer = world.viewer.client
    hits = (await search(viewer, "falcon"))["hits"]
    suggestions = (await viewer.get("/search/suggest", params={"q": "Falcon"})).json()["items"]
    expected = {page["id"]: state for state, page in pages.items() if state != "hidden"}
    for entries in (hits, suggestions):
        assert {entry["page_id"]: entry["page_verification"] for entry in entries} == expected

    chat.reply = "Falcons nest there [1, 2, 3]."
    turn = await ask(viewer, "Falcon nest", workspace_id=world.acme)
    sources = turn["sources"]
    assert sources[0]["page_id"] == pages["verified"]["id"]
    assert {source["page_id"]: source["verification_state"] for source in sources} == expected

    detail = f"/ask/conversations/{turn['conversation_id']}"
    await expire(db, pages["verified"]["id"])
    saved = (await viewer.get(detail)).json()
    assert saved["turns"][0]["sources"][0]["verification_state"] == "expired"

    _, token = await api.token(world.viewer, read_only=True)
    async with connect(token["token"]) as mcp:
        result = await ok(mcp, "ask", question="Falcon nest", project_id=world.general)
    assert result.data["outcome"] == "answered"
    assert result.data["unverified_sources_only"] is True
    assert result.data["sources"][0]["verification_state"] == "expired"
    assert "relies only on unverified or expired sources" in result.text


async def test_ineligible_owner_leaves_expiry_pending_without_starving_next_page(
    db: AsyncSession, world: World, monkeypatch
) -> None:
    monkeypatch.setattr(verification, "EXPIRY_BATCH", 1)
    first = await create(world.owner, world.general, "Earlier policy", level_rank=0)
    second = await create(world.owner, world.general, "Later policy", level_rank=0)
    for page, owner in ((first, world.editor), (second, world.viewer)):
        path = f"/pages/{page['id']}"
        assert (
            await world.owner.client.put(path + "/owner", json={"owner_id": str(owner.id)})
        ).is_success
        assert (await world.owner.client.post(path + "/verification")).is_success
        await expire(db, page["id"])
    first_id = uuid.UUID(first["id"])
    await db.execute(update(Page).where(Page.id == first_id).values(level_rank=30))
    assert await verification.notify_expired(db) == 1
    await db.commit()
    assert await total(world.viewer) == 1
    assert await db.scalar(select(Page.verification_notified_at).where(Page.id == first_id)) is None
    await db.execute(update(Page).where(Page.id == first_id).values(level_rank=0))
    assert await verification.notify_expired(db) == 1
    await db.commit()
    assert await total(world.editor) == 1
    # Recover if the delivery already exists but its marker is missing.
    await db.execute(update(Page).where(Page.id == first_id).values(verification_notified_at=None))
    assert await verification.notify_expired(db) == 1
    await db.commit()
    assert await verification.notify_expired(db) == 0
    assert await total(world.editor) == 1
