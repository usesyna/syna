"""A private document keeps the same audience in the tree and wherever it is used."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from syna.ask import provenance
from syna.config import get_settings
from syna.memory import service as memory
from syna.pages import privacy
from syna.pages.models import Page
from syna.search import service as search_service

from . import test_exports as exports
from . import test_favourites as favourites
from . import test_notifications as notices
from . import test_sharing as sharing
from .automation_support import create_rule, only_defaults, run_due, runs_of, waiting_jobs
from .mcp_support import call, connect, ok
from .search_support import install_embeddings, run_jobs, search
from .test_graph import around, overview
from .test_page_memory import mirror_of, settle
from .test_pages import create, write
from .test_stale_pages import age, stale


async def change(actor, page, mode, *, expect=200, confirm=True, members=()):
    response = await actor.client.put(
        f"/pages/{page['id']}/privacy",
        json={
            "mode": mode,
            "confirm": confirm,
            "member_ids": [str(person.id) for person in members],
        },
    )
    assert response.status_code == expect, response.text
    return response.json()


async def test_private_subtree_across_read_paths(api, world, db, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    install_embeddings(monkeypatch)
    author, other = world.editor, world.owner
    parent = await create(author, world.general, "Handbook")
    draft = await create(author, world.general, "Falcon", parent_id=parent["id"])
    child = await create(author, world.general, "Chick", parent_id=draft["id"])
    await settle(draft["id"], ["Falcon draft", ("mention", parent["id"])])
    mirror = await mirror_of(db, draft["id"])
    fact = await memory.create_fact(
        db, author.principal, body="Falcon evidence", evidence_ids=[mirror.id]
    )
    await db.commit()
    await run_jobs()
    await favourites.add(other, world.acme, "page", draft["id"])
    await notices.open_thread(author, draft["id"], [notices.comment_mention(other)])
    assert await notices.total(other) == 1
    await sharing.allow(world)
    link = await sharing.publish(other, parent["id"], include_subpages=True)
    token = link["link"]["token"]
    archive = await exports.build(await exports.request(other, world.acme))
    await exports.download(other, archive)
    assert (await search(other.client, "falcon"))["hits"]
    preview = await change(author, draft, "author", confirm=False)
    assert str(other.id) in {p["user_id"] for p in preview["lost"]}
    assert (await other.client.get(f"/pages/{draft['id']}")).status_code == 200
    await change(author, draft, "author")
    for page in (draft, child):
        for suffix in ("", "/children", "/content", "/revisions", "/backlinks", "/privacy"):
            assert (await other.client.get(f"/pages/{page['id']}{suffix}")).status_code == 404
    assert (await other.client.get(f"/pages/{parent['id']}/children")).json() == []
    assert not (await other.client.get(f"/pages/{parent['id']}")).json()["has_children"]
    assert (await other.client.get(f"/pages/{parent['id']}/backlinks")).json() == []
    mine = f"/projects/{world.general}/private-pages"
    assert (await other.client.get(mine)).json() == []
    assert {p["id"] for p in (await author.client.get(mine)).json()} == {draft["id"], child["id"]}
    assert not await favourites.favourites(other, world.acme)
    assert not await notices.total(other)
    assert not (await notices.centre(other))["items"]
    assert (await other.client.get(f"/memory/items/{fact.id}")).status_code == 404
    assert not (await search(other.client, "falcon"))["hits"]
    assert not await search_service.retrieve(db, other.principal, "falcon", within_ceiling=False)
    assert await search_service.retrieve(db, author.principal, "falcon", within_ceiling=False)
    await around(other, world, "page:" + draft["id"], expect=404)
    assert draft["id"] not in str(await overview(other, world.acme))
    await age(db, draft, 200)
    assert (await stale(other, f"/projects/{world.general}/health/stale-pages"))["total"] == 0
    assert draft["id"] not in (await sharing.read(other.client, token)).text
    await exports.download(other, archive, expect=404)
    clean = await exports.download(
        other, await exports.build(await exports.request(other, world.acme))
    )
    assert all("falcon" not in path.lower() for path in clean.namelist())
    for actor, allowed in ((author, True), (other, False)):
        _, credential = await api.token(actor, read_only=True)
        async with connect(credential["token"]) as client:
            result = await call(client, "get_page", id=draft["id"])
            if allowed:
                assert result.data["page"]["title"] == "Falcon"
            else:
                assert result.error["code"] == "page.not_found"
                listing = await ok(client, "list_pages", parent_id=parent["id"])
                assert draft["id"] not in str(listing.data)


async def test_create_share_clearance_and_departure(world, db):
    author = world.editor
    page = await create(author, world.general, "Notes", private=True)
    assert page["private"]
    child = await create(author, world.general, "Subpage", parent_id=page["id"])
    assert child["private"]
    await change(author, page, "members", members=[world.viewer], expect=422)
    await change(author, page, "members", members=[world.admin])
    assert (await world.admin.client.get(f"/pages/{child['id']}")).status_code == 200
    await change(world.admin, page, "project", expect=403)
    await change(author, page, "members")
    assert (await world.admin.client.get(f"/pages/{child['id']}")).status_code == 404
    await change(author, page, "project")
    assert not (await world.admin.client.get(f"/pages/{child['id']}")).json()["private"]
    await change(author, page, "author")
    await change(author, page, "members", members=[world.admin])
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{author.id}")
    assert removed.status_code == 204
    assert (await world.admin.client.get(f"/pages/{page['id']}")).status_code == 404
    stamp = select(Page.trashed_at).where(Page.id == uuid.UUID(page["id"]))
    await privacy.trash_closed(db, datetime.now(UTC) + timedelta(days=29))
    assert await db.scalar(stamp) is None
    await privacy.trash_closed(db, datetime.now(UTC) + timedelta(days=31))
    assert await db.scalar(stamp) is not None


async def test_admin_choice_and_content_free_notice(world):
    page = await create(world.editor, world.general, "Secret label")
    await change(world.admin, page, "author")
    assert (await world.admin.client.get(f"/pages/{page['id']}")).status_code == 404
    await change(world.editor, page, "project")
    await change(world.admin, page, "self")
    assert (await world.editor.client.get(f"/pages/{page['id']}")).status_code == 404
    [notice] = (await notices.centre(world.editor))["items"]
    assert notice["kind"] == "page_made_private"
    assert notice["place"] is notice["excerpt"] is None
    assert page["title"] not in str(notice)
    assert page["id"] not in str(notice)


async def test_private_upload_move_and_copy_keep_the_page_closed(world):
    author = world.editor
    page = await create(author, world.general, "Private note", private=True)
    parent = await create(author, world.general, "Shared folder")
    url = f"/pages/{page['id']}"
    moved = await author.client.post(f"{url}/move", json={"parent_id": parent["id"]})
    assert moved.status_code == 200, moved.text
    assert (await world.owner.client.get(url)).status_code == 404
    copied = await author.client.post(f"{url}/duplicate", json={"include_subpages": False})
    assert copied.status_code == 409
    for actor, expected in [(author, 409), (world.owner, 404)]:
        result = await actor.client.post(
            f"/projects/{world.general}/attachments",
            files={"file": ("private.txt", b"content", "text/plain")},
            data={"page_id": page["id"]},
        )
        assert result.status_code == expected
    files = await world.owner.client.get(f"/projects/{world.general}/attachments")
    assert files.json() == []


async def test_import_report_and_audit_follow_privacy(api, world, monkeypatch, tmp_path):
    from .documents import make_zip
    from .test_imports import run_import

    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    result = await run_import(
        world.editor, world.general, make_zip({"Draft.md": "# Draft\n\nPrivate notes"})
    )
    root = {"id": result["root_page_id"]}
    await change(world.admin, root, "self")
    report = await world.editor.client.get(f"/imports/{result['id']}")
    assert report.json()["details_hidden"]
    assert report.json()["report"] is None
    assert await api.audit(world.owner, world.acme, action="page.change_privacy") == []
    assert len(await api.audit(world.admin, world.acme, action="page.change_privacy")) == 1


async def test_whiteboard_card_cannot_resolve_private_page(world):
    from .test_whiteboard_cards import board, card, cards_of, draw

    target = await create(world.editor, world.general, "Private note", private=True)
    host = await board(world.editor, world.general, "Sketch")
    await draw(world.editor, host, card("page", target["id"]))
    own = await cards_of(world.editor.client, host)
    hidden = await cards_of(world.owner.client, host)
    assert own["cards"][0]["title"] == "Private note"
    assert hidden["cards"][0]["title"] is None
    assert hidden["cards"][0]["state"] == "restricted"


async def test_privatizing_a_source_withholds_earlier_ask_turns_and_queued_rules(world, db):
    await only_defaults(world.acme)
    page = await create(world.editor, world.general, "Draft")
    page_id = uuid.UUID(page["id"])
    rule = await create_rule(
        world.owner,
        world.acme,
        name="Summarise edited pages",
        project_id=world.general,
        trigger={"type": "page", "page_id": page["id"]},
        action={"type": "summarise", "min_chars": 1},
    )
    await write(world.editor, page, "First draft")
    assert any(rule["id"] in job["queueing_lock"] for job in await waiting_jobs())
    turn = provenance.Provenance()
    turn.note(provenance.source_of(await db.get(Page, page_id)))
    await change(world.editor, page, "author")
    reread = await provenance.recheck(db, world.owner.principal, turn)
    assert reread.unreadable == {(provenance.SourceKind.PAGE, page_id)}
    await run_due()
    assert not await runs_of(rule["id"])
    await write(world.editor, page, "Private revision")
    assert not any(rule["id"] in job["queueing_lock"] for job in await waiting_jobs())
