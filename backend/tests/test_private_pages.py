"""A private document keeps the same audience in the tree and wherever it is used."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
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
from .automation_support import create_rule, only_defaults, rules, run_due, runs_of, waiting_jobs
from .mcp_support import call, connect, ok
from .search_support import install_embeddings, run_jobs, search
from .test_graph import around, overview
from .test_page_memory import mirror_of, settle
from .test_pages import create, write
from .test_stale_pages import age, stale


@pytest.fixture
async def tree_sharing_clearance(world):
    # Whole-tree sharing requires clearance at every configured level.
    for actor in (world.editor, world.admin):
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{actor.id}", json={"clearance_rank": 30}
        )
        assert response.status_code == 200


async def change(actor, page, mode, *, expect=200, confirm=True, members=()):
    token = None
    if mode == "project" and confirm and expect == 200:
        token = (await change(actor, page, mode, confirm=False))["preview_token"]
    response = await actor.client.put(
        f"/pages/{page['id']}/privacy",
        json={
            "mode": mode,
            "preview_token": token,
            "confirm": confirm,
            "member_ids": [str(person.id) for person in members],
        },
    )
    assert response.status_code == expect, response.text
    return response.json()


@pytest.mark.usefixtures("tree_sharing_clearance")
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


@pytest.mark.usefixtures("tree_sharing_clearance")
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


@pytest.mark.usefixtures("tree_sharing_clearance")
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


@pytest.mark.usefixtures("tree_sharing_clearance")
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
    assert hidden == {"cards": [], "truncated": False}
    scene = await world.owner.client.get(f"/whiteboards/{host['id']}/scene")
    assert target["id"] not in scene.text


@pytest.mark.usefixtures("tree_sharing_clearance")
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
    assert rule["id"] not in str(await rules(world.owner, world.acme))
    reread = await provenance.recheck(db, world.owner.principal, turn)
    assert reread.unreadable == {(provenance.SourceKind.PAGE, page_id)}
    await run_due()
    assert not await runs_of(rule["id"])
    await write(world.editor, page, "Private revision")
    assert not any(rule["id"] in job["queueing_lock"] for job in await waiting_jobs())


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_purging_private_evidence_retires_the_fact(world, db):
    private = await create(world.owner, world.general, "Personal", private=True)
    shared = await create(world.editor, world.general, "Public")
    evidence = [await mirror_of(db, p["id"]) for p in (private, shared)]
    fact = await memory.create_fact(
        db,
        world.owner.principal,
        body="Private conclusion",
        evidence_ids=[item.id for item in evidence],
    )
    await db.commit()
    assert (await world.owner.client.delete(f"/pages/{private['id']}")).status_code == 204
    assert (await world.owner.client.post(f"/pages/{private['id']}/purge")).status_code == 204
    await change(world.editor, shared, "author")
    for actor in (world.editor, world.owner):
        assert (await actor.client.get(f"/memory/items/{fact.id}")).status_code == 404


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_saved_artifacts_close_with_the_source_after_the_conversation_is_deleted(
    world, api, db
):
    from .database_support import create_database, titles
    from .test_ask_proposals import _apply, _conversation, _propose

    actor = world.editor
    source = await create(actor, world.general, "Draft", level_rank=10)
    conversation = await _conversation(db, actor, world.acme)
    database = await create_database(actor, world.general, level_rank=10)
    artifacts = []
    for tool, args in [
        (
            "create_page",
            {"project_id": world.general, "title": "Answer", "markdown": "Source detail"},
        ),
        (
            "create_rows",
            {"database_id": database["id"], "rows": [{"title": "Task", "body": "Source detail"}]},
        ),
    ]:
        proposal = await _propose(
            actor, conversation, tool, args, [(Page, uuid.UUID(source["id"]))]
        )
        applied = await _apply(actor, conversation, proposal.proposal.id)
        assert applied.status_code == 200, applied.text
        result = applied.json()["result"]
        artifacts.append(result["page"]["id"] if tool == "create_page" else result["rows"][0]["id"])
    assert (await actor.client.delete(f"/ask/conversations/{conversation.id}")).status_code == 204
    await change(actor, source, "author")
    reader = await api.join(
        world.owner, world.acme, "later@example.com", role="viewer", clearance_rank=10
    )
    assert await titles(reader, database) == []
    for page_id in artifacts:
        assert (await reader.client.get(f"/pages/{page_id}/content")).status_code == 404


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_content_reads_use_the_authorized_snapshot(world, db):
    from fastapi import HTTPException

    from syna.pages import router, service
    from syna.sharing import service as public

    page = await create(world.editor, world.general, "Public")
    await write(world.editor, page, "Earlier version")
    await sharing.allow(world)
    published = await sharing.publish(world.owner, page["id"])
    token = published["link"]["token"]
    opened = await public.open_link(db, token)
    found = await service.get_page(db, world.owner.principal, uuid.UUID(page["id"]))
    await change(world.editor, page, "author")
    await write(world.editor, page, "Later private version")
    assert "Later private version" not in str(
        await public.render(db, opened, opened.publication.page_ids, token)
    )
    with pytest.raises(HTTPException) as error:
        await router._content(db, found)
    assert error.value.status_code == 404


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_project_confirmation_expires_when_clearance_changes(world):
    page = await create(world.editor, world.general, "Private", private=True, level_rank=10)
    preview = await change(world.editor, page, "project", confirm=False)
    assert str(world.viewer.id) not in {p["user_id"] for p in preview["gained"]}
    raised = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.viewer.id}", json={"clearance_rank": 10}
    )
    assert raised.status_code == 200
    result = await world.editor.client.put(
        f"/pages/{page['id']}/privacy",
        json={"mode": "project", "confirm": True, "preview_token": preview["preview_token"]},
    )
    assert result.status_code == 409
    assert (await world.viewer.client.get(f"/pages/{page['id']}")).status_code == 404
    await change(world.editor, page, "project")
    assert (await world.viewer.client.get(f"/pages/{page['id']}")).status_code == 200


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_private_mentions_vanish_from_snapshots_publication_mcp_and_export(
    api, world, monkeypatch, tmp_path
):
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    actor = world.editor
    host = await create(actor, world.general, "Guide")
    target = await create(actor, world.general, "Private topic", parent_id=host["id"])
    await settle(host["id"], ["See also ", ("mention", target["id"])])
    await sharing.allow(world)
    link = await sharing.publish(world.owner, host["id"], include_subpages=True)
    await change(actor, target, "author")
    for suffix in ("content", "references"):
        response = await world.owner.client.get(f"/pages/{host['id']}/{suffix}")
        assert response.status_code == 200
        assert target["id"] not in response.text
    served = await sharing.read(world.owner.client, link["link"]["token"])
    assert served.status_code == 200
    assert "mentionPlaceholder" not in str(served.json()["content"])
    _, credential = await api.token(world.owner, read_only=True)
    async with connect(credential["token"]) as client:
        shown = await ok(client, "get_page", id=host["id"])
        assert shown.data["mentions"] == []
        assert target["id"] not in shown.dump()
    archive = await exports.download(
        world.owner, await exports.build(await exports.request(world.owner, world.acme))
    )
    [guide] = [n for n in archive.namelist() if n.endswith("Guide.md")]
    body = archive.read(guide)
    assert target["id"].encode() not in body
    assert b"(not included in this export)" not in body


async def test_subtree_preview_and_copy_do_not_reveal_a_private_child(api, world):
    roots = [await create(world.editor, world.general, name) for name in ("A", "B")]
    hidden = await create(
        world.owner, world.general, "Hidden", parent_id=roots[1]["id"], private=True
    )
    lab = await api.create_project(world.owner, world.acme, "Lab")
    results = []
    for page in roots:
        copy = await world.editor.client.post(
            f"/pages/{page['id']}/duplicate", json={"include_subpages": True}
        )
        assert copy.status_code == 201, copy.text
        assert copy.json()["copied_pages"] == 1
        move = await world.editor.client.post(
            f"/pages/{page['id']}/move",
            json={"project_id": lab["id"], "parent_id": None, "dry_run": True},
        )
        results.append((move.status_code, move.json()))
    assert results[0] == results[1]
    assert results[0][0] == 403
    granted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 30}
    )
    assert granted.status_code == 200
    for page in roots:
        url = f"/pages/{page['id']}/move"
        args = {"project_id": lab["id"], "parent_id": None}
        preview = await world.editor.client.post(url, json={**args, "dry_run": True})
        assert preview.status_code == 200, preview.text
        assert preview.json()["move_change"]["items"] == 1
        applied = await world.editor.client.post(url, json={**args, "confirm_widening": True})
        assert applied.status_code == 200, applied.text
    stayed = (await world.owner.client.get(f"/pages/{hidden['id']}")).json()
    assert (stayed["parent_id"], stayed["project_id"]) == (None, world.general)


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_cursors_require_a_still_visible_source(world):
    page = await create(world.editor, world.general, "Source")
    thread = await notices.open_thread(
        world.editor, page["id"], [notices.comment_mention(world.owner)]
    )
    [notice] = (await notices.centre(world.owner))["items"]
    await change(world.editor, page, "author")
    for url, param, cursor in [
        ("/comment-threads/mine", "cursor", thread["id"]),
        ("/notifications", "before", notice["id"]),
    ]:
        hidden = await world.owner.client.get(url, params={param: cursor})
        missing = await world.owner.client.get(url, params={param: str(uuid.uuid4())})
        assert hidden.status_code == missing.status_code == 404
        assert hidden.json() == missing.json()
    assert (await world.owner.client.get("/comment-threads/mine")).json()["next_cursor"] is None


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_duplicate_saved_row_and_independent_child_follow_withdrawal(world, db):
    from .database_support import create_database, create_row
    from .test_ask_proposals import _apply, _conversation, _propose

    actor = world.editor
    source = await create(actor, world.general, "Source")
    database = await create_database(actor, world.general)
    conversation = await _conversation(db, actor, world.acme)
    proposal = await _propose(
        actor,
        conversation,
        "create_rows",
        {"database_id": database["id"], "rows": [{"title": "Task", "body": "Copied detail"}]},
        [(Page, uuid.UUID(source["id"]))],
    )
    applied = await _apply(actor, conversation, proposal.proposal.id)
    assert applied.status_code == 200, applied.text
    row = applied.json()["result"]["rows"][0]
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import delete

    from syna.pages.models import ContentDependency

    copied = await actor.client.post(f"/database-rows/{row['id']}/duplicate")
    assert copied.status_code == 201, copied.text
    await db.execute(
        delete(ContentDependency).where(
            ContentDependency.target_id == uuid.UUID(copied.json()["id"])
        )
    )
    child = await create(actor, world.general, "Independent child", parent_id=row["id"])
    independent = await create_row(actor, database, "Independent row")
    await db.commit()
    await change(actor, source, "author")
    migration = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("547263946591")
    await migration.module._recover(await db.connection())
    await db.commit()
    assert (await world.owner.client.get(f"/database-rows/{independent['id']}")).status_code == 200
    for row_id in (row["id"], copied.json()["id"]):
        assert (await world.owner.client.get(f"/database-rows/{row_id}")).status_code == 404
    visible = await world.owner.client.get(f"/pages/{child['id']}")
    assert visible.json()["parent_id"] is None


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_what_was_added_from_a_source_goes_with_it_and_what_was_made_from_it_closes(
    world, db
):
    from .database_support import create_database, create_row
    from .test_ask_proposals import _apply, _conversation, _propose

    actor = world.editor
    original = await create(actor, world.general, "Input")
    cited = await create(actor, world.general, "Citation")
    evidence = await mirror_of(db, cited["id"])
    page = await create(actor, world.general, "Existing page")
    row = await create_row(actor, await create_database(actor, world.general))
    conversation = await _conversation(db, actor, world.acme)
    for tool, args in [
        ("update_page", {"id": page["id"], "mode": "append", "markdown": "Inserted detail"}),
        (
            "update_row",
            {"row_id": row["id"], "base_version": row["version"], "title": "Derived task"},
        ),
        ("add_fact", {"text": "Derived fact", "evidence_ids": [str(evidence.id)]}),
    ]:
        proposed = await _propose(
            actor, conversation, tool, args, [(Page, uuid.UUID(original["id"]))]
        )
        applied = await _apply(actor, conversation, proposed.proposal.id)
        assert applied.status_code == 200, applied.text
    fact_id = applied.json()["result"]["item"]["id"]
    await change(actor, original, "author")
    assert (await world.owner.client.get(f"/memory/items/{fact_id}")).status_code == 404
    # The page and the row were there before: they stay, without what came from the source.
    stays = await world.owner.client.get(f"/pages/{page['id']}")
    assert stays.status_code == 200, stays.text
    assert "Inserted detail" not in stays.text
    stays = await world.owner.client.get(f"/database-rows/{row['id']}")
    assert stays.status_code == 200, stays.text
    assert "Derived task" not in stays.text


async def test_saved_page_refuses_lowering_wider_move_and_publication(world, db):
    from .test_ask_proposals import _apply, _conversation, _propose

    actor = world.owner
    original = await create(actor, world.secret, "Input", level_rank=20)
    conversation = await _conversation(db, actor, world.acme)
    proposal = await _propose(
        actor,
        conversation,
        "create_page",
        {
            "project_id": world.secret,
            "level_rank": 20,
            "title": "Summary",
        },
        [(Page, uuid.UUID(original["id"]))],
    )
    applied = await _apply(actor, conversation, proposal.proposal.id)
    assert applied.status_code == 200, applied.text
    page_id = applied.json()["result"]["page"]["id"]
    url = f"/pages/{page_id}"
    for response in [
        await actor.client.put(f"{url}/level", json={"level_rank": 10, "confirm_lowering": True}),
        await actor.client.post(
            f"{url}/move",
            json={"project_id": world.general, "parent_id": None, "confirm_widening": True},
        ),
    ]:
        assert response.status_code == 409, response.text
    await sharing.allow(world)
    await sharing.preview(actor, page_id, expect=403)


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_comment_queries_recheck_a_thread_after_revocation(world, db, monkeypatch):
    from syna.comments import service

    from .test_comments import open_thread, reply, text

    page = await create(world.editor, world.general, "Discussion")
    thread_id = (await open_thread(world.owner, page["id"]))["thread"]["id"]
    thread, target = await service.get_thread(db, world.owner.principal, uuid.UUID(thread_id))
    original = service._readable_targets

    async def restrict(*args):
        found = await original(*args)
        if found:
            await change(world.editor, page, "author")
            await reply(world.editor, thread_id, text("Restricted reply"))
        return found

    monkeypatch.setattr(service, "_readable_targets", restrict)
    mine = await world.owner.client.get("/comment-threads/mine")
    assert mine.status_code == 200, mine.text
    assert "Restricted reply" not in mine.text
    comments, _ = await service.list_comments(
        db, world.owner.principal, thread, after=None, limit=20
    )
    assert not comments
    detail, _ = await service.thread_out(db, world.owner.principal, thread, target)
    assert not detail.comments
    assert not detail.comment_count


async def test_revoked_link_cannot_read_a_new_version(world, db):
    from syna.sharing import service

    page = await create(world.owner, world.general, "Public")
    await sharing.allow(world)
    token = (await sharing.publish(world.owner, page["id"]))["link"]["token"]
    opened = await service.open_link(db, token)
    assert (await world.owner.client.delete(f"/pages/{page['id']}/public-link")).status_code == 204
    await write(world.owner, page, "Later body")
    assert await service._publication(db, opened.link) is None


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_stalled_room_delivery_releases_revocation(world, monkeypatch):
    import asyncio

    from syna.auth.principal import SESSION_COOKIE
    from syna.pages import realtime
    from syna.realtime.tickets import Caller

    page = await create(world.editor, world.general, "Room")
    room = await realtime.rooms._load(uuid.UUID(page["id"]))
    caller = Caller(cookie=world.owner.client.cookies[SESSION_COOKIE])
    started = asyncio.Event()

    class Socket:
        async def send_bytes(self, packet):
            started.set()
            await asyncio.Event().wait()

    connection = realtime.Connection(Socket(), world.owner.id, True)
    connection.checked.set()
    connection.send(bytes([1, 0]))
    monkeypatch.setattr(realtime, "SEND_TIMEOUT_SECONDS", 0.1)
    send = asyncio.create_task(realtime._send(connection, room, caller))
    await asyncio.wait_for(started.wait(), 3)
    await asyncio.wait_for(change(world.editor, page, "author"), 3)
    await send
    assert connection.close_code == 1013


async def test_hidden_parent_is_omitted_from_metadata_and_archive(world, db, tmp_path, monkeypatch):
    from sqlalchemy import update

    from syna.whiteboards.models import Whiteboard

    from .test_whiteboards import create as create_board

    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    parent = await create(world.editor, world.general, "Parent", private=True)
    child = await create(world.editor, world.general, "Independent")
    await db.execute(
        update(Page)
        .where(Page.id == uuid.UUID(child["id"]))
        .values(parent_id=uuid.UUID(parent["id"]))
    )
    board = await create_board(world.editor, world.general)
    await db.execute(
        update(Whiteboard)
        .where(Whiteboard.id == uuid.UUID(board["id"]))
        .values(parent_page_id=uuid.UUID(parent["id"]))
    )
    await db.commit()
    assert (await world.owner.client.get(f"/pages/{child['id']}")).json()["parent_id"] is None
    assert (await world.owner.client.get(f"/whiteboards/{board['id']}")).json()[
        "parent_page_id"
    ] is None
    archive = await exports.download(
        world.owner, await exports.build(await exports.request(world.owner, world.acme))
    )
    assert all(parent["id"].encode() not in archive.read(path) for path in archive.namelist())


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_historical_rule_and_run_audit_follows_page_visibility(api, world, db):
    from syna import events
    from syna.audit.models import AuditEvent
    from syna.automations.models import AutomationRun, RunStatus

    page = await create(world.editor, world.general, "Page")
    rule = await create_rule(
        world.editor,
        world.acme,
        name="Confidential rule name",
        project_id=world.general,
        trigger={"type": "page", "page_id": page["id"]},
        action={"type": "summarise", "min_chars": 1},
    )
    run = AutomationRun(
        workspace_id=uuid.UUID(world.acme),
        rule_id=uuid.UUID(rule["id"]),
        target_type="page",
        target_id=uuid.UUID(page["id"]),
        input_ids=[],
        trigger="page",
        dedupe_key="historical",
        status=RunStatus.SUCCEEDED,
    )
    db.add(run)
    await db.flush()
    await events.emit(
        db,
        "automation_rule.run",
        workspace_id=run.workspace_id,
        target_type="automation_rule",
        target_id=run.rule_id,
        metadata={"run_id": run.id, "read": 3},
    )
    await db.commit()
    assert await api.audit(world.owner, world.acme, action="automation_rule.run")
    created = await db.scalar(
        select(AuditEvent.details).where(
            AuditEvent.target_id == rule["id"], AuditEvent.action == "automation_rule.create"
        )
    )
    assert "name" not in created
    await change(world.editor, page, "author")
    for action in ("automation_rule.run", "automation_rule.create"):
        assert rule["id"] not in str(await api.audit(world.owner, world.acme, action=action))


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_sourced_note_board_and_message_follow_withdrawal(world, db):
    from .messaging import open_direct
    from .test_ask_proposals import _apply, _conversation, _propose

    actor = world.editor
    source = await create(actor, world.general, "Working notes")
    turn = await _conversation(db, actor, world.acme)

    async def apply(tool, args):
        proposal = await _propose(actor, turn, tool, args, [(Page, uuid.UUID(source["id"]))])
        applied = await _apply(actor, turn, proposal.proposal.id)
        assert applied.status_code == 200, applied.text
        return applied.json()["result"]

    text = "Source dependent detail"
    note = (await apply("create_note", {"project_id": world.general, "text": text}))["item"]["id"]
    board = (
        await apply("create_whiteboard", {"project_id": world.general, "title": text, "icon": "🔐"})
    )["whiteboard"]["id"]
    assert (await actor.client.get(f"/whiteboards/{board}")).json()["icon"] == "🔐"
    await apply(
        "add_whiteboard_elements",
        {"whiteboard_id": board, "elements": [{"kind": "text", "text": text, "x": 0, "y": 0}]},
    )
    group = await open_direct(actor, world.acme, world.owner)
    await apply("post_message", {"conversation_id": group["id"], "text": text})
    from .test_whiteboards import PNG, preview_params

    scene = (await actor.client.get(f"/whiteboards/{board}/scene")).json()
    preview = f"/whiteboards/{board}/preview"
    upload = {
        "params": preview_params(scene),
        "content": PNG,
        "headers": {"Content-Type": "image/png"},
    }
    assert (await actor.client.put(preview, **upload)).status_code == 204
    await change(actor, source, "author")
    assert (await actor.client.put(preview, **upload)).status_code == 409
    assert (await world.owner.client.get(preview)).status_code == 404
    assert (await world.owner.client.get(f"/memory/items/{note}")).status_code == 404
    for url in (
        f"/whiteboards/{board}",
        f"/whiteboards/{board}/scene",
        f"/conversations/{group['id']}/messages",
    ):
        response = await world.owner.client.get(url)
        assert response.status_code == 200, response.text
        assert text not in response.text
    assert (await world.owner.client.get(f"/whiteboards/{board}")).json()["icon"] is None


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_migration_withdraws_existing_updates_from_a_revoked_source(world, db):
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import delete

    from syna.pages.models import ContentDependency

    from .test_ask_proposals import _apply, _conversation, _propose

    actor = world.editor
    source = await create(actor, world.general, "Source")
    page = await create(actor, world.general, "Existing")
    conversation = await _conversation(db, actor, world.acme)
    proposal = await _propose(
        actor,
        conversation,
        "update_page",
        {"id": page["id"], "mode": "append", "markdown": "Derived detail"},
        [(Page, uuid.UUID(source["id"]))],
    )
    applied = await _apply(actor, conversation, proposal.proposal.id)
    assert applied.status_code == 200, applied.text
    await db.execute(
        delete(ContentDependency).where(ContentDependency.target_id == uuid.UUID(page["id"]))
    )
    await db.commit()
    await change(actor, source, "author")
    assert (await world.owner.client.get(f"/pages/{page['id']}")).status_code == 200
    migration = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("afa05deda3c9")
    await migration.module._recover_writes(await db.connection())
    await db.commit()
    assert (await world.owner.client.get(f"/pages/{page['id']}")).status_code == 404


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_reads_of_rules_and_links_recheck_the_host(world, db, monkeypatch):
    from syna.automations import service as automations
    from syna.mcp import tools
    from syna.pages import references, service

    from .test_automations_living import add_block

    page = await create(world.editor, world.general, "Host")
    other = await create(world.editor, world.general, "Linked")
    await add_block(world.editor, page)
    reader = world.owner.principal
    page_id = uuid.UUID(page["id"])
    found = await service.get_page(db, reader, page_id)
    assert await automations.list_living_blocks(db, reader, page_id)
    await change(world.editor, page, "author")
    await settle(page_id, [("mention", other["id"])])
    from syna.errors import ApiError

    with pytest.raises(ApiError) as missing:
        await references.resolve(db, reader, found)
    assert missing.value.status_code == 404

    async def stale(*args, **kwargs):
        return found

    monkeypatch.setattr(service, "get_page", stale)
    monkeypatch.setattr(service, "find_page", stale)
    assert not await automations.list_living_blocks(db, reader, page_id)
    result = await tools.find_related(
        tools.Call(db, reader, None, "find_related"), tools.FindRelated(id=page_id)
    )
    assert other["id"] not in str(result)


async def test_public_body_rechecks_the_confirmer_in_its_query(world, db, monkeypatch):
    from syna.sharing import service

    page = await create(world.editor, world.general, "Published")
    await sharing.allow(world)
    token = (await sharing.publish(world.editor, page["id"]))["link"]["token"]
    opened = await service.open_link(db, token)
    publication = service.content.publication

    async def after_demotion(*args, **kwargs):
        demoted = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{world.editor.id}", json={"role": "viewer"}
        )
        assert demoted.status_code == 200
        await write(world.owner, page, "After demotion")
        return await publication(*args, **kwargs)

    monkeypatch.setattr(service.content, "publication", after_demotion)
    assert await service._publication(db, opened.link) is None


async def test_privacy_preview_does_not_reveal_a_higher_clearance_descendant(world):
    roots = [await create(world.editor, world.general, name) for name in ("A", "B")]
    await create(world.owner, world.general, "Hidden", parent_id=roots[1]["id"], level_rank=30)
    for confirm in (False, True):
        outcomes = [
            await change(world.editor, root, "author", confirm=confirm, expect=403)
            for root in roots
        ]
        assert outcomes[0] == outcomes[1]


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_withdrawing_a_copy_purges_its_owned_cover(world, monkeypatch, tmp_path):
    from .test_page_covers import attachment_status, patch, set_image

    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    author, admin = world.editor, world.admin
    source = await create(author, world.general, "Cover source", level_rank=0)
    original = (await set_image(author, source["id"]))["cover"]["attachment_id"]
    response = await author.client.post(f"/pages/{source['id']}/duplicate", json={})
    assert response.status_code == 201, response.text
    copy = response.json()
    attachment = copy["cover"]["attachment_id"]
    assert attachment != original
    assert await attachment_status(admin, attachment) == 200

    await patch(author, source["id"], cover=None)
    await change(author, source, "author")
    assert (await admin.client.get(f"/pages/{copy['id']}")).status_code == 404
    assert await attachment_status(admin, attachment) == 404
    archive = await exports.download(
        admin, await exports.build(await exports.request(admin, world.acme))
    )
    assert attachment not in archive.read("attachments/index.jsonl").decode()
    assert all(attachment not in name for name in archive.namelist())


@pytest.mark.usefixtures("tree_sharing_clearance")
@pytest.mark.parametrize("after_first_chunk", [False, True])
async def test_export_aborts_the_response_after_private_share_is_revoked(
    world, db, monkeypatch, tmp_path, after_first_chunk
):
    from syna.auth.principal import SESSION_COOKIE, principal_from_session_token
    from syna.exports import router, service

    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    author, reader = world.editor, world.owner
    page = await create(author, world.general, "Shared draft", private=True)
    await change(author, page, "members", members=[reader])
    archive = await exports.build(await exports.request(reader, world.acme))
    assert "Shared draft" in str((await exports.download(reader, archive)).namelist())
    reads = []
    closed = False

    async def chunks():
        nonlocal closed
        try:
            for chunk in (b"first", b"second"):
                reads.append(chunk)
                yield chunk
        finally:
            closed = True

    class Storage:
        async def open(self, key):
            return chunks()

    principal = await principal_from_session_token(db, reader.client.cookies[SESSION_COOKIE])
    monkeypatch.setattr(service, "get_storage", Storage)
    response = await router.download_export(uuid.UUID(archive["id"]), principal, db)
    assert "content-length" not in response.headers
    sent = []

    async def send(message):
        sent.append(message)
        revoke_on = "http.response.body" if after_first_chunk else "http.response.start"
        if message["type"] == revoke_on:
            await change(author, page, "members")

    with pytest.raises(PermissionError, match="Export download access was withdrawn"):
        await response.stream_response(send)
    assert sent[0]["status"] == 200
    assert sent[1:] == (
        [{"type": "http.response.body", "body": b"first", "more_body": True}]
        if after_first_chunk
        else []
    )
    assert reads == ([b"first"] if after_first_chunk else [])
    if after_first_chunk:
        assert closed


def _dependencies_migration():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(Config("alembic.ini")).get_revision("afa05deda3c9").module


async def test_recovering_a_pending_living_block_detach_keeps_independent_text(world, db):
    from syna.pages.models import ContentDependency

    from .test_automations_living import add_block

    author = world.editor
    page = await create(author, world.general, "Independent")
    await write(author, page, "Independent text")
    rule = await add_block(author, page)
    response = await author.client.post(f"/pages/{page['id']}/living-blocks/{rule['id']}/detach")
    assert response.status_code == 204, response.text

    await _dependencies_migration()._recover_writes(await db.connection())
    assert not await db.scalar(
        select(ContentDependency.id).where(ContentDependency.target_id == uuid.UUID(page["id"]))
    )
    await db.commit()
    response = await world.owner.client.get(f"/pages/{page['id']}/content")
    assert response.status_code == 200, response.text
    assert "Independent text" in response.text


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_legacy_subtree_copy_recovers_child_paths_at_duplicate_time(
    world, db, monkeypatch, tmp_path
):
    from sqlalchemy import delete

    from syna.pages.models import ContentDependency

    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")
    author, reader = world.editor, world.owner
    root = await create(author, world.general, "Source")
    child = await create(author, world.general, "Moved child", parent_id=root["id"])
    unmatched = await create(author, world.general, "Renamed after copy", parent_id=root["id"])
    response = await author.client.post(
        f"/pages/{root['id']}/duplicate", json={"include_subpages": True}
    )
    assert response.status_code == 201, response.text
    copy = response.json()
    children = (await author.client.get(f"/pages/{copy['id']}/children")).json()
    by_title = {page["title"]: uuid.UUID(page["id"]) for page in children}
    copied_child = by_title[child["title"]]
    copied_unmatched = by_title[unmatched["title"]]
    copy_id = uuid.UUID(copy["id"])
    await db.execute(
        delete(ContentDependency).where(
            ContentDependency.target_id.in_([copy_id, copied_child, copied_unmatched])
        )
    )
    await db.commit()

    moved = await author.client.post(f"/pages/{child['id']}/move", json={"parent_id": None})
    assert moved.status_code == 200, moved.text
    renamed = await author.client.patch(f"/pages/{unmatched['id']}", json={"title": "New title"})
    assert renamed.status_code == 200, renamed.text

    await _dependencies_migration()._recover_writes(await db.connection())
    actual = {
        target: set(sources)
        for target, sources in await db.execute(
            select(ContentDependency.target_id, ContentDependency.source_ids)
        )
    }
    assert actual[copied_child] == {uuid.UUID(child["id"])}
    assert actual[copied_unmatched] == {uuid.UUID(root["id"])}
    await db.commit()

    await change(author, child, "author")
    assert (await reader.client.get(f"/pages/{copied_child}")).status_code == 404
    assert (await reader.client.get(f"/pages/{copy_id}")).status_code == 200
    archive = await exports.download(
        reader, await exports.build(await exports.request(reader, world.acme))
    )
    assert all("Moved child" not in name for name in archive.namelist())


async def test_legacy_subtree_copy_tracks_all_same_path_sources(world, db):
    from sqlalchemy import delete

    from syna.pages.models import ContentDependency

    from .migration_support import run_migration

    author, reader = world.owner, world.editor
    root = await create(author, world.general, "Source")
    sources = [
        await create(author, world.general, "Same title", parent_id=root["id"]) for _ in range(2)
    ]
    branch = await create(author, world.general, "Other branch", parent_id=root["id"])
    vanished = await create(author, world.general, "Missing source", parent_id=branch["id"])
    await write(author, vanished, "Copied document")
    response = await author.client.post(
        f"/pages/{root['id']}/duplicate", json={"include_subpages": True}
    )
    assert response.status_code == 201, response.text
    copy = response.json()
    children = (await author.client.get(f"/pages/{copy['id']}/children")).json()
    ambiguous = {uuid.UUID(p["id"]) for p in children if p["title"] == "Same title"}
    [branch_copy] = [p for p in children if p["title"] == branch["title"]]
    [unmatched] = (await author.client.get(f"/pages/{branch_copy['id']}/children")).json()
    assert len(ambiguous) == 2
    await db.execute(
        delete(ContentDependency).where(
            ContentDependency.target_id.in_(
                [uuid.UUID(p["id"]) for p in [copy, *children, unmatched]]
            )
        )
    )
    await db.commit()
    assert (await author.client.delete(f"/pages/{vanished['id']}")).status_code == 204
    assert (await author.client.post(f"/pages/{vanished['id']}/purge")).status_code == 204
    await _dependencies_migration()._recover_writes(await db.connection())
    await db.commit()

    await run_migration("4da178fc5270")

    for copy_id in ambiguous:
        recovered = await db.scalars(
            select(ContentDependency.source_ids).where(ContentDependency.target_id == copy_id)
        )
        assert {uuid.UUID(p["id"]) for p in sources} <= set().union(*recovered)
        assert (await reader.client.get(f"/pages/{copy_id}")).status_code == 200
    assert (await reader.client.get(f"/pages/{unmatched['id']}/content")).status_code == 404
    unmatched_id = uuid.UUID(unmatched["id"])
    assert await db.scalar(select(Page.content_text).where(Page.id == unmatched_id))
    assert uuid.UUID(vanished["id"]) in await db.scalar(
        select(ContentDependency.source_ids).where(
            ContentDependency.target_id == unmatched_id,
            ContentDependency.source_ids.contains([uuid.UUID(vanished["id"])]),
        )
    )
    await change(author, sources[0], "author")
    for copy_id in ambiguous:
        assert (await reader.client.get(f"/pages/{copy_id}")).status_code == 404
    assert (await reader.client.get(f"/pages/{copy['id']}")).status_code == 200


@pytest.mark.parametrize("ineligible", ["trashed", "restored", "private", "higher_level"])
async def test_legacy_copy_excludes_a_sibling_ineligible_at_duplication(world, db, ineligible):
    from sqlalchemy import delete

    from syna.pages.models import ContentDependency

    from .migration_support import run_migration

    author, reader = world.editor, world.admin
    root = await create(author, world.general, "Source")
    live = await create(author, world.general, "Same title", parent_id=root["id"])
    sibling = await create(
        world.owner,
        world.general,
        "Same title",
        parent_id=root["id"],
        private=ineligible == "private",
        level_rank=20 if ineligible == "higher_level" else 10,
    )
    await write(author, live, "Actual copied content")
    if ineligible in ("trashed", "restored"):
        assert (await author.client.delete(f"/pages/{sibling['id']}")).status_code == 204
    response = await author.client.post(
        f"/pages/{root['id']}/duplicate", json={"include_subpages": True}
    )
    assert response.status_code == 201, response.text
    [child_copy] = (await author.client.get(f"/pages/{response.json()['id']}/children")).json()
    copy_id = uuid.UUID(child_copy["id"])
    await db.execute(delete(ContentDependency).where(ContentDependency.target_id == copy_id))
    await db.commit()
    if ineligible == "restored":
        assert (await author.client.post(f"/pages/{sibling['id']}/restore")).status_code == 200

    await run_migration("4da178fc5270")

    assert await db.scalar(
        select(ContentDependency.source_ids).where(ContentDependency.target_id == copy_id)
    ) == [uuid.UUID(live["id"])]
    response = await reader.client.get(f"/pages/{copy_id}/content")
    assert response.status_code == 200, response.text
    assert "Actual copied content" in response.json()["text"]


@pytest.mark.parametrize(
    ("discard_generated", "recorded_inputs"), [(True, False), (False, False), (False, True)]
)
async def test_legacy_detach_restricts_access_and_preserves_documents_and_revisions(
    world, db, monkeypatch, discard_generated, recorded_inputs
):
    from sqlalchemy import delete

    from syna import events
    from syna.automations.models import AutomationRun
    from syna.pages.models import ContentDependency, PageRevision

    from .automation_support import install_model
    from .migration_support import run_migration
    from .test_automations_living import INSTRUCTION, add_block, content

    install_model(monkeypatch)
    await only_defaults(world.acme)
    original = events.emit

    async def legacy_audit(session, action, **fields):
        if action == "automation_rule.detach_block":
            del fields["metadata"]["page_ids"]
        if action == "automation_rule.run" and not recorded_inputs:
            del fields["metadata"]["input_ids"]
        return await original(session, action, **fields)

    monkeypatch.setattr(events, "emit", legacy_audit)
    author, reader = world.owner, world.editor
    source = await create(author, world.general, "Input")
    await settle(source["id"], [f"{INSTRUCTION}: renewals"])
    page = await create(author, world.general, "Status")
    await write(author, page, "Independent status")
    rule = await add_block(author, page)
    await run_due()
    generated = "Everything is on track."
    assert generated in (await content(reader, page))["text"]
    revision = await author.client.post(f"/pages/{page['id']}/revisions", json={})
    assert revision.status_code == 201, revision.text
    detached = await author.client.post(f"/pages/{page['id']}/living-blocks/{rule['id']}/detach")
    assert detached.status_code == 204, detached.text
    assert not await db.scalar(
        select(AutomationRun.id).where(AutomationRun.rule_id == uuid.UUID(rule["id"]))
    )
    page_id = uuid.UUID(page["id"])
    await db.execute(delete(ContentDependency).where(ContentDependency.target_id == page_id))
    await db.commit()
    assert generated in (await content(reader, page))["text"]
    if discard_generated:
        await write(author, page, "Independent status")
    revision = await author.client.post(f"/pages/{page_id}/revisions", json={})
    assert revision.status_code == 201, revision.text
    state_query = select(Page.state).where(Page.id == page_id)
    revision_query = select(PageRevision.id, PageRevision.state).where(
        PageRevision.page_id == page_id
    )
    state = await db.scalar(state_query)
    revisions = dict((await db.execute(revision_query)).all())
    candidate = await mirror_of(db, source["id"])

    await run_migration("4da178fc5270")

    assert await db.scalar(state_query) == state
    assert dict((await db.execute(revision_query)).all()) == revisions
    assert candidate.id in await db.scalar(
        select(ContentDependency.source_ids).where(ContentDependency.target_id == page_id)
    )
    response = await reader.client.get(f"/pages/{page_id}/content")
    assert response.status_code == (200 if recorded_inputs else 404), response.text
    await change(author, source, "author")
    assert (await reader.client.get(f"/pages/{page_id}/content")).status_code == 404


@pytest.mark.usefixtures("tree_sharing_clearance")
@pytest.mark.parametrize("channel", ["email", "push"])
async def test_revoking_private_page_access_after_notification_render_blocks_delivery(
    world, db, monkeypatch, channel
):
    from sqlalchemy import update

    from syna.notifications import email, push, service
    from syna.notifications.models import Notification

    if channel == "email":
        monkeypatch.setattr(email.mail, "configured", lambda: True)
        monkeypatch.setattr(email.mail, "deliverable", lambda _: True)

    author, reader = world.editor, world.admin
    page = await create(author, world.general, "Private title", private=True)
    await change(author, page, "members", members=[reader])
    await notices.open_thread(
        author, page["id"], [notices.comment_mention(reader), *notices.text("Private excerpt")]
    )
    sent = []

    async def send(*args, **kwargs):
        sent.append(args)
        return 1

    original = service.render
    revoked = False

    async def pause_after_render(*args, **kwargs):
        nonlocal revoked
        rendered = await original(*args, **kwargs)
        if not revoked:
            [item] = rendered.values()
            assert item.place == "Private title"
            assert "Private excerpt" in item.excerpt
            revoked = True
            await change(author, page, "members")
        return rendered

    monkeypatch.setattr(service, "render", pause_after_render)
    await reader.client.patch("/notifications/settings", json={"message_text": "full"})
    if channel == "email":
        monkeypatch.setattr(email.mail, "send", send)
        await db.execute(
            update(Notification)
            .where(Notification.user_id == reader.id)
            .values(created_at=Notification.created_at - timedelta(days=1))
        )
        await db.commit()
        assert await email._send(db, reader.id, "page", uuid.UUID(page["id"])) == 0
    else:
        from .test_push import device, subscribe

        async def keys(_):
            return push.channels.PushKeys(*push.webpush.generate_keys())

        monkeypatch.setattr(push.channels, "push_keys", keys)
        monkeypatch.setattr(push, "_push", send)
        subscription, _ = device()
        await subscribe(reader, subscription)
        ids = list(
            await db.scalars(select(Notification.id).where(Notification.user_id == reader.id))
        )
        assert await push._send(db, reader.id, ids) == 0
    assert revoked
    assert sent == []


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_message_hides_private_page_references_from_each_recipient(world, streams):
    from .messaging import create_channel, mention, post

    author, reader = world.editor, world.owner
    channel = await create_channel(author, world.general, "shared", level_rank=0)
    private = await create(author, world.general, "Private plan", private=True)
    public = await create(author, world.general, "Public plan")
    private_id, public_id = private["id"], public["id"]
    live = await streams.connect(reader)
    url = f"{get_settings().public_base_url}/w/acme/p/general/pages/{private_id}"
    body = f"{mention(reader)} plans [[page:{private_id}]] [draft]({url}) [[page:{public_id}]]"
    posted = await post(author, channel, body)
    assert private_id in posted["body"]

    received = (await live.expect("message.created"))["data"]["message"]
    assert received["id"] == posted["id"]
    assert private_id not in str(received)
    assert "[draft]" not in received["body"]
    assert public_id in received["body"]
    response = await reader.client.get(f"/messages/{posted['id']}")
    assert response.status_code == 200, response.text
    assert private_id not in response.text
    assert response.json()["mentions"] == received["mentions"]
    [notice] = (await notices.centre(reader))["items"]
    assert private_id not in notice["excerpt"]

    single = await reader.client.get(f"/messages/{posted['id']}/references")
    batch = await reader.client.post("/message-references", json={"message_ids": [posted["id"]]})
    for response in (single, batch):
        assert response.status_code == 200, response.text
        assert private_id not in response.text
        assert public_id in response.text
    await live.close()
    await change(author, private, "members", members=[reader])
    response = await reader.client.get(f"/messages/{posted['id']}")
    assert private_id in response.json()["body"]


@pytest.mark.usefixtures("tree_sharing_clearance")
async def test_withdrawn_reply_notification_is_removed_from_replay(world, db, streams, monkeypatch):
    from syna import realtime
    from syna.ask import mentions
    from syna.messaging import assistant
    from syna.realtime.models import RealtimeEvent

    from .ask_support import install_models
    from .messaging import create_channel, post
    from .test_messaging_assistant import ASK, answer_all
    from .test_messaging_assistant_engine import SECRET

    install_models(monkeypatch)
    monkeypatch.setattr(assistant, "_responder", mentions.respond)
    author, reader = world.editor, world.owner
    source = await create(author, world.general, "Launch", level_rank=0)
    await settle(source["id"], [SECRET])
    await run_jobs()
    channel = await create_channel(author, world.general, "replies", level_rank=0)
    live = await streams.connect(reader)
    cursor = live.hello["seq"]
    await live.close()
    await post(reader, channel, ASK)
    [answered] = await answer_all(db)
    assert answered.outcome == "answered"
    reply_id = str(answered.reply_id)
    notification_event = select(RealtimeEvent).where(
        RealtimeEvent.type == "notification.created",
        RealtimeEvent.payload["message_id"].astext == reply_id,
    )
    live_event = await db.scalar(notification_event)
    assert live_event is not None
    assert live_event.subject == f"message:{reply_id}"
    await change(author, source, "author")
    assert not await db.scalar(notification_event)
    await realtime.publish(db, "test.replay_end", {}, realtime.to_users([reader.id]))
    await db.commit()
    replay = await streams.connect(reader, cursor=cursor)
    assert replay.hello["data"]["resumed"]
    frames = await replay.until("test.replay_end")
    assert not any(
        frame["type"] == "notification.created" and frame["data"]["message_id"] == reply_id
        for frame in frames
    )
