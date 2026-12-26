"""Pages over REST: the tree, confidentiality, moves, trash, content and revisions."""

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from threading import get_ident

import pytest
from httpx import AsyncClient
from pycrdt import Doc, XmlElement, XmlFragment, XmlText
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import change_history, events, jobs
from syna.auth.principal import principal_of_user
from syna.config import get_settings
from syna.errors import ApiError
from syna.events import Event
from syna.extensions import registry
from syna.pages import document, revisions, service, tasks, writing_edits
from syna.pages.models import Page, PageRevision, PageRevisionAgent
from syna.pages.schemas import RevisionChangeAuthor

from .conftest import Actor, Api, World, wait_until_blocked
from .migration_support import run_migration


async def create(actor: Actor, project_id: str, title: str = "Page", **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/pages", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def titles(client: AsyncClient, url: str) -> list[str]:
    response = await client.get(url)
    assert response.status_code == 200, response.text
    return [page["title"] for page in response.json()]


async def level_of(actor: Actor, page: dict) -> int:
    return (await actor.client.get(f"/pages/{page['id']}")).json()["level_rank"]


async def write(actor: Actor, page: dict, text: str) -> dict:
    """Replace the content over HTTP, from the version currently stored."""
    current = (await actor.client.get(f"/pages/{page['id']}/content")).json()
    response = await actor.client.put(
        f"/pages/{page['id']}/content", json={"base_version": current["version"], "text": text}
    )
    assert response.status_code == 200, response.text
    return response.json()


# --- Tree -------------------------------------------------------------------


async def test_new_pages_take_the_level_of_the_project_then_of_their_parent(world: World) -> None:
    root = await create(world.editor, world.general, "Handbook", icon="📘")
    confidential = await create(world.owner, world.general, "Board", level_rank=30)
    child = await create(world.owner, world.general, "Minutes", parent_id=confidential["id"])

    assert (root["level_rank"], root["kind"], root["icon"]) == (10, "doc", "📘")
    assert (root["created_by_id"], root["role"]) == (str(world.editor.id), "editor")
    assert (root["version"], root["has_children"], root["breadcrumbs"]) == (0, False, [])
    # The project default is 10; under a parent, the parent decides.
    assert child["level_rank"] == 30
    assert child["breadcrumbs"] == [{"id": confidential["id"], "title": "Board", "icon": None}]


async def test_tree_is_loaded_level_by_level_in_order(world: World) -> None:
    first = await create(world.editor, world.general, "First")
    await create(world.editor, world.general, "Second")
    await create(world.editor, world.general, "Child A", parent_id=first["id"])
    child_b = await create(world.editor, world.general, "Child B", parent_id=first["id"])
    grandchild = await create(world.editor, world.general, "Grandchild", parent_id=child_b["id"])

    roots = (await world.editor.client.get(f"/projects/{world.general}/pages")).json()
    assert [(page["title"], page["has_children"]) for page in roots] == [
        ("First", True),
        ("Second", False),
    ]
    children = await titles(world.editor.client, f"/pages/{first['id']}/children")
    assert children == ["Child A", "Child B"]
    assert [crumb["title"] for crumb in grandchild["breadcrumbs"]] == ["First", "Child B"]


async def test_every_kind_of_page_can_be_stored(world: World) -> None:
    for kind in ("doc", "database", "whiteboard"):
        assert (await create(world.editor, world.general, kind, kind=kind))["kind"] == kind
    # A row is a page too, created in its database (see test_database_memory).
    loose = await world.editor.client.post(
        f"/projects/{world.general}/pages", json={"title": "x", "kind": "row"}
    )
    assert loose.status_code == 409

    unknown = await world.editor.client.post(
        f"/projects/{world.general}/pages", json={"title": "x", "kind": "slides"}
    )
    assert unknown.status_code == 422


async def test_rename_and_icon(world: World) -> None:
    page = await create(world.editor, world.general, "Draft", icon="📝")
    url = f"/pages/{page['id']}"

    renamed = await world.admin.client.patch(url, json={"title": "  Final  "})
    assert (renamed.json()["title"], renamed.json()["icon"]) == ("Final", "📝")
    assert renamed.json()["updated_by_id"] == str(world.admin.id)
    without_icon = await world.editor.client.patch(url, json={"icon": None})
    assert (without_icon.json()["title"], without_icon.json()["icon"]) == ("Final", None)


async def test_full_width_is_on_by_default_and_editors_change_it(world: World) -> None:
    page = await create(world.editor, world.general, "Wide", level_rank=0)
    url = f"/pages/{page['id']}"
    assert page["full_width"] is True

    narrow = await world.editor.client.patch(url, json={"full_width": False})
    assert (narrow.json()["full_width"], narrow.json()["title"]) == (False, "Wide")
    assert narrow.json()["updated_by_id"] == str(world.editor.id)
    # Readers of the page see the width its editors chose; other changes leave it alone.
    assert (await world.viewer.client.get(url)).json()["full_width"] is False
    renamed = await world.editor.client.patch(url, json={"title": "Wider"})
    assert renamed.json()["full_width"] is False
    wide = await world.admin.client.patch(url, json={"full_width": True})
    assert wide.json()["full_width"] is True
    assert (await world.viewer.client.get(url)).json()["full_width"] is True


async def test_full_width_is_refused_to_viewers(world: World) -> None:
    page = await create(world.owner, world.general, "Public", level_rank=0)
    url = f"/pages/{page['id']}"

    refused = await world.viewer.client.patch(url, json={"full_width": False})
    assert refused.status_code == 403
    assert (await world.viewer.client.get(url)).json()["full_width"] is True


async def test_sub_pages_and_backlinks_are_shown_by_default_and_editors_switch_them(
    world: World,
) -> None:
    page = await create(world.editor, world.general, "Sections", level_rank=0)
    url = f"/pages/{page['id']}"
    assert (page["show_subpages"], page["show_backlinks"]) == (True, True)

    hidden = await world.editor.client.patch(url, json={"show_subpages": False})
    assert hidden.json()["updated_by_id"] == str(world.editor.id)
    assert (hidden.json()["show_subpages"], hidden.json()["show_backlinks"]) == (False, True)
    # Each switch is its own; other changes leave both alone, and readers see the choice.
    renamed = await world.editor.client.patch(url, json={"title": "Sections 2"})
    assert (renamed.json()["show_subpages"], renamed.json()["show_backlinks"]) == (False, True)
    both = await world.admin.client.patch(url, json={"show_backlinks": False})
    assert (both.json()["show_subpages"], both.json()["show_backlinks"]) == (False, False)
    seen = (await world.viewer.client.get(url)).json()
    assert (seen["show_subpages"], seen["show_backlinks"]) == (False, False)
    back = await world.editor.client.patch(
        url, json={"show_subpages": True, "show_backlinks": True}
    )
    assert (back.json()["show_subpages"], back.json()["show_backlinks"]) == (True, True)
    # A null does not switch anything off.
    kept = await world.editor.client.patch(url, json={"show_subpages": None})
    assert (kept.json()["show_subpages"], kept.json()["show_backlinks"]) == (True, True)


async def test_sub_pages_and_backlinks_switches_are_refused_to_viewers(world: World) -> None:
    page = await create(world.owner, world.general, "Public", level_rank=0)
    url = f"/pages/{page['id']}"

    for field in ("show_subpages", "show_backlinks"):
        refused = await world.viewer.client.patch(url, json={field: False})
        assert refused.status_code == 403
    seen = (await world.viewer.client.get(url)).json()
    assert (seen["show_subpages"], seen["show_backlinks"]) == (True, True)


async def test_hiding_the_sub_pages_section_does_not_hide_the_sub_pages(world: World) -> None:
    parent = await create(world.editor, world.general, "Parent", level_rank=0)
    await create(world.editor, world.general, "Child", parent_id=parent["id"])
    await world.editor.client.patch(f"/pages/{parent['id']}", json={"show_subpages": False})

    # The switch is about the section of the page; the tree and the "/" block still list them.
    listed = await world.viewer.client.get(f"/pages/{parent['id']}/children")
    assert [node["title"] for node in listed.json()] == ["Child"]


# --- Who can do what --------------------------------------------------------


async def test_pages_require_authentication_and_project_access(
    world: World, anonymous: AsyncClient
) -> None:
    page = await create(world.owner, world.general, "Public", level_rank=0)
    secret = await create(world.owner, world.secret, "Plan", level_rank=0)

    assert (await anonymous.get(f"/pages/{page['id']}")).status_code == 401
    assert (await anonymous.get(f"/projects/{world.general}/pages")).status_code == 401
    # Another workspace, and a private project without membership: not found, not forbidden.
    for stranger in (world.outsider, world.editor):
        target = page if stranger is world.outsider else secret
        assert (await stranger.client.get(f"/pages/{target['id']}")).status_code == 404
        assert (await stranger.client.get(f"/pages/{target['id']}/content")).status_code == 404
        assert (await stranger.client.get(f"/pages/{target['id']}/children")).status_code == 404
        assert (await stranger.client.get(f"/pages/{target['id']}/revisions")).status_code == 404
        assert (
            await stranger.client.patch(f"/pages/{target['id']}", json={"title": "x"})
        ).status_code == 404
        assert (
            await stranger.client.get(f"/projects/{target['project_id']}/pages")
        ).status_code == 404
    # Workspace admins reach private projects.
    assert await titles(world.admin.client, f"/projects/{world.secret}/pages") == ["Plan"]


async def test_viewers_read_but_never_write(world: World) -> None:
    page = await create(world.owner, world.general, "Public", level_rank=0)
    viewer, url = world.viewer.client, f"/pages/{page['id']}"

    assert (await viewer.get(url)).json()["role"] == "viewer"
    assert (await viewer.get(f"{url}/content")).status_code == 200
    assert (await viewer.get(f"{url}/revisions")).status_code == 200
    create_ = await viewer.post(f"/projects/{world.general}/pages", json={"title": "Mine"})
    writes = [
        create_,
        await viewer.patch(url, json={"title": "Mine"}),
        await viewer.put(f"{url}/level", json={"level_rank": 0}),
        await viewer.post(f"{url}/move", json={"parent_id": None}),
        await viewer.put(f"{url}/content", json={"base_version": 0, "text": "x"}),
        await viewer.post(f"{url}/revisions", json={}),
        await viewer.delete(url),
        await viewer.get(f"/projects/{world.general}/trash"),
    ]
    assert [response.status_code for response in writes] == [403] * len(writes)
    assert (await viewer.get(url)).json()["title"] == "Public"


async def test_pages_above_the_clearance_do_not_exist_for_the_caller(world: World) -> None:
    page = await create(world.owner, world.general, "Restricted", level_rank=20)
    url = f"/pages/{page['id']}"

    assert (await world.admin.client.get(url)).status_code == 200
    for actor in (world.editor, world.viewer):
        assert (await actor.client.get(url)).status_code == 404
        assert (await actor.client.get(f"{url}/content")).status_code == 404
        assert await titles(actor.client, f"/projects/{world.general}/pages") == []
    for request in (
        world.editor.client.patch(url, json={"title": "x"}),
        world.editor.client.delete(url),
        world.editor.client.put(f"{url}/content", json={"base_version": 0, "text": "x"}),
        world.editor.client.put(f"{url}/level", json={"level_rank": 10, "confirm_lowering": True}),
    ):
        assert (await request).status_code == 404


async def test_hidden_children_leave_no_trace(world: World) -> None:
    parent = await create(world.owner, world.general, "Team")
    await create(world.owner, world.general, "Open notes", parent_id=parent["id"])
    hidden = await create(
        world.owner, world.general, "Layoffs", parent_id=parent["id"], level_rank=30
    )
    lonely = await create(world.owner, world.general, "Lonely")
    await create(world.owner, world.general, "Bonus plan", parent_id=lonely["id"], level_rank=30)

    for actor, expected in (
        (world.owner, ["Open notes", "Layoffs"]),
        (world.editor, ["Open notes"]),
    ):
        assert await titles(actor.client, f"/pages/{parent['id']}/children") == expected
    # No flag, count or breadcrumb tells the editor that something is there.
    roots = (await world.editor.client.get(f"/projects/{world.general}/pages")).json()
    assert [(page["title"], page["has_children"]) for page in roots] == [
        ("Team", True),
        ("Lonely", False),
    ]
    assert (await world.editor.client.get(f"/pages/{lonely['id']}")).json()["has_children"] is False
    assert (await world.owner.client.get(f"/pages/{lonely['id']}")).json()["has_children"] is True
    assert (await world.editor.client.get(f"/pages/{hidden['id']}")).status_code == 404
    # A hidden page cannot be used as a parent or as a position either.
    under_hidden = await world.editor.client.post(
        f"/projects/{world.general}/pages", json={"title": "x", "parent_id": hidden["id"]}
    )
    before_hidden = await world.editor.client.post(
        f"/pages/{lonely['id']}/move", json={"parent_id": parent["id"], "before_id": hidden["id"]}
    )
    assert (under_hidden.status_code, before_hidden.status_code) == (404, 404)


async def test_tokens_keep_their_limits_on_pages(api: Api, world: World) -> None:
    internal = await create(world.owner, world.general, "Internal")
    public = await create(world.owner, world.general, "Public", level_rank=0)
    secret = await create(world.owner, world.secret, "Plan")

    read_only, _ = await api.token(world.owner, read_only=True)
    assert (await read_only.get(f"/pages/{internal['id']}")).json()["role"] == "viewer"
    assert (await read_only.get(f"/pages/{internal['id']}/content")).status_code == 200
    for response in (
        await read_only.post(f"/projects/{world.general}/pages", json={"title": "x"}),
        await read_only.patch(f"/pages/{internal['id']}", json={"title": "x"}),
        await read_only.put(
            f"/pages/{internal['id']}/content", json={"base_version": 0, "text": ""}
        ),
        await read_only.delete(f"/pages/{internal['id']}"),
    ):
        assert response.status_code == 403

    capped, _ = await api.token(world.owner, max_level_rank=0)
    assert await titles(capped, f"/projects/{world.general}/pages") == ["Public"]
    assert (await capped.get(f"/pages/{internal['id']}")).status_code == 404
    # The cap also limits the level the token may assign.
    too_high = await capped.post(f"/projects/{world.general}/pages", json={"title": "x"})
    raised = await capped.put(f"/pages/{public['id']}/level", json={"level_rank": 10})
    assert (too_high.status_code, raised.status_code) == (403, 403)

    one_project, _ = await api.token(world.owner, project_ids=[world.secret])
    assert (await one_project.get(f"/pages/{secret['id']}")).status_code == 200
    assert (await one_project.get(f"/pages/{internal['id']}")).status_code == 404
    assert (await one_project.get(f"/projects/{world.general}/pages")).status_code == 404
    moved = await one_project.post(
        f"/pages/{secret['id']}/move", json={"project_id": world.general, "parent_id": None}
    )
    assert moved.status_code == 404

    other_workspace, _ = await api.token(world.owner, workspace_id=world.other)
    assert (await other_workspace.get(f"/pages/{internal['id']}")).status_code == 404


async def test_suspended_and_removed_members_lose_their_pages(world: World) -> None:
    page = await create(world.editor, world.general, "Mine")
    member = f"/workspaces/{world.acme}/members/{world.editor.id}"

    await world.owner.client.patch(member, json={"status": "suspended"})
    assert (await world.editor.client.get(f"/pages/{page['id']}")).status_code == 404
    assert (await world.editor.client.get(f"/projects/{world.general}/pages")).status_code == 404
    await world.owner.client.patch(member, json={"status": "active"})
    assert (await world.editor.client.get(f"/pages/{page['id']}")).status_code == 200
    await world.owner.client.delete(member)
    assert (await world.editor.client.get(f"/pages/{page['id']}")).status_code == 404


async def test_scope_policies_of_extensions_apply_to_pages(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = await create(world.owner, world.general, "Parent", level_rank=0)
    await create(world.owner, world.general, "Child", parent_id=parent["id"], level_rank=10)
    monkeypatch.setattr(registry, "scope_policies", [lambda target: target.level_rank < 10])

    roots = (await world.owner.client.get(f"/projects/{world.general}/pages")).json()
    assert [(page["title"], page["has_children"]) for page in roots] == [("Parent", False)]
    assert await titles(world.owner.client, f"/pages/{parent['id']}/children") == []


# --- Confidentiality levels -------------------------------------------------


async def test_a_level_must_exist_within_clearance_and_not_below_the_parent(world: World) -> None:
    parent = await create(world.admin, world.general, "Restricted", level_rank=20)
    pages = f"/projects/{world.general}/pages"

    above_clearance = await world.editor.client.post(pages, json={"title": "x", "level_rank": 20})
    unknown_level = await world.owner.client.post(pages, json={"title": "x", "level_rank": 15})
    below_parent = await world.admin.client.post(
        pages, json={"title": "x", "parent_id": parent["id"], "level_rank": 10}
    )
    assert (above_clearance.status_code, unknown_level.status_code) == (403, 422)
    assert below_parent.status_code == 409
    assert "less confidential than its parent" in below_parent.json()["detail"]
    # The admin has clearance 20: Confidential is out of reach, also on an existing page.
    raised = await world.admin.client.put(f"/pages/{parent['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 403
    assert await level_of(world.admin, parent) == 20


async def test_default_level_above_the_clearance_is_not_assigned_silently(
    api: Api, world: World
) -> None:
    vault = await api.create_project(world.owner, world.acme, "Vault", default_level_rank=30)

    refused = await world.admin.client.post(f"/projects/{vault['id']}/pages", json={"title": "x"})
    explicit = await world.admin.client.post(
        f"/projects/{vault['id']}/pages", json={"title": "x", "level_rank": 20}
    )
    assert (refused.status_code, explicit.status_code) == (403, 201)


async def test_raising_a_page_raises_the_descendants_that_would_fall_below(world: World) -> None:
    root = await create(world.owner, world.general, "Root", level_rank=0)
    low = await create(world.owner, world.general, "Low", parent_id=root["id"], level_rank=10)
    lower = await create(world.owner, world.general, "Lower", parent_id=low["id"])
    high = await create(world.owner, world.general, "High", parent_id=root["id"], level_rank=30)
    sibling = await create(world.owner, world.general, "Sibling", level_rank=0)
    assert [await level_of(world.owner, page) for page in (low, lower)] == [10, 10]

    response = await world.owner.client.put(f"/pages/{root['id']}/level", json={"level_rank": 20})

    assert response.status_code == 200, response.text
    change = response.json()
    assert (change["applied"], change["from_rank"], change["to_rank"]) == (True, 0, 20)
    assert (change["raised_descendants"], change["page"]["level_rank"]) == (2, 20)
    assert change["gained_access"] == []
    # The viewer (0) and the editor (10) no longer reach it; admin and owner still do.
    assert sorted(member["name"] for member in change["lost_access"]) == ["Editor", "Viewer"]
    levels = [await level_of(world.owner, page) for page in (root, low, lower, high, sibling)]
    assert levels == [20, 20, 20, 30, 0]


async def test_lowering_is_refused_below_the_parent(world: World) -> None:
    parent = await create(world.owner, world.general, "Parent", level_rank=20)
    child = await create(world.owner, world.general, "Child", parent_id=parent["id"])
    url = f"/pages/{child['id']}/level"

    raised = await world.owner.client.put(url, json={"level_rank": 30})
    below = await world.owner.client.put(url, json={"level_rank": 10, "confirm_lowering": True})
    back = await world.owner.client.put(url, json={"level_rank": 20, "confirm_lowering": True})

    assert (raised.status_code, below.status_code, back.status_code) == (200, 409, 200)
    assert await level_of(world.owner, child) == 20


async def test_lowering_is_explicit_previewed_and_audited(api: Api, world: World) -> None:
    page = await create(world.owner, world.general, "Salaries", level_rank=30)
    child = await create(world.owner, world.general, "2026", parent_id=page["id"])
    url = f"/pages/{page['id']}/level"

    unconfirmed = await world.owner.client.put(url, json={"level_rank": 10})
    assert unconfirmed.status_code == 409
    assert "confirm" in unconfirmed.json()["detail"]
    preview = (await world.owner.client.put(url, json={"level_rank": 10, "dry_run": True})).json()
    assert preview["applied"] is False
    # Admin (20) and editor (10) would gain access; the viewer (0) would not.
    assert sorted(member["name"] for member in preview["gained_access"]) == ["Admin", "Editor"]
    assert await level_of(world.owner, page) == 30
    assert (await world.editor.client.get(f"/pages/{page['id']}")).status_code == 404

    confirmed = await world.owner.client.put(url, json={"level_rank": 10, "confirm_lowering": True})

    assert confirmed.status_code == 200
    assert confirmed.json()["applied"] is True
    assert len(confirmed.json()["gained_access"]) == 2
    assert (await world.editor.client.get(f"/pages/{page['id']}")).status_code == 200
    # Lowering a page never lowers what is below it.
    assert await level_of(world.owner, child) == 30
    recorded = (await api.audit(world.owner, world.acme, action="page.change_level"))[0]
    assert recorded["target_id"] == page["id"]
    assert recorded["actor"]["user_id"] == str(world.owner.id)
    assert recorded["metadata"] == {
        "from": 30,
        "to": 10,
        "gained_access": 2,
        "lost_access": 0,
        "raised_descendants": 0,
        "page_ids": [],
        "whiteboard_ids": [],
    }


async def raise_without_committing(db: AsyncSession, owner: Actor, page: dict, level: int) -> None:
    """Raise a page in a transaction the test keeps open: it holds the lock of the tree."""
    found = await service.get_page(db, owner.principal, uuid.UUID(page["id"]))
    await service.change_level(
        db, owner.principal, found, level, confirm_lowering=False, dry_run=False
    )


async def test_a_change_waiting_for_the_tree_is_checked_again_against_the_page_as_it_is_now(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.owner, world.general, "Plan", level_rank=0)
    url = f"/pages/{page['id']}"
    await raise_without_committing(db, world.owner, page, 30)

    lowering = asyncio.create_task(
        world.editor.client.put(f"{url}/level", json={"level_rank": 0, "confirm_lowering": True})
    )
    await wait_until_blocked(lowering)
    await db.commit()

    assert (await lowering).status_code == 404
    assert await level_of(world.owner, page) == 30


async def test_a_content_write_waiting_for_the_tree_is_checked_again(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.owner, world.general, "Plan", level_rank=0)
    await raise_without_committing(db, world.owner, page, 30)

    writing = asyncio.create_task(
        world.editor.client.put(
            f"/pages/{page['id']}/content", json={"base_version": 0, "text": "Overwritten"}
        )
    )
    await wait_until_blocked(writing)
    await db.commit()

    assert (await writing).status_code == 404
    content = (await world.owner.client.get(f"/pages/{page['id']}/content")).json()
    assert (content["version"], content["text"]) == (0, "")


async def test_audience_of_a_level_change_counts_only_who_reaches_the_project(
    world: World,
) -> None:
    page = await create(world.owner, world.secret, "Plan", level_rank=30)

    preview = await world.owner.client.put(
        f"/pages/{page['id']}/level", json={"level_rank": 0, "dry_run": True}
    )

    # The project is private: only the admin reaches it, the editor and the viewer do not.
    assert [member["name"] for member in preview.json()["gained_access"]] == ["Admin"]


# --- Moving -----------------------------------------------------------------


async def test_reorder_among_siblings(world: World) -> None:
    a, b, c = [await create(world.editor, world.general, title) for title in "ABC"]
    roots = f"/projects/{world.general}/pages"

    first = await world.editor.client.post(
        f"/pages/{c['id']}/move", json={"parent_id": None, "before_id": a["id"]}
    )
    assert first.status_code == 200
    assert await titles(world.editor.client, roots) == ["C", "A", "B"]
    await world.editor.client.post(f"/pages/{c['id']}/move", json={"parent_id": None})
    assert await titles(world.editor.client, roots) == ["A", "B", "C"]
    await world.editor.client.post(
        f"/pages/{a['id']}/move", json={"parent_id": b["id"], "before_id": None}
    )
    assert await titles(world.editor.client, roots) == ["B", "C"]
    assert await titles(world.editor.client, f"/pages/{b['id']}/children") == ["A"]
    not_a_sibling = await world.editor.client.post(
        f"/pages/{c['id']}/move", json={"parent_id": None, "before_id": a["id"]}
    )
    assert not_a_sibling.status_code == 409


async def test_moving_under_a_more_confidential_parent_raises_the_subtree(world: World) -> None:
    page = await create(world.owner, world.general, "Notes")
    child = await create(world.owner, world.general, "Child", parent_id=page["id"])
    high_child = await create(
        world.owner, world.general, "High", parent_id=page["id"], level_rank=30
    )
    vault = await create(world.owner, world.general, "Vault", level_rank=20)

    moved = await world.owner.client.post(
        f"/pages/{page['id']}/move", json={"parent_id": vault["id"]}
    )

    assert moved.status_code == 200
    assert (moved.json()["parent_id"], moved.json()["level_rank"]) == (vault["id"], 20)
    assert [crumb["title"] for crumb in moved.json()["breadcrumbs"]] == ["Vault"]
    assert [await level_of(world.owner, p) for p in (page, child, high_child)] == [20, 20, 30]
    # Back at the root nothing is lowered implicitly.
    await world.owner.client.post(f"/pages/{page['id']}/move", json={"parent_id": None})
    assert [await level_of(world.owner, p) for p in (page, child)] == [20, 20]


async def test_a_page_cannot_be_moved_inside_itself(world: World, db: AsyncSession) -> None:
    page = await create(world.editor, world.general, "Page")
    child = await create(world.editor, world.general, "Child", parent_id=page["id"])
    grandchild = await create(world.editor, world.general, "Grandchild", parent_id=child["id"])

    for target in (page, child, grandchild):
        response = await world.editor.client.post(
            f"/pages/{page['id']}/move", json={"parent_id": target["id"]}
        )
        assert response.status_code == 409
    # The database refuses a cycle even when the service is bypassed.
    with pytest.raises(DBAPIError, match="cannot contain itself"):
        await db.execute(
            update(Page)
            .where(Page.id == uuid.UUID(page["id"]))
            .values(parent_id=uuid.UUID(grandchild["id"]))
        )


async def test_moving_to_another_project_needs_the_editor_role_in_both(
    api: Api, world: World
) -> None:
    lab = await api.create_project(world.owner, world.acme, "Lab")
    page = await create(world.editor, world.general, "Idea")
    child = await create(world.editor, world.general, "Detail", parent_id=page["id"])
    move = f"/pages/{page['id']}/move"
    await world.owner.client.post(
        f"/projects/{lab['id']}/members", json={"user_id": str(world.editor.id), "role": "viewer"}
    )

    as_viewer_there = await world.editor.client.post(
        move, json={"project_id": lab["id"], "parent_id": None}
    )
    unreachable = await world.editor.client.post(
        move, json={"project_id": world.secret, "parent_id": None}
    )
    assert (as_viewer_there.status_code, unreachable.status_code) == (403, 404)

    await world.owner.client.patch(
        f"/projects/{lab['id']}/members/{world.editor.id}", json={"role": "editor"}
    )
    denied = await world.editor.client.post(move, json={"project_id": lab["id"], "parent_id": None})
    assert denied.json()["code"] == "page.move_clearance"
    granted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 30}
    )
    assert granted.status_code == 200
    moved = await world.editor.client.post(move, json={"project_id": lab["id"], "parent_id": None})

    assert moved.status_code == 200
    assert (moved.json()["project_id"], moved.json()["parent_id"]) == (lab["id"], None)
    # The subtree follows.
    assert (await world.editor.client.get(f"/pages/{child['id']}")).json()["project_id"] == lab[
        "id"
    ]
    assert await titles(world.editor.client, f"/projects/{world.general}/pages") == []
    assert await titles(world.editor.client, f"/projects/{lab['id']}/pages") == ["Idea"]
    # A parent must be in the project the page goes to.
    other_root = await create(world.editor, world.general, "Elsewhere")
    wrong_parent = await world.editor.client.post(move, json={"parent_id": other_root["id"]})
    assert wrong_parent.status_code == 404


async def test_a_branch_too_large_for_another_project_is_refused_before_it_moves(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("syna.pages.service.MAX_PAGES_TO_ANOTHER_PROJECT", 2)
    lab = await api.create_project(world.owner, world.acme, "Lab")
    page = await create(world.owner, world.general, "Plan")
    await create(world.owner, world.general, "First", parent_id=page["id"])
    second = await create(world.owner, world.general, "Second", parent_id=page["id"])
    move = f"/pages/{page['id']}/move"
    there = {"project_id": lab["id"], "parent_id": None}

    preview = await world.owner.client.post(move, json={**there, "dry_run": True})
    refused = await world.owner.client.post(move, json=there)
    for answer in (preview, refused):
        assert answer.status_code == 409
        assert (answer.json()["code"], answer.json()["params"]) == (
            "page.move_too_large",
            {"limit": 2},
        )
    assert await titles(world.owner.client, f"/projects/{lab['id']}/pages") == []
    # Within its project it moves whatever its size, and in smaller parts it goes.
    other = await create(world.owner, world.general, "Other")
    inside = await world.owner.client.post(move, json={"parent_id": other["id"]})
    part = await world.owner.client.post(f"/pages/{second['id']}/move", json=there)
    assert (inside.status_code, part.status_code) == (200, 200)


async def test_a_move_that_was_allowed_can_be_undone_whatever_its_size(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = await api.create_project(world.owner, world.acme, "Lab")
    page = await create(world.owner, world.general, "Plan")
    await create(world.owner, world.general, "First", parent_id=page["id"])
    move = f"/pages/{page['id']}/move"
    moved = await world.owner.client.post(
        move, json={"project_id": lab["id"], "parent_id": None, "remember": True}
    )
    assert moved.status_code == 200, moved.text

    monkeypatch.setattr("syna.pages.service.MAX_PAGES_TO_ANOTHER_PROJECT", 1)
    undone = await world.owner.client.post(
        move, json={"parent_id": None, "undo_token": moved.json()["undo_token"]}
    )
    assert undone.status_code == 200, undone.text
    assert await titles(world.owner.client, f"/projects/{world.general}/pages") == ["Plan"]


async def test_a_subtree_with_pages_beyond_the_caller_stays_where_it_is(
    api: Api, world: World
) -> None:
    lab = await api.create_project(world.owner, world.acme, "Lab")
    team = await create(world.owner, world.general, "Team")
    hidden = await create(
        world.owner, world.general, "Layoffs", parent_id=team["id"], level_rank=30
    )
    url = f"/pages/{team['id']}"

    moved = await world.editor.client.post(
        f"{url}/move", json={"project_id": lab["id"], "parent_id": None}
    )
    assert moved.status_code == 403
    assert moved.json()["code"] == "page.move_clearance"
    assert (await world.editor.client.delete(url)).status_code == 204
    stored = (await world.owner.client.get(f"/pages/{hidden['id']}")).json()
    assert (stored["project_id"], stored["parent_id"], stored["trashed_at"]) == (
        world.general,
        None,
        None,
    )
    assert (await world.editor.client.post(f"{url}/restore")).status_code == 200
    assert (await world.editor.client.delete(url)).status_code == 204
    assert (await world.admin.client.post(f"{url}/purge")).status_code == 204
    assert (await world.owner.client.get(f"/pages/{hidden['id']}")).status_code == 200


async def test_pages_never_move_across_workspaces(world: World) -> None:
    page = await create(world.owner, world.general, "Acme only")

    response = await world.owner.client.post(
        f"/pages/{page['id']}/move", json={"project_id": world.other_general, "parent_id": None}
    )

    assert response.status_code == 409
    assert "another workspace" in response.json()["detail"]
    assert (await world.owner.client.get(f"/pages/{page['id']}")).json()["project_id"] == (
        world.general
    )


# --- Trash ------------------------------------------------------------------


async def test_trash_and_restore_take_the_subtree(world: World) -> None:
    page = await create(world.editor, world.general, "Project")
    child = await create(world.editor, world.general, "Child", parent_id=page["id"])
    early = await create(world.editor, world.general, "Trashed earlier", parent_id=page["id"])
    roots = f"/projects/{world.general}/pages"
    assert (await world.editor.client.delete(f"/pages/{early['id']}")).status_code == 204

    assert (await world.editor.client.delete(f"/pages/{page['id']}")).status_code == 204

    assert await titles(world.editor.client, roots) == []
    trashed = (await world.editor.client.get(f"/pages/{child['id']}")).json()
    assert trashed["trashed_at"] is not None
    # One entry per subtree trashed together, newest first.
    trash = (await world.editor.client.get(f"/projects/{world.general}/trash")).json()
    assert [entry["title"] for entry in trash] == ["Project", "Trashed earlier"]
    purge_at = datetime.fromisoformat(trash[0]["purge_at"])
    assert purge_at - datetime.fromisoformat(trash[0]["trashed_at"]) == timedelta(days=30)
    # In the trash a page can be read, not changed.
    url = f"/pages/{child['id']}"
    for response in (
        await world.editor.client.patch(url, json={"title": "x"}),
        await world.editor.client.put(f"{url}/content", json={"base_version": 0, "text": "x"}),
        await world.editor.client.post(f"{url}/move", json={"parent_id": None}),
        await world.editor.client.delete(url),
        await world.editor.client.post(
            f"/projects/{world.general}/pages", json={"title": "x", "parent_id": child["id"]}
        ),
    ):
        assert response.status_code in (404, 409), response.text

    restored = await world.editor.client.post(f"/pages/{page['id']}/restore")

    assert restored.status_code == 200
    assert restored.json()["trashed_at"] is None
    assert await titles(world.editor.client, roots) == ["Project"]
    # What was trashed on its own before stays in the trash.
    assert await titles(world.editor.client, f"/pages/{page['id']}/children") == ["Child"]
    again = await world.editor.client.post(f"/pages/{page['id']}/restore")
    assert again.status_code == 409


async def test_restoring_a_child_of_a_trashed_page_brings_it_to_the_root(world: World) -> None:
    page = await create(world.editor, world.general, "Project")
    child = await create(world.editor, world.general, "Child", parent_id=page["id"])
    await world.editor.client.delete(f"/pages/{page['id']}")

    restored = await world.editor.client.post(f"/pages/{child['id']}/restore")

    assert (restored.json()["parent_id"], restored.json()["trashed_at"]) == (None, None)
    assert await titles(world.editor.client, f"/projects/{world.general}/pages") == ["Child"]
    trash = (await world.editor.client.get(f"/projects/{world.general}/trash")).json()
    assert [entry["title"] for entry in trash] == ["Project"]


async def test_trash_lists_only_what_the_caller_can_open(world: World) -> None:
    await world.owner.client.delete(
        f"/pages/{(await create(world.owner, world.general, 'Open'))['id']}"
    )
    await world.owner.client.delete(
        f"/pages/{(await create(world.owner, world.general, 'Hidden', level_rank=30))['id']}"
    )

    assert await titles(world.editor.client, f"/projects/{world.general}/trash") == ["Open"]
    assert set(await titles(world.owner.client, f"/projects/{world.general}/trash")) == {
        "Open",
        "Hidden",
    }


async def test_only_admins_purge_and_only_from_the_trash(world: World, db: AsyncSession) -> None:
    page = await create(world.editor, world.general, "Project")
    child = await create(world.editor, world.general, "Child", parent_id=page["id"])
    purge = f"/pages/{page['id']}/purge"

    assert (await world.admin.client.post(purge)).status_code == 409
    await world.editor.client.delete(f"/pages/{page['id']}")
    assert (await world.editor.client.post(purge)).status_code == 403

    assert (await world.admin.client.post(purge)).status_code == 204

    assert (await world.admin.client.get(f"/pages/{child['id']}")).status_code == 404
    assert (await db.scalars(select(Page.id))).all() == []


async def test_expired_trash_is_purged_by_the_scheduler_function(
    world: World, db: AsyncSession
) -> None:
    old = await create(world.editor, world.general, "Old")
    await create(world.editor, world.general, "Old child", parent_id=old["id"])
    recent = await create(world.editor, world.general, "Recent")
    await create(world.editor, world.general, "Kept")
    for page in (old, recent):
        await world.editor.client.delete(f"/pages/{page['id']}")
    received: list[Event] = []

    async def on_purge(session: AsyncSession, event: Event) -> None:
        received.append(event)

    events.subscribe(on_purge, actions={"page.purge"})
    try:
        assert await service.purge_expired_trash(db) == 0
        # Thirty days and an hour later, when "Recent" has been in the trash for a day less.
        await db.execute(
            update(Page)
            .where(Page.id == uuid.UUID(recent["id"]))
            .values(trashed_at=datetime.now(UTC) + timedelta(days=1))
        )
        later = datetime.now(UTC) + timedelta(days=30, hours=1)
        purged = await service.purge_expired_trash(db, now=later)
        await db.commit()
    finally:
        events.unsubscribe(on_purge)

    assert purged == 2
    assert set((await db.scalars(select(Page.title))).all()) == {"Recent", "Kept"}
    assert {event.metadata["reason"] for event in received} == {"expired"}
    assert {event.workspace_id for event in received} == {uuid.UUID(world.acme)}


async def test_the_trash_is_purged_on_a_schedule_after_the_retention_of_the_instance(
    world: World, db: AsyncSession
) -> None:
    old = await create(world.editor, world.general, "Old")
    await world.editor.client.delete(f"/pages/{old['id']}")
    retention = timedelta(days=get_settings().trash_retention_days)
    trash = (await world.editor.client.get(f"/projects/{world.general}/trash")).json()
    assert (
        datetime.fromisoformat(trash[0]["purge_at"])
        - datetime.fromisoformat(trash[0]["trashed_at"])
        == retention
    )

    await tasks.purge_trash.func()
    assert (await db.scalars(select(Page.title))).all() == ["Old"]
    await db.execute(update(Page).values(trashed_at=Page.trashed_at - retention))
    await db.commit()
    await tasks.purge_trash.func()

    assert (await db.scalars(select(Page.title))).all() == []
    jobs.load_tasks()
    assert ("pages.purge_trash", "") in jobs.app.periodic_registry.periodic_tasks


# --- Content over HTTP ------------------------------------------------------


async def test_content_is_written_with_a_version_check(world: World) -> None:
    page = await create(world.editor, world.general, "Notes")
    url = f"/pages/{page['id']}/content"
    assert (await world.editor.client.get(url)).json() == {
        "version": 0,
        "text": "",
        "content": None,
        "snapshot_only": False,
    }

    first = await world.editor.client.put(
        url, json={"base_version": 0, "text": "First line\n\nSecond line"}
    )

    assert first.status_code == 200, first.text
    assert (first.json()["version"], first.json()["text"]) == (1, "First line\nSecond line")
    blocks = first.json()["content"]["content"][0]["content"]
    assert [block["type"] for block in blocks] == ["blockContainer"] * 3
    assert blocks[0]["content"][0]["content"] == [{"type": "text", "text": "First line"}]
    # A writer that read version 0 is told, and nothing is overwritten.
    stale = await world.admin.client.put(url, json={"base_version": 0, "text": "Overwrite"})
    assert stale.status_code == 409
    assert "version 1" in stale.json()["detail"]
    assert (await world.admin.client.get(url)).json()["text"] == "First line\nSecond line"
    second = await world.admin.client.put(url, json={"base_version": 1, "text": "Rewritten"})
    assert (second.json()["version"], second.json()["text"]) == (2, "Rewritten")
    stored = (await world.editor.client.get(f"/pages/{page['id']}")).json()
    assert (stored["version"], stored["updated_by_id"]) == (2, str(world.admin.id))


async def test_only_doc_pages_take_text_over_http(world: World) -> None:
    board = await create(world.editor, world.general, "Board", kind="whiteboard")

    response = await world.editor.client.put(
        f"/pages/{board['id']}/content", json={"base_version": 0, "text": "x"}
    )

    assert response.status_code == 409
    assert (await world.editor.client.get(f"/pages/{board['id']}/content")).status_code == 200


# --- Revisions --------------------------------------------------------------


async def test_save_a_version_and_restore_it(world: World) -> None:
    page = await create(world.editor, world.general, "Spec")
    url = f"/pages/{page['id']}/revisions"
    await write(world.editor, page, "Version one")

    saved = await world.editor.client.post(url, json={"label": "Approved"})

    assert saved.status_code == 201, saved.text
    assert (saved.json()["kind"], saved.json()["label"]) == ("manual", "Approved")
    assert (saved.json()["title"], saved.json()["created_by_name"]) == ("Spec", "Editor")
    await write(world.admin, page, "Version two, not saved by anyone")
    detail = (await world.editor.client.get(f"{url}/{saved.json()['id']}")).json()
    assert detail["text"] == "Version one"
    assert detail["content"]["type"] == "doc"

    restored = await world.editor.client.post(f"{url}/{saved.json()['id']}/restore")

    assert restored.status_code == 201, restored.text
    assert (restored.json()["kind"], restored.json()["restored_from_id"]) == (
        "restore",
        saved.json()["id"],
    )
    content = (await world.editor.client.get(f"/pages/{page['id']}/content")).json()
    assert (content["text"], content["version"]) == ("Version one", 3)
    # The restore is a new revision, and what it replaced was kept first: nothing is lost.
    listed = (await world.editor.client.get(url)).json()
    assert [revision["kind"] for revision in listed] == ["restore", "auto", "manual"]
    replaced = (await world.editor.client.get(f"{url}/{listed[1]['id']}")).json()
    assert replaced["text"] == "Version two, not saved by anyone"
    assert replaced["created_by_id"] == str(world.admin.id)


async def test_a_version_written_by_hand_has_no_agent(world: World, db: AsyncSession) -> None:
    page = await create(world.editor, world.general, "Spec")
    url = f"/pages/{page['id']}/revisions"

    saved = await world.editor.client.post(url, json={"label": "Approved"})

    assert saved.json()["agent"] is None
    assert (await world.editor.client.get(url)).json()[0]["agent"] is None
    detail = await world.editor.client.get(f"{url}/{saved.json()['id']}")
    assert detail.json()["agent"] is None


@pytest.mark.parametrize("agent", [PageRevisionAgent.MCP, PageRevisionAgent.ASSISTANT])
async def test_a_version_kept_for_an_agent_names_it_and_keeps_the_person_as_author(
    world: World, db: AsyncSession, agent: PageRevisionAgent
) -> None:
    page = await create(world.editor, world.general, "Spec")
    await store_revision_blocks(
        db,
        world.editor,
        page,
        revision_block("draft", "Draft"),
        agent_revision=service.AgentRevision(agent, "Drafted"),
    )
    revision = await db.scalar(
        select(PageRevision).where(PageRevision.page_id == uuid.UUID(page["id"]))
    )

    assert revision is not None
    assert revision.created_by_id == world.editor.id
    url = f"/pages/{page['id']}/revisions"
    for listed in [
        (await world.editor.client.get(url)).json()[0],
        (await world.editor.client.get(f"{url}/{revision.id}")).json(),
    ]:
        assert (listed["agent"], listed["label"]) == (agent.value, "Drafted")
        assert listed["created_by_name"] == "Editor"


async def test_a_revision_accepts_only_known_agents(world: World, db: AsyncSession) -> None:
    page = await create(world.editor, world.general, "Spec")
    revision = (await world.editor.client.post(f"/pages/{page['id']}/revisions", json={})).json()

    with pytest.raises(DBAPIError):
        await db.execute(
            update(PageRevision)
            .where(PageRevision.id == uuid.UUID(revision["id"]))
            .values(agent="x")
        )
    await db.rollback()


async def test_revisions_belong_to_their_page_and_follow_its_access(world: World) -> None:
    page = await create(world.owner, world.general, "Open", level_rank=0)
    other = await create(world.owner, world.general, "Other", level_rank=0)
    await write(world.owner, page, "Text")
    revision = (await world.owner.client.post(f"/pages/{page['id']}/revisions", json={})).json()

    through_other_page = await world.owner.client.get(
        f"/pages/{other['id']}/revisions/{revision['id']}"
    )
    restore_elsewhere = await world.owner.client.post(
        f"/pages/{other['id']}/revisions/{revision['id']}/restore"
    )
    assert (through_other_page.status_code, restore_elsewhere.status_code) == (404, 404)
    # A viewer reads the history but does not restore it.
    viewer_url = f"/pages/{page['id']}/revisions/{revision['id']}"
    assert (await world.viewer.client.get(viewer_url)).json()["text"] == "Text"
    assert (await world.viewer.client.post(f"{viewer_url}/restore")).status_code == 403
    await world.owner.client.put(f"/pages/{page['id']}/level", json={"level_rank": 30})
    assert (await world.viewer.client.get(viewer_url)).status_code == 404
    assert (await world.admin.client.get(f"/pages/{page['id']}/revisions")).status_code == 404


async def test_revisions_keep_the_level_the_page_had_when_they_were_kept(
    api: Api, world: World
) -> None:
    page = await create(world.owner, world.general, "Merger", level_rank=30)
    revisions = f"/pages/{page['id']}/revisions"
    await write(world.owner, page, "Target: Initech at 40M")
    secret = (await world.owner.client.post(revisions, json={})).json()
    await world.owner.client.patch(f"/pages/{page['id']}", json={"title": "Plans"})
    await write(world.owner, page, "Nothing to see")
    lowered = await world.owner.client.put(
        f"/pages/{page['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert lowered.status_code == 200
    public = (await world.owner.client.post(revisions, json={})).json()
    capped, _ = await api.token(world.owner, max_level_rank=0)

    for reader in (world.viewer.client, capped):
        listed = await reader.get(revisions)
        assert [revision["id"] for revision in listed.json()] == [public["id"]]
        assert "Merger" not in listed.text
        assert (await reader.get(f"{revisions}/{secret['id']}")).status_code == 404
    assert len((await world.owner.client.get(revisions)).json()) == 2
    # Who cannot read a revision cannot restore it either.
    refused = await world.admin.client.post(f"{revisions}/{secret['id']}/restore")
    assert refused.status_code == 404

    restored = await world.owner.client.post(f"{revisions}/{secret['id']}/restore")

    # The page goes back to the level of the revision: the old text never reaches more people.
    assert restored.status_code == 201, restored.text
    assert await level_of(world.owner, page) == 30
    assert (await world.viewer.client.get(f"/pages/{page['id']}")).status_code == 404
    change = (await api.audit(world.owner, world.acme, action="page.change_level"))[0]
    assert (change["metadata"]["from"], change["metadata"]["to"]) == (0, 30)
    content = (await world.owner.client.get(f"/pages/{page['id']}/content")).json()
    assert content["text"] == "Target: Initech at 40M"


async def test_automatic_revisions_keep_what_an_edit_replaces_at_most_every_ten_minutes(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = await create(world.editor, world.general, "Journal")
    for text in ("one", "two", "three"):
        await write(world.editor, page, text)
    assert (await db.scalars(select(PageRevision.id))).all() == []

    # Ten minutes later the next edit keeps the state it replaces, once.
    monkeypatch.setattr(service, "AUTO_REVISION_INTERVAL", timedelta(0))
    await write(world.editor, page, "four")
    monkeypatch.undo()
    await write(world.editor, page, "five")

    revisions = (await world.editor.client.get(f"/pages/{page['id']}/revisions")).json()
    assert [revision["kind"] for revision in revisions] == ["auto"]
    detail = await world.editor.client.get(f"/pages/{page['id']}/revisions/{revisions[0]['id']}")
    assert detail.json()["text"] == "three"


# --- Events -----------------------------------------------------------------


async def test_events_carry_content_to_subscribers_and_never_to_the_audit_log(
    api: Api, world: World
) -> None:
    received: list[Event] = []

    async def on_event(session: AsyncSession, event: Event) -> None:
        received.append(event)

    events.subscribe(on_event)
    try:
        page = await create(world.editor, world.general, "Secret title")
        child = await create(world.editor, world.general, "Child", parent_id=page["id"])
        await world.editor.client.patch(f"/pages/{page['id']}", json={"title": "New secret title"})
        await write(world.editor, page, "Body text")
        await world.editor.client.post(f"/pages/{page['id']}/revisions", json={})
        await world.owner.client.put(f"/pages/{page['id']}/level", json={"level_rank": 20})
        await world.owner.client.post(f"/pages/{child['id']}/move", json={"parent_id": None})
        await world.owner.client.delete(f"/pages/{page['id']}")
        await world.owner.client.post(f"/pages/{page['id']}/restore")
        await world.owner.client.delete(f"/pages/{page['id']}")
        await world.owner.client.post(f"/pages/{page['id']}/purge")
    finally:
        events.unsubscribe(on_event)

    emitted = [event for event in received if event.action.startswith("page")]
    assert [event.action for event in emitted] == [
        "page.create",
        "page.create",
        "page.rename",
        "page.change_content",
        "page_revision.create",
        "page.change_level",
        "page.move",
        "page.trash",
        "page.restore",
        "page.trash",
        "page.purge",
    ]
    by_action = {event.action: event for event in emitted}
    assert {event.workspace_id for event in emitted} == {uuid.UUID(world.acme)}
    assert by_action["page.rename"].payload == {"title": "New secret title"}
    assert by_action["page.change_content"].payload == {
        "text": "Body text",
        "text_changed": True,
        "version": 1,
    }
    assert by_action["page.change_content"].actor_user_id == world.editor.id
    assert by_action["page.change_level"].payload == {
        "page_ids": [uuid.UUID(page["id"]), uuid.UUID(child["id"])],
        "access_user_ids": [world.editor.id],
    }
    assert by_action["page.purge"].payload == {"page_ids": [uuid.UUID(page["id"])]}

    audit = await api.audit(world.owner, world.acme)
    recorded = [entry for entry in audit if entry["action"].startswith("page")]
    # Frequent content signals are not audited; titles and text are never stored there.
    assert "page.change_content" not in {entry["action"] for entry in recorded}
    assert len(recorded) == len(emitted) - 1
    assert "ecret title" not in str(recorded)
    assert "Body text" not in str(recorded)


# --- What the server derives from a document --------------------------------


def test_text_extraction_is_tolerant_of_unknown_nodes() -> None:
    doc = document.load(None)
    fragment = doc.get(document.FRAGMENT, type=XmlFragment)
    with doc.transaction():
        group = fragment.children.append(XmlElement("blockGroup"))
        block = group.children.append(XmlElement("blockContainer", {"id": "1"}))
        paragraph = block.children.append(XmlElement("paragraph"))
        text = paragraph.children.append(XmlText())
        text.insert(len(text), "Plain ")
        text.insert(len(text), "bold", {"bold": {}})
        paragraph.children.append(XmlElement("hardBreak"))
        paragraph.children.append(XmlElement("futureMention", {"id": "m-1"})).children.append(
            XmlText("@someone")
        )
        paragraph.children.append(XmlText(" after"))
        # A block type this server has never heard of, nested in unknown containers.
        widget = group.children.append(XmlElement("futureWidget", {"caption": "Its caption"}))
        cell = widget.children.append(XmlElement("futureRow")).children.append(
            XmlElement("futureCell")
        )
        cell.children.append(XmlText("Deep text"))
        group.children.append(XmlElement("blockContainer")).children.append(XmlElement("paragraph"))

    assert document.plain_text(doc) == "Plain bold\n@someone after\nDeep text\nIts caption"
    snapshot = document.to_json(doc)
    paragraph_json = snapshot["content"][0]["content"][0]["content"][0]
    assert paragraph_json["content"][:2] == [
        {"type": "text", "text": "Plain "},
        {"type": "text", "text": "bold", "marks": [{"type": "bold"}]},
    ]
    # The snapshot holds everything needed to rebuild the document, unknown nodes included.
    copy = document.load(None)
    document.replace_content(copy, snapshot)
    assert document.to_json(copy) == snapshot
    assert document.plain_text(copy) == document.plain_text(doc)


def test_a_compact_page_mention_keeps_its_setting_through_a_round_trip() -> None:
    target = str(uuid.uuid4())
    doc = document.load(None)
    fragment = doc.get(document.FRAGMENT, type=XmlFragment)
    with doc.transaction():
        paragraph = fragment.children.append(XmlElement("paragraph"))
        paragraph.children.append(XmlText("See "))
        compact = paragraph.children.append(XmlElement(document.PAGE_MENTION))
        compact.attributes[document.MENTION_ATTRIBUTE] = target
        compact.attributes["compact"] = True
        compact.attributes["marks"] = [{"type": "bold"}]
        paragraph.children.append(
            XmlElement(document.PAGE_MENTION, {document.MENTION_ATTRIBUTE: target})
        )

    snapshot = document.to_json(doc)
    shortened, plain = snapshot["content"][0]["content"][1:]
    assert shortened == {
        "type": document.PAGE_MENTION,
        "marks": [{"type": "bold"}],
        "attrs": {"compact": True, "pageId": target},
    }
    # A mention written before the setting existed reads as it always did.
    assert plain == {"type": document.PAGE_MENTION, "attrs": {"pageId": target}}
    copy = document.load(None)
    document.replace_content(copy, snapshot)
    assert document.to_json(copy) == snapshot
    assert document.references(snapshot)[1] == {uuid.UUID(target)}
    # The editor writes the default out: it is the same mention as one without it.
    with_default = {**plain, "attrs": {**plain["attrs"], "compact": False}}
    assert writing_edits.fingerprint(plain) == writing_edits.fingerprint(with_default)
    with_compact = {**plain, "attrs": {**plain["attrs"], "compact": True}}
    assert writing_edits.fingerprint(plain) != writing_edits.fingerprint(with_compact)


def test_values_that_json_cannot_hold_never_block_storing() -> None:
    doc = document.load(None)
    fragment = doc.get(document.FRAGMENT, type=XmlFragment)
    with doc.transaction():
        node = fragment.children.append(XmlElement("paragraph"))
        node.attributes["level"] = 2.0
        node.attributes["ratio"] = float("nan")
        node.attributes["blob"] = b"\x00\x01"
        node.attributes["name"] = "nul\x00byte"
        node.children.append(XmlText("a\x00b"))
        deep = fragment.children.append(XmlElement("deep"))
        for _ in range(3000):
            deep = deep.children.append(XmlElement("deep"))

    # Too deep to walk: nothing is derived, and the document can still be stored.
    assert document.derive(doc) == ("", None)
    with doc.transaction():
        del fragment.children[1]
    text, snapshot = document.derive(doc)
    assert text == "ab"
    assert json.loads(json.dumps(snapshot, allow_nan=False)) == {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "attrs": {"level": 2, "name": "nulbyte"},
                "content": [{"type": "text", "text": "ab"}],
            }
        ],
    }


# --- Moves that widen the audience -------------------------------------------


async def test_moving_into_a_wider_project_is_previewed_and_confirmed(
    api: Api, world: World
) -> None:
    root = await create(world.owner, world.secret, "Plans", level_rank=10)
    await create(world.owner, world.secret, "Numbers", parent_id=root["id"], level_rank=20)
    url = f"/pages/{root['id']}/move"
    into_general = {"project_id": world.general, "parent_id": None}
    expected = {
        "from_project_id": world.secret,
        "to_project_id": world.general,
        "items": 2,
        # The editor (clearance 10) reads Plans; the viewer (0) reads neither page;
        # the owner and the admin already read both.
        "gained_total": 1,
        "gained_access": [{"role": "editor", "clearance_rank": 10, "count": 1}],
        "widening": True,
        "files_staying": [],
        "site_offline": None,
    }

    preview = await world.owner.client.post(url, json={**into_general, "dry_run": True})
    assert preview.status_code == 200, preview.text
    assert (preview.json()["applied"], preview.json()["move_change"]) == (False, expected)
    assert preview.json()["project_id"] == world.secret
    refused = await world.owner.client.post(url, json=into_general)
    assert (refused.status_code, refused.json()["code"]) == (
        409,
        "page.widening_confirmation_required",
    )
    assert refused.json()["params"]["move_change"] == expected
    assert (await world.editor.client.get(f"/pages/{root['id']}")).status_code == 404
    token, _ = await api.token(world.owner)
    through_token = await token.post(url, json={**into_general, "confirm_widening": True})
    assert (through_token.status_code, through_token.json()["code"]) == (
        403,
        "auth.session_required",
    )

    moved = await world.owner.client.post(url, json={**into_general, "confirm_widening": True})
    assert moved.status_code == 200, moved.text
    assert (moved.json()["applied"], moved.json()["project_id"]) == (True, world.general)
    assert (await world.editor.client.get(f"/pages/{root['id']}")).status_code == 200

    # Back to fewer readers, or within the project: nothing to confirm, even with a token.
    narrowed = await token.post(url, json={"project_id": world.secret, "parent_id": None})
    assert narrowed.status_code == 200, narrowed.text
    assert narrowed.json()["move_change"]["widening"] is False
    reordered = await token.post(url, json={"parent_id": None})
    assert (reordered.status_code, reordered.json()["move_change"]) == (200, None)


async def test_background_work_cannot_move_content_into_a_wider_project(
    db: AsyncSession, world: World
) -> None:
    """What the agent server and automation rules act with: never a widening move."""
    root = await create(world.owner, world.secret, "Plans", level_rank=10)
    principal = await principal_of_user(db, world.owner.id)
    found = await service.get_page(db, principal, uuid.UUID(root["id"]))
    with pytest.raises(ApiError) as refused:
        await service.move_page(
            db,
            principal,
            found,
            project_id=uuid.UUID(world.general),
            parent_id=None,
            before_id=None,
            confirm_widening=True,
        )
    assert refused.value.code == "auth.session_required"
    await db.rollback()
    assert (await world.editor.client.get(f"/pages/{root['id']}")).status_code == 404


def revision_block(block_id: str, text: str, *, kind: str = "paragraph", level: int = 2) -> dict:
    block = document.from_text(text)["content"][0]["content"][0]
    block["attrs"]["id"] = block_id
    if kind == "heading":
        block["content"][0].update(type="heading", attrs={"level": level})
    return block


def revision_document(*blocks: dict) -> Doc:
    doc = document.load(None)
    snapshot = {"type": "doc", "content": [{"type": "blockGroup", "content": list(blocks)}]}
    document.replace_content(doc, snapshot)
    return doc


async def store_revision_blocks(
    db: AsyncSession,
    actor: Actor,
    page: dict,
    *blocks: dict,
    agent_revision: service.AgentRevision | None = None,
) -> None:
    doc = revision_document(*blocks)
    text, snapshot = document.derive(doc)
    await service.store_content(
        db,
        uuid.UUID(page["id"]),
        state=doc.get_update(),
        text=text,
        snapshot=snapshot,
        editor_id=actor.id,
        agent_revision=agent_revision,
    )
    await db.commit()


async def test_revision_comparison_attributes_each_block_and_excludes_living_output(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.editor, world.general, "Release plan")
    url = f"/pages/{page['id']}"
    editor, owner = world.editor.client, world.owner.client
    first = revision_block("milestone", "April")
    obsolete = revision_block("obsolete", "Legacy rollout")
    unchanged = revision_block("keep", "Keep this")
    live = revision_block("live", "source placeholder")
    live["content"] = [
        {"type": "livingBlock", "attrs": {"ruleId": "hidden-rule", "sources": "secret-source"}},
        {"type": "blockGroup", "content": [revision_block("generated", "Confidential generation")]},
    ]
    await store_revision_blocks(db, world.editor, page, first, obsolete, unchanged, live)
    old = (await editor.post(f"{url}/revisions", json={"label": "Before launch"})).json()

    updated = revision_block("milestone", "May")
    await store_revision_blocks(
        db,
        world.editor,
        page,
        updated,
        obsolete,
        unchanged,
        live,
        agent_revision=service.AgentRevision(PageRevisionAgent.MCP, None),
    )

    extra = revision_block("support", "Staff the support desk")
    live["content"][1]["content"] = [revision_block("generated-again", "New secret output")]
    await store_revision_blocks(
        db,
        world.editor,
        page,
        updated,
        extra,
        unchanged,
        live,
        agent_revision=service.AgentRevision(PageRevisionAgent.ASSISTANT, None),
    )
    latest = (await editor.get(f"{url}/revisions")).json()[0]

    for destination in ({}, {"to_revision_id": latest["id"]}):
        response = await owner.get(
            f"{url}/revision-comparison",
            params={"from_revision_id": old["id"], **destination},
        )
        assert response.status_code == 200, response.text
        rows = {row["id"]: row for row in response.json()["rows"]}
        assert {key: row["kind"] for key, row in rows.items()} == {
            "milestone": "changed",
            "obsolete": "removed",
            "support": "added",
            "keep": "same",
        }
        assert rows["milestone"]["before"]["text"] == "April"
        assert rows["milestone"]["after"]["text"] == "May"
        assert rows["milestone"]["author"]["agent"] == "mcp"
        assert rows["obsolete"]["author"]["agent"] == "assistant"
        assert rows["support"]["author"]["agent"] == "assistant"
        assert rows["support"]["author"]["name"] == "Editor"
        assert rows["obsolete"]["can_restore"] == (not destination)
        for secret in (
            "hidden-rule",
            "secret-source",
            "Confidential generation",
            "New secret output",
        ):
            assert secret not in response.text

    denied = await editor.post(
        f"{url}/revisions/{old['id']}/restore-block",
        json={"block_id": "generated", "base_version": 3},
    )
    assert denied.status_code == 404

    reversed_response = await owner.get(
        f"{url}/revision-comparison",
        params={"from_revision_id": latest["id"], "to_revision_id": old["id"]},
    )
    reverse_rows = {row["id"]: row for row in reversed_response.json()["rows"]}
    assert reverse_rows["milestone"]["before"]["text"] == "May"
    assert reverse_rows["obsolete"]["kind"] == "added"
    assert reverse_rows["obsolete"]["author"]["agent"] == "assistant"


async def test_restore_revision_block_keeps_newer_content(
    api: Api, world: World, db: AsyncSession
) -> None:
    page = await create(world.editor, world.general, "Plan", level_rank=0)
    url = f"/pages/{page['id']}"
    editor = world.editor.client
    heading = revision_block("heading", "Launch", kind="heading")
    draft = revision_block("draft", "Pilot first")
    removed = revision_block("date", "Start in May")
    boundary = revision_block("boundary", "Budget", kind="heading")
    await store_revision_blocks(db, world.editor, page, heading, draft, removed, boundary)
    old = (await editor.post(f"{url}/revisions", json={})).json()
    restore = f"{url}/revisions/{old['id']}/restore-block"
    comparison_url = f"{url}/revision-comparison"
    await store_revision_blocks(
        db,
        world.owner,
        page,
        heading,
        revision_block("draft", "Go live at once"),
        revision_block("new", "New checklist"),
        boundary,
        revision_block("budget", "10,000"),
    )

    comparison = await editor.get(comparison_url, params={"from_revision_id": old["id"]})
    assert comparison.status_code == 200, comparison.text
    rows = {row["id"]: row for row in comparison.json()["rows"]}
    assert not rows["heading"]["can_restore"]
    assert rows["draft"]["author"]["name"] == "Olivia Owner"
    assert rows["date"]["can_restore"]
    assert not rows["new"]["can_restore"]
    payload = {"block_id": "date", "base_version": comparison.json()["current_version"]}
    assert (await world.viewer.client.post(restore, json=payload)).status_code == 403
    assert (await editor.post(restore, json={**payload, "base_version": 1})).status_code == 409
    response = await editor.post(restore, json=payload)
    assert response.status_code == 204, response.text
    text = (await editor.get(f"{url}/content")).json()["text"]
    assert text == "Launch\nGo live at once\nStart in May\nNew checklist\nBudget\n10,000"

    response = await editor.post(restore, json={"block_id": "draft", "base_version": 3})
    assert response.status_code == 204, response.text
    text = (await editor.get(f"{url}/content")).json()["text"]
    assert text == "Launch\nPilot first\nStart in May\nNew checklist\nBudget\n10,000"
    listed = (await editor.get(f"{url}/revisions")).json()
    assert [item["kind"] for item in listed] == ["restore", "restore", "auto", "manual"]
    assert [item["restored_from_id"] for item in listed[:2]] == [old["id"], old["id"]]
    snapshot = (await editor.get(f"{url}/revisions/{listed[2]['id']}")).json()
    assert "Go live at once" in snapshot["text"]
    assert "Start in May" not in snapshot["text"]
    audit = await api.audit(world.owner, world.acme, action="page_revision.create")
    assert len([entry for entry in audit if entry["metadata"]["kind"] == "restore"]) == 2
    assert all("Pilot first" not in str(entry["metadata"]) for entry in audit)


@pytest.mark.parametrize(
    ("columns_moved", "intro_deleted"), [(False, True), (False, False), (True, True)]
)
async def test_restore_near_a_column_group(
    world: World, db: AsyncSession, columns_moved: bool, intro_deleted: bool
) -> None:
    page = await create(world.editor, world.general, "Release")
    editor = world.editor.client
    url = f"/pages/{page['id']}"
    columns = {
        "type": document.COLUMN_LIST,
        "attrs": {"id": "columns"},
        "content": [
            {
                "type": document.COLUMN,
                "attrs": {"id": side, "width": 1},
                "content": [revision_block(f"{side}-text", side.title())],
            }
            for side in ("left", "right")
        ],
    }
    intro = revision_block("intro", "Intro")
    heading = revision_block("heading", "Launch", kind="heading")
    next_heading = revision_block("next-heading", "Budget", kind="heading")
    follow = revision_block("follow", "Following block")
    added = revision_block("added", "Later addition")
    await store_revision_blocks(
        db, world.editor, page, heading, columns, intro, follow, next_heading
    )
    saved = (await editor.post(f"{url}/revisions", json={})).json()
    if columns_moved:
        current = [heading, added, follow, next_heading, columns]
        expected = "Launch\nLater addition\nFollowing block\nBudget\nLeft\nRight\nIntro"
    else:
        current = [heading, columns, added, follow, next_heading]
        expected = "Launch\nLeft\nRight\nIntro\nLater addition\nFollowing block\nBudget"
    if not intro_deleted:
        current.insert(1, revision_block("intro", "Intro moved and edited"))
        expected = "Launch\nIntro\nLeft\nRight\nLater addition\nFollowing block\nBudget"
    await store_revision_blocks(db, world.editor, page, *current)

    restored = await editor.post(
        f"{url}/revisions/{saved['id']}/restore-block",
        json={"block_id": "intro", "base_version": 2},
    )

    assert restored.status_code == 204, restored.text
    assert (await editor.get(f"{url}/content")).json()["text"] == expected


async def test_a_paragraph_reordered_past_columns_is_unchanged_until_edited_and_restores_in_place(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.editor, world.general, "Plan")
    editor = world.editor.client
    url = f"/pages/{page['id']}"
    columns = {
        "type": document.COLUMN_LIST,
        "attrs": {"id": "columns"},
        "content": [
            {
                "type": document.COLUMN,
                "attrs": {"id": side, "width": 1},
                "content": [revision_block(f"{side}-text", side.title())],
            }
            for side in ("left", "right")
        ],
    }
    paragraph = revision_block("p", "Before")
    await store_revision_blocks(db, world.editor, page, paragraph, columns)
    saved = (await editor.post(f"{url}/revisions", json={})).json()
    await store_revision_blocks(db, world.editor, page, columns, paragraph)

    compare_url = f"{url}/revision-comparison"
    params = {"from_revision_id": saved["id"]}
    comparison = await editor.get(compare_url, params=params)
    assert comparison.status_code == 200, comparison.text
    rows = comparison.json()["rows"]
    assert [row["id"] for row in rows] == ["left-text", "right-text", "p"]
    assert all(row["kind"] == "same" and row["author"] is None for row in rows)
    assert all(not row["can_restore"] and "moved" not in row for row in rows)

    await store_revision_blocks(db, world.editor, page, columns, revision_block("p", "After"))
    comparison = await editor.get(compare_url, params=params)
    assert comparison.status_code == 200, comparison.text
    result = comparison.json()
    row = next(row for row in result["rows"] if row["id"] == "p")
    assert row["kind"] == "changed"
    assert row["can_restore"]
    assert all(row["kind"] == "same" for row in result["rows"] if row["id"] != "p")

    response = await editor.post(
        f"{url}/revisions/{saved['id']}/restore-block",
        json={"block_id": "p", "base_version": result["current_version"]},
    )
    assert response.status_code == 204, response.text
    content = (await editor.get(f"{url}/content")).json()
    assert content["content"]["content"][0]["content"] == [columns, paragraph]


async def test_restore_block_inserts_at_parent_start_when_it_had_no_previous_sibling(
    world: World, db: AsyncSession
) -> None:
    editor = world.editor.client
    page = await create(world.editor, world.general, "Release")
    url = f"/pages/{page['id']}"
    launch = revision_block("launch", "Launch", kind="heading")
    item = revision_block("item", "Item")
    await store_revision_blocks(
        db, world.editor, page, revision_block("intro", "Intro"), launch, item
    )
    saved = (await editor.post(f"{url}/revisions", json={})).json()
    await store_revision_blocks(
        db, world.editor, page, revision_block("new", "New heading", kind="heading"), launch, item
    )

    restored = await editor.post(
        f"{url}/revisions/{saved['id']}/restore-block",
        json={"block_id": "intro", "base_version": 2},
    )
    assert restored.status_code == 204, restored.text
    assert (await editor.get(f"{url}/content")).json()["text"] == "Intro\nNew heading\nLaunch\nItem"


async def test_restore_block_inserts_at_parent_start_if_its_previous_siblings_were_deleted(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.editor, world.general, "Release")
    editor = world.editor.client
    url = f"/pages/{page['id']}"
    launch = revision_block("launch", "Launch", kind="heading")
    intro = revision_block("intro", "Intro")
    budget = revision_block("budget", "Budget", kind="heading")
    await store_revision_blocks(db, world.editor, page, launch, intro, budget)
    saved = (await editor.post(f"{url}/revisions", json={})).json()
    await store_revision_blocks(db, world.editor, page, budget)

    restored = await editor.post(
        f"{url}/revisions/{saved['id']}/restore-block",
        json={"block_id": "intro", "base_version": 2},
    )

    assert restored.status_code == 204, restored.text
    assert (await editor.get(f"{url}/content")).json()["text"] == "Intro\nBudget"


async def test_comparison_and_restore_follow_block_placement(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    editor = world.editor.client
    heading = revision_block("launch", "Launch", kind="heading")
    budget = revision_block("budget", "Budget", kind="heading")
    draft = revision_block("draft", "Pilot first")
    moved = revision_block("date", "Start in May")
    fee = revision_block("fee", "Fees")
    total = revision_block("total", "Total")
    await store_revision_blocks(db, world.editor, page, heading, draft, moved, budget, fee, total)
    old = (await editor.post(f"{url}/revisions", json={})).json()
    await store_revision_blocks(db, world.editor, page, heading, draft, budget, total, fee, moved)
    compare_url = f"{url}/revision-comparison"
    source = {"from_revision_id": old["id"]}
    comparison = await editor.get(compare_url, params=source)
    assert comparison.status_code == 200, comparison.text
    rows = {row["id"]: row for row in comparison.json()["rows"]}
    assert all(row["kind"] == "same" and row["author"] is None for row in rows.values())
    assert rows["date"]["before"] == rows["date"]["after"]
    assert not rows["date"]["can_restore"]
    assert all(not row["can_restore"] for row in rows.values())

    await store_revision_blocks(
        db,
        world.editor,
        page,
        heading,
        revision_block("draft", "Launch now"),
        budget,
        total,
        fee,
        revision_block("date", "Start in June"),
    )
    restore = f"{url}/revisions/{old['id']}/restore-block"
    comparison = await editor.get(compare_url, params=source)
    assert comparison.status_code == 200, comparison.text
    rows = {row["id"]: row for row in comparison.json()["rows"]}
    assert rows["draft"]["can_restore"]
    assert rows["date"]["kind"] == "changed"
    assert rows["date"]["before"] != rows["date"]["after"]
    assert rows["date"]["can_restore"]
    response = await editor.post(restore, json={"block_id": "date", "base_version": 3})
    assert response.status_code == 204, response.text
    text = (await editor.get(f"{url}/content")).json()["text"]
    assert text == "Launch\nLaunch now\nBudget\nTotal\nFees\nStart in May"


async def test_restore_inserts_a_deleted_block_after_its_nearest_surviving_previous_sibling(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    editor = world.editor.client
    a, b, c, d = (revision_block(letter, letter.upper()) for letter in "abcd")
    await store_revision_blocks(db, world.editor, page, a, b, c, d)
    saved = (await editor.post(f"{url}/revisions", json={})).json()
    await store_revision_blocks(
        db, world.editor, page, revision_block("x", "X"), b, revision_block("y", "Y"), a
    )
    compare_url = f"{url}/revision-comparison"
    params = {"from_revision_id": saved["id"]}
    comparison = await editor.get(compare_url, params=params)
    assert comparison.status_code == 200, comparison.text
    before = comparison.json()
    row = next(row for row in before["rows"] if row["id"] == "d")
    assert row["kind"] == "removed"
    assert row["can_restore"]

    response = await editor.post(
        f"{url}/revisions/{saved['id']}/restore-block",
        json={"block_id": "d", "base_version": before["current_version"]},
    )

    assert response.status_code == 204, response.text
    assert (await editor.get(f"{url}/content")).json()["text"] == "X\nB\nD\nY\nA"
    after = (await editor.get(compare_url, params=params)).json()
    assert after["current_version"] == before["current_version"] + 1


async def test_restore_replaces_a_body_in_its_current_column_and_preserves_its_child(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    editor = world.editor.client
    a = revision_block("a", "A")
    child = revision_block("child", "Original child")
    a["content"].append({"type": "blockGroup", "content": [child]})
    left = {
        "type": document.COLUMN,
        "attrs": {"id": "left", "width": 1},
        "content": [revision_block("previous-left", "Old left column")],
    }
    columns = {
        "type": document.COLUMN_LIST,
        "attrs": {"id": "columns"},
        "content": [
            left,
            {
                "type": document.COLUMN,
                "attrs": {"id": "right", "width": 1},
                "content": [revision_block("b", "B")],
            },
        ],
    }
    await store_revision_blocks(db, world.editor, page, a, columns)
    saved = (await editor.post(f"{url}/revisions", json={})).json()
    moved = revision_block("a", "Edited A")
    moved["content"].append(
        {"type": "blockGroup", "content": [revision_block("child", "Edited child")]}
    )
    left["content"] = [moved]
    await store_revision_blocks(db, world.editor, page, columns)

    comparison = await editor.get(
        f"{url}/revision-comparison", params={"from_revision_id": saved["id"]}
    )
    assert comparison.status_code == 200, comparison.text
    result = comparison.json()
    rows = {row["id"]: row for row in result["rows"]}
    assert rows["a"]["can_restore"]
    assert rows["child"]["can_restore"]

    restore_url = f"{url}/revisions/{saved['id']}/restore-block"
    response = await editor.post(
        restore_url,
        json={"block_id": "a", "base_version": result["current_version"]},
    )
    assert response.status_code == 204, response.text
    content = (await editor.get(f"{url}/content")).json()
    [restored_columns] = content["content"]["content"][0]["content"]
    [restored] = restored_columns["content"][0]["content"]
    assert restored["content"] == [a["content"][0], moved["content"][1]]

    response = await editor.post(
        restore_url, json={"block_id": "child", "base_version": content["version"]}
    )
    assert response.status_code == 204, response.text
    assert (await editor.get(f"{url}/content")).json()["text"] == "A\nOriginal child\nB"


@pytest.mark.parametrize("destination", ["moved_parent", "surviving_sibling", "document_start"])
async def test_restore_a_deleted_child_uses_its_parent_then_previous_sibling_then_document_start(
    world: World, db: AsyncSession, destination: str
) -> None:
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    editor = world.editor.client
    parent = revision_block("parent", "Parent")
    child = revision_block("child", "Child")
    sibling = revision_block("sibling", "Sibling")
    nearer = revision_block("nearer", "Nearer sibling")
    parent["content"].append({"type": "blockGroup", "content": [sibling, nearer, child]})
    other = revision_block("other", "Other")
    await store_revision_blocks(db, world.editor, page, parent, other)
    saved = (await editor.post(f"{url}/revisions", json={})).json()
    parent["content"].pop()
    column = {
        "type": document.COLUMN,
        "attrs": {"id": "left", "width": 1},
        "content": [],
    }
    columns = {
        "type": document.COLUMN_LIST,
        "attrs": {"id": "columns"},
        "content": [
            column,
            {
                "type": document.COLUMN,
                "attrs": {"id": "right", "width": 1},
                "content": [revision_block("right-text", "Right")],
            },
        ],
    }
    if destination == "moved_parent":
        column["content"] = [parent]
        current = [other, columns]
    elif destination == "surviving_sibling":
        column["content"] = [sibling, revision_block("new", "New")]
        current = [other, columns]
    else:
        current = [other]
    await store_revision_blocks(db, world.editor, page, *current)

    comparison = await editor.get(
        f"{url}/revision-comparison", params={"from_revision_id": saved["id"]}
    )
    assert comparison.status_code == 200, comparison.text
    result = comparison.json()
    row = next(row for row in result["rows"] if row["id"] == "child")
    assert row["kind"] == "removed"
    assert row["can_restore"]

    response = await editor.post(
        f"{url}/revisions/{saved['id']}/restore-block",
        json={"block_id": "child", "base_version": result["current_version"]},
    )
    assert response.status_code == 204, response.text
    content = (await editor.get(f"{url}/content")).json()["content"]["content"][0]["content"]
    if destination == "moved_parent":
        parent["content"].append({"type": "blockGroup", "content": [child]})
        assert content == [other, columns]
    elif destination == "surviving_sibling":
        column["content"].insert(1, child)
        assert content == [other, columns]
    else:
        assert content == [child, other]


async def test_restore_replaces_a_changed_body_in_place_after_a_new_preceding_block(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    editor = world.editor.client
    a, b, x = (revision_block(letter, letter.upper()) for letter in "abx")
    await store_revision_blocks(db, world.editor, page, a, b)
    saved = (await editor.post(f"{url}/revisions", json={})).json()
    edited = revision_block("a", "Edited A")
    edited["content"][0]["attrs"]["textAlignment"] = "right"
    await store_revision_blocks(db, world.editor, page, x, edited, b)

    comparison = await editor.get(
        f"{url}/revision-comparison", params={"from_revision_id": saved["id"]}
    )
    assert comparison.status_code == 200, comparison.text
    result = comparison.json()
    row = next(row for row in result["rows"] if row["id"] == "a")
    assert row["kind"] == "changed"
    assert row["can_restore"]

    response = await editor.post(
        f"{url}/revisions/{saved['id']}/restore-block",
        json={"block_id": "a", "base_version": result["current_version"]},
    )
    assert response.status_code == 204, response.text
    content = (await editor.get(f"{url}/content")).json()
    assert content["text"] == "X\nA\nB"
    assert content["content"]["content"][0]["content"] == [x, a, b]


async def test_restore_replaces_a_heading_level_in_place(world: World, db: AsyncSession) -> None:
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    editor = world.editor.client
    title = revision_block("title", "Title", kind="heading", level=1)
    section = revision_block("section", "Section", kind="heading", level=2)
    paragraph = revision_block("p", "Body")
    await store_revision_blocks(db, world.editor, page, title, section, paragraph)
    saved = (await editor.post(f"{url}/revisions", json={})).json()
    updated_section = revision_block("section", "Section", kind="heading", level=1)
    await store_revision_blocks(db, world.editor, page, title, updated_section, paragraph)

    comparison = await editor.get(
        f"{url}/revision-comparison", params={"from_revision_id": saved["id"]}
    )
    assert comparison.status_code == 200, comparison.text
    result = comparison.json()
    rows = {row["id"]: row for row in result["rows"]}
    assert rows["section"]["kind"] == "changed"
    assert rows["section"]["can_restore"]
    assert rows["p"]["kind"] == "same"

    response = await editor.post(
        f"{url}/revisions/{saved['id']}/restore-block",
        json={"block_id": "section", "base_version": result["current_version"]},
    )
    assert response.status_code == 204, response.text
    content = (await editor.get(f"{url}/content")).json()
    assert content["content"]["content"][0]["content"] == [title, section, paragraph]


async def test_comparison_keeps_a_block_stationary_when_a_preceding_heading_was_deleted(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    editor = world.editor.client
    heading = revision_block("heading", "Heading", kind="heading")
    a = revision_block("a", "A")
    await store_revision_blocks(db, world.editor, page, heading, a)
    saved = (await editor.post(f"{url}/revisions", json={})).json()
    await store_revision_blocks(db, world.editor, page, a)
    comparison = await editor.get(
        f"{url}/revision-comparison", params={"from_revision_id": saved["id"]}
    )
    assert comparison.status_code == 200, comparison.text
    result = comparison.json()
    row = next(row for row in result["rows"] if row["id"] == "a")
    assert row["kind"] == "same"
    assert row["before"] == row["after"]
    assert not row["can_restore"]

    response = await editor.post(
        f"{url}/revisions/{saved['id']}/restore-block",
        json={"block_id": "a", "base_version": result["current_version"]},
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "page.revision_block_unchanged"
    content = (await editor.get(f"{url}/content")).json()
    assert (content["version"], content["text"]) == (result["current_version"], "A")


async def test_comparison_handles_a_large_adjacent_pair_reorder() -> None:
    blocks = [revision_block(str(i), f"Paragraph {i}") for i in range(10_000)]
    reordered = blocks.copy()
    reordered[::2], reordered[1::2] = blocks[1::2], blocks[::2]
    before = revision_document(*blocks).get_update()
    after = revision_document(*reordered).get_update()

    start = time.perf_counter()
    rows = revisions.compare(
        before,
        after,
        old_version=1,
        new_version=2,
        history=[],
        final_author=RevisionChangeAuthor(name=None, agent=None, at=datetime.now(UTC)),
    )
    elapsed = time.perf_counter() - start

    assert len(rows) == 10_000
    assert all(row.kind == "same" and row.author is None for row in rows)
    assert elapsed < 8, f"Comparison took {elapsed:.2f} seconds"


@pytest.mark.parametrize("complete_history", [True, False])
async def test_ambiguous_reorders_do_not_affect_content_changes_or_proven_attribution(
    world: World, db: AsyncSession, complete_history: bool
) -> None:
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    revisions_url = f"{url}/revisions"
    a, b, c, d, e = (revision_block(letter, letter.upper()) for letter in "abcde")
    await store_revision_blocks(db, world.editor, page, a, b, c, d, e)
    original = (await world.editor.client.post(revisions_url, json={})).json()
    edited = revision_block("e", "Edited E")
    await store_revision_blocks(db, world.owner, page, a, b, c, d, edited)
    assert (await world.owner.client.post(revisions_url, json={})).status_code == 201
    await store_revision_blocks(db, world.admin, page, b, c, d, a, edited)
    if complete_history:
        assert (await world.admin.client.post(revisions_url, json={})).status_code == 201
    await store_revision_blocks(db, world.editor, page, b, c, a, d, edited)
    latest = (await world.editor.client.post(revisions_url, json={})).json()

    comparison = await world.editor.client.get(
        f"{url}/revision-comparison",
        params={"from_revision_id": original["id"], "to_revision_id": latest["id"]},
    )
    assert comparison.status_code == 200, comparison.text
    rows = {row["id"]: row for row in comparison.json()["rows"]}
    assert all(rows[key]["kind"] == "same" and rows[key]["author"] is None for key in "abcd")
    assert rows["e"]["kind"] == "changed"
    assert rows["e"]["author"]["name"] == ("Olivia Owner" if complete_history else None)
    assert rows["e"]["author"]["agent"] is None


async def test_comparison_bounds_checkpoint_processing_and_runs_it_off_the_event_loop(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = world.editor.client
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    saved = []
    for index in range(revisions.MAX_COMPARISON_CHECKPOINTS + 3):
        await store_revision_blocks(db, world.editor, page, revision_block("plan", str(index)))
        response = await editor.post(f"{url}/revisions", json={})
        assert response.status_code == 201, response.text
        saved.append(response.json()["id"])

    layout_threads = []
    layout = revisions._layout

    def record_layout(doc: Doc):
        layout_threads.append(get_ident())
        return layout(doc)

    monkeypatch.setattr(revisions, "_layout", record_layout)
    for distance in (revisions.MAX_COMPARISON_CHECKPOINTS, len(saved) - 1):
        layout_threads.clear()
        response = await editor.get(
            f"{url}/revision-comparison",
            params={"from_revision_id": saved[0], "to_revision_id": saved[distance]},
        )
        assert response.status_code == 200, response.text
        [row] = response.json()["rows"]
        assert (row["before"]["text"], row["after"]["text"]) == ("0", str(distance))
        assert get_ident() not in layout_threads
        if distance == revisions.MAX_COMPARISON_CHECKPOINTS:
            assert row["author"]["name"] == "Editor"
            assert len(layout_threads) == distance + 1
        else:
            assert row["author"]["name"] is None
            assert row["author"]["agent"] is None
            assert len(layout_threads) == 2


async def test_migration_clears_legacy_agent_credit_from_a_same_account_browser_edit(
    world: World, db: AsyncSession
) -> None:
    editor = world.editor.client
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    draft = revision_block("draft", "Draft")
    await store_revision_blocks(db, world.editor, page, draft)
    original = (await editor.post(f"{url}/revisions", json={})).json()
    # Before provenance was tracked, the delayed agent checkpoint could include both edits.
    await store_revision_blocks(
        db,
        world.editor,
        page,
        draft,
        revision_block("agent", "Agent edit"),
        revision_block("browser", "Browser edit"),
    )
    legacy = (await editor.post(f"{url}/revisions", json={})).json()
    await db.execute(
        update(PageRevision)
        .where(PageRevision.id == uuid.UUID(legacy["id"]))
        .values(agent=PageRevisionAgent.MCP, content_author_id=world.editor.id)
    )
    await db.commit()
    await run_migration("3d64fe820fc0")

    comparison = await editor.get(
        f"{url}/revision-comparison",
        params={"from_revision_id": original["id"], "to_revision_id": legacy["id"]},
    )
    assert comparison.status_code == 200, comparison.text
    changes = [row for row in comparison.json()["rows"] if row["kind"] == "added"]
    assert {row["after"]["text"] for row in changes} == {"Agent edit", "Browser edit"}
    assert all(row["author"]["name"] is None and row["author"]["agent"] is None for row in changes)


async def test_comparison_credits_the_content_editor_and_keeps_the_checkpoint_saver(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.editor, world.general, "Plan")
    url = f"/pages/{page['id']}"
    editor, owner = world.editor.client, world.owner.client
    await store_revision_blocks(db, world.editor, page, revision_block("plan", "Draft"))
    original = (await editor.post(f"{url}/revisions", json={})).json()
    await store_revision_blocks(db, world.editor, page, revision_block("plan", "Approved"))
    saved = (await owner.post(f"{url}/revisions", json={"label": "Approved"})).json()
    assert saved["created_by_id"] == str(world.owner.id)
    assert saved["created_by_name"] == "Olivia Owner"

    # A later page metadata edit by the checkpoint saver is independent of the content edit.
    assert (await owner.patch(url, json={"title": "Approved plan"})).status_code == 200
    for target in ({}, {"to_revision_id": saved["id"]}):
        comparison = await owner.get(
            f"{url}/revision-comparison", params={"from_revision_id": original["id"], **target}
        )
        assert comparison.status_code == 200, comparison.text
        [row] = comparison.json()["rows"]
        assert row["author"]["name"] == "Editor"
        assert row["author"]["agent"] is None


async def test_selective_restore_and_compare_respect_revision_level(
    world: World, db: AsyncSession
) -> None:
    page = await create(world.owner, world.general, "Release", level_rank=30)
    url = f"/pages/{page['id']}"
    owner = world.owner.client
    await store_revision_blocks(db, world.owner, page, revision_block("plan", "Secret plan"))
    secret = (await owner.post(f"{url}/revisions", json={})).json()
    await store_revision_blocks(db, world.owner, page, revision_block("plan", "Public plan"))
    lowered = await owner.put(f"{url}/level", json={"level_rank": 0, "confirm_lowering": True})
    assert lowered.status_code == 200
    public = (await owner.post(f"{url}/revisions", json={})).json()
    compare_url = f"{url}/revision-comparison"
    assert (
        await world.viewer.client.get(compare_url, params={"from_revision_id": secret["id"]})
    ).status_code == 404
    assert (
        await world.viewer.client.get(
            compare_url, params={"from_revision_id": public["id"], "to_revision_id": secret["id"]}
        )
    ).status_code == 404
    comparison = await owner.get(compare_url, params={"from_revision_id": secret["id"]})
    assert comparison.status_code == 200, comparison.text
    assert not comparison.json()["rows"][0]["can_restore"]
    refused = await owner.post(
        f"{url}/revisions/{secret['id']}/restore-block",
        json={"block_id": "plan", "base_version": comparison.json()["current_version"]},
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "page.revision_level"
    assert await level_of(world.owner, page) == 0
    response = await world.viewer.client.get(f"{url}/content")
    assert response.json()["text"] == "Public plan"


async def test_tree_move_receipt_restores_order_and_checks_actor_and_changes(world: World) -> None:
    editor = world.editor
    root = f"/projects/{world.general}/pages"
    first = await create(editor, world.general, "First")
    # The next physical sibling is private to another person. Its position is not exposed.
    await create(world.owner, world.general, "Private", private=True)
    parent = await create(editor, world.general, "Parent")
    page_id = first["id"]
    url = f"/pages/{page_id}/move"

    async def move(**target):
        response = await editor.client.post(url, json={**target, "remember": True})
        assert response.status_code == 200, response.text
        token = response.json()["undo_token"]
        assert token
        return {"parent_id": None, "undo_token": token}

    undo = await move(parent_id=parent["id"])
    assert await titles(editor.client, root) == ["Parent"]
    assert (await world.owner.client.post(url, json=undo)).status_code == 409
    assert (await editor.client.post(url, json=undo)).status_code == 200
    assert await titles(editor.client, root) == ["First", "Parent"]
    assert await titles(world.owner.client, root) == ["First", "Private", "Parent"]
    assert (await editor.client.post(url, json=undo)).status_code == 409

    undo = await move(parent_id=None)
    assert await titles(editor.client, root) == ["Parent", "First"]
    other = await world.owner.client.post(url, json={"parent_id": parent["id"]})
    assert other.status_code == 200, other.text
    assert (await editor.client.post(url, json=undo)).status_code == 409
    assert await titles(editor.client, f"/pages/{parent['id']}/children") == ["First"]


async def test_tree_move_receipt_respects_changed_clearance(world: World) -> None:
    editor = world.editor
    first = await create(editor, world.general, "First")
    parent = await create(editor, world.general, "Parent")
    url = f"/pages/{first['id']}/move"
    moved = await editor.client.post(url, json={"parent_id": parent["id"], "remember": True})
    assert moved.status_code == 200, moved.text
    raised = await world.owner.client.put(f"/pages/{parent['id']}/level", json={"level_rank": 30})
    assert raised.status_code == 200, raised.text
    result = await editor.client.post(
        url, json={"parent_id": None, "undo_token": moved.json()["undo_token"]}
    )
    assert result.status_code == 404
    assert "First" not in result.text


async def test_move_undo_refuses_a_descendant_that_became_private(world: World, api: Api) -> None:
    actor = world.editor
    granted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{actor.id}", json={"clearance_rank": 30}
    )
    assert granted.status_code == 200, granted.text
    destination = await api.create_project(world.owner, world.acme, "Destination")
    parent = await create(actor, world.general, "Parent")
    child = await create(world.owner, world.general, "Child", parent_id=parent["id"])
    url = f"/pages/{parent['id']}/move"
    moved = await actor.client.post(
        url, json={"project_id": destination["id"], "parent_id": None, "remember": True}
    )
    assert moved.status_code == 200, moved.text
    privacy = await world.owner.client.put(
        f"/pages/{child['id']}/privacy", json={"mode": "author", "confirm": True}
    )
    assert privacy.status_code == 200, privacy.text
    refused = await actor.client.post(
        url, json={"parent_id": None, "undo_token": moved.json()["undo_token"]}
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "page.move_history_changed"
    saved = (await world.owner.client.get(f"/pages/{child['id']}")).json()
    assert saved["parent_id"] == parent["id"]
    assert saved["project_id"] == destination["id"]


async def test_move_undo_ignores_new_hidden_siblings(world: World) -> None:
    folder = await create(world.editor, world.general, "Folder")
    page = await create(world.editor, world.general, "Page", parent_id=folder["id"])
    url = f"/pages/{page['id']}/move"
    moved = await world.editor.client.post(url, json={"parent_id": None, "remember": True})
    assert moved.status_code == 200, moved.text
    await create(world.owner, world.general, "Private", parent_id=folder["id"], private=True)
    undone = await world.editor.client.post(
        url, json={"parent_id": None, "undo_token": moved.json()["undo_token"]}
    )
    assert undone.status_code == 200, undone.text
    assert undone.json()["parent_id"] == folder["id"]
    assert await titles(world.editor.client, f"/pages/{folder['id']}/children") == ["Page"]


async def test_reorder_undo_ignores_a_new_private_child(world: World) -> None:
    actor = world.editor
    folder = await create(actor, world.general, "Folder")
    first = await create(actor, world.general, "First", parent_id=folder["id"])
    await create(actor, world.general, "Second", parent_id=folder["id"])
    url = f"/pages/{first['id']}/move"
    moved = await actor.client.post(url, json={"parent_id": folder["id"], "remember": True})
    assert moved.status_code == 200, moved.text
    await create(world.owner, world.general, "Private", parent_id=first["id"], private=True)
    assert await titles(actor.client, f"/pages/{first['id']}/children") == []

    undone = await actor.client.post(
        url, json={"parent_id": None, "undo_token": moved.json()["undo_token"]}
    )
    assert undone.status_code == 200, undone.text
    assert await titles(actor.client, f"/pages/{folder['id']}/children") == ["First", "Second"]


async def test_consecutive_reorder_undo_rebases_renumbered_siblings(world: World) -> None:
    actor = world.editor
    a, b, c = [await create(actor, world.general, name) for name in ("A", "B", "C")]
    root = f"/projects/{world.general}/pages"

    async def move(page, order, *, token=None, replay=None):
        response = await actor.client.post(
            f"/pages/{page['id']}/move",
            json={"parent_id": None, "remember": True, "undo_token": token},
            headers={change_history.REPLAY_HEADER: replay} if replay else {},
        )
        assert response.status_code == 200, response.text
        assert await titles(actor.client, root) == order
        return response.json()

    first = await move(a, ["B", "C", "A"])
    second = await move(b, ["C", "A", "B"])
    undone_b = await move(b, ["B", "C", "A"], token=second["undo_token"])
    undone_a = await move(
        a, ["A", "B", "C"], token=first["undo_token"], replay=undone_b["undo_replay"]
    )
    redone_a = await move(a, ["B", "C", "A"], token=undone_a["undo_token"])
    await move(b, ["C", "A", "B"], token=undone_b["undo_token"], replay=redone_a["undo_replay"])

    remembered = await move(c, ["A", "B", "C"])
    other = await world.owner.client.post(f"/pages/{a['id']}/move", json={"parent_id": None})
    assert other.status_code == 200, other.text
    refused = await actor.client.post(
        f"/pages/{c['id']}/move", json={"parent_id": None, "undo_token": remembered["undo_token"]}
    )
    assert refused.status_code == 409, refused.text


async def test_reorder_undo_preserves_a_collaborators_confidentiality_change(world: World) -> None:
    actor = world.editor
    granted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{actor.id}", json={"clearance_rank": 30}
    )
    assert granted.status_code == 200, granted.text
    folder = await create(actor, world.general, "Confidential", level_rank=30)
    sibling = await create(actor, world.general, "Sibling")
    page = await create(actor, world.general, "Page", parent_id=folder["id"])
    page_url = f"/pages/{page['id']}"
    reorder_url = f"/pages/{sibling['id']}/move"

    moved = await actor.client.post(f"{page_url}/move", json={"parent_id": None, "remember": True})
    assert moved.status_code == 200, moved.text
    reordered = await actor.client.post(reorder_url, json={"parent_id": None, "remember": True})
    assert reordered.status_code == 200, reordered.text
    lowered = await world.owner.client.put(
        f"{page_url}/level", json={"level_rank": 10, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text

    undone = await actor.client.post(
        reorder_url,
        json={
            "parent_id": None,
            "before_id": page["id"],
            "undo_token": reordered.json()["undo_token"],
        },
    )
    assert undone.status_code == 200, undone.text
    assert undone.json()["undo_replay"]
    assert await titles(actor.client, f"/projects/{world.general}/pages") == [
        "Confidential",
        "Sibling",
        "Page",
    ]
    refused = await actor.client.post(
        f"{page_url}/move",
        headers={change_history.REPLAY_HEADER: undone.json()["undo_replay"]},
        json={"parent_id": folder["id"], "undo_token": moved.json()["undo_token"]},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "page.move_history_changed"
    assert await level_of(actor, page) == 10


async def test_move_undo_reports_the_same_conflict_for_hidden_and_visible_changes(
    world: World, api: Api
) -> None:
    actor = world.editor
    granted = await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{actor.id}", json={"clearance_rank": 30}
    )
    assert granted.status_code == 200, granted.text
    destination = (await api.create_project(world.owner, world.acme, "Destination"))["id"]

    async def moved_page(title):
        page = await create(actor, world.general, title)
        url = f"/pages/{page['id']}/move"
        moved = await actor.client.post(
            url, json={"project_id": destination, "parent_id": None, "remember": True}
        )
        assert moved.status_code == 200, moved.text
        return page["id"], url, {"parent_id": None, "undo_token": moved.json()["undo_token"]}

    hidden_parent, hidden_url, hidden_undo = await moved_page("Parent")
    visible_parent, visible_url, visible_undo = await moved_page("Other parent")
    await create(world.owner, destination, "Private", parent_id=hidden_parent, private=True)
    await create(world.owner, destination, "Visible", parent_id=visible_parent)
    assert await titles(actor.client, f"/pages/{hidden_parent}/children") == []
    hidden = await actor.client.post(hidden_url, json=hidden_undo)
    visible = await actor.client.post(visible_url, json=visible_undo)
    assert hidden.status_code == visible.status_code == 409
    assert hidden.json() == visible.json()
    assert hidden.json()["detail"] == change_history.MESSAGE
