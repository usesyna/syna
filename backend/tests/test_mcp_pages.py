"""Organising pages and reading their history through the MCP server, exactly as far as the
pages API lets the same token go."""

import uuid

import pytest

from syna.mcp import pages as pages_tools
from syna.mcp.server import rate_limit

from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok
from .test_mcp_conversations import revoke
from .test_whiteboards_nesting import page

READ_TOOLS = {"list_trash"}
WRITE_TOOLS = {"set_page_icon", "move_page", "trash_page", "restore_page"}


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def token(api: Api, actor: Actor, **fields) -> str:
    _, created = await api.token(actor, **fields)
    return created["token"]


# --- The catalogue ------------------------------------------------------------


async def test_read_only_tokens_get_the_reading_tools_only(api: Api, world: World) -> None:
    sample = await page(world.editor, world.general, "Handbook", level_rank=0)
    async with connect(await token(api, world.editor, read_only=True)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        refused = await call(client, "set_page_icon", id=sample["id"], icon="📄")
    assert names >= READ_TOOLS
    assert not names & WRITE_TOOLS
    assert refused.error["code"] == "tool.not_found"
    async with connect(await token(api, world.editor)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert names >= READ_TOOLS | WRITE_TOOLS
    # No purge, no restoring of a revision, no change of who reads a page.
    assert not any("purge" in name or "level" in name or "share" in name for name in names)


# --- Icons and order ----------------------------------------------------------


async def test_an_icon_is_set_listed_and_removed(api: Api, world: World) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    other = await page(world.editor, world.general, "Notes", level_rank=0)
    async with connect(await token(api, world.editor)) as client:
        created = await ok(
            client, "create_page", project_id=world.general, title="Runbook", icon="🚀"
        )
        set_icon = await ok(client, "set_page_icon", id=handbook["id"], icon="📚")
        listed = await ok(client, "list_pages", project_id=world.general)
        removed = await ok(client, "set_page_icon", id=handbook["id"])
        read = await ok(client, "get_page", id=handbook["id"])
    assert created.data["page"]["icon"] == "🚀"
    assert set_icon.data["page"]["icon"] == "📚"
    # The tree in its order, with icons: what an agent needs to see the result of a change.
    nodes = listed.data["pages"]
    assert [(n["title"], n["icon"], n["order"]) for n in nodes] == [
        ("Handbook", "📚", 0),
        ("Notes", None, 1),
        ("Runbook", "🚀", 2),
    ]
    assert removed.data["page"]["icon"] is None
    assert read.data["page"]["icon"] is None
    stored = (await world.editor.client.get(f"/pages/{handbook['id']}")).json()
    assert stored["icon"] is None
    assert (await world.editor.client.get(f"/pages/{other['id']}")).json()["icon"] is None
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert [(e["metadata"]["tool"], e["target_id"]) for e in reversed(events)] == [
        ("create_page", created.data["page"]["id"]),
        ("set_page_icon", handbook["id"]),
        ("set_page_icon", handbook["id"]),
    ]
    assert all(e["metadata"]["token_id"] for e in events)


@pytest.mark.parametrize("icon", ["star", ":party-parrot:", "A🙂", "1", "📄 📄", "é", "x" * 65])
async def test_only_a_standard_emoji_is_an_icon(api: Api, world: World, icon: str) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    async with connect(await token(api, world.editor)) as client:
        refused = await call(client, "set_page_icon", id=handbook["id"], icon=icon)
        on_create = await call(
            client, "create_page", project_id=world.general, title="x", icon=icon
        )
    assert refused.error["code"] == on_create.error["code"] == "request.invalid"
    stored = (await world.editor.client.get(f"/pages/{handbook['id']}")).json()
    assert stored["icon"] is None


@pytest.mark.parametrize("icon", ["📄", "👩‍💻", "🇮🇹", "👍🏽", "1️⃣", "🗂️"])
async def test_the_emoji_of_the_picker_are_accepted(api: Api, world: World, icon: str) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    async with connect(await token(api, world.editor)) as client:
        done = await ok(client, "set_page_icon", id=handbook["id"], icon=icon)
    assert done.data["page"]["icon"] == icon


# --- Moving -------------------------------------------------------------------


async def titles(actor: Actor, url: str) -> list[str]:
    response = await actor.client.get(url)
    assert response.status_code == 200, response.text
    return [node["title"] for node in response.json()]


async def test_pages_are_moved_reordered_and_audited(api: Api, world: World) -> None:
    a, b, c = [await page(world.editor, world.general, title, level_rank=0) for title in "ABC"]
    roots = f"/projects/{world.general}/pages"
    async with connect(await token(api, world.editor)) as client:
        first = await ok(client, "move_page", id=c["id"], before_id=a["id"])
        listed = await ok(client, "list_pages", project_id=world.general)
        await ok(client, "move_page", id=c["id"])
        under = await ok(client, "move_page", id=a["id"], parent_id=b["id"])
        children = await ok(client, "list_pages", parent_id=b["id"])
        not_a_sibling = await call(client, "move_page", id=c["id"], before_id=a["id"])
        inside = await call(client, "move_page", id=b["id"], parent_id=a["id"])
        itself = await call(client, "move_page", id=b["id"], parent_id=b["id"])
    assert first.data["page"]["parent_id"] is None
    assert [(n["title"], n["order"]) for n in listed.data["pages"]] == [
        ("C", 0),
        ("A", 1),
        ("B", 2),
    ]
    assert await titles(world.editor, roots) == ["B", "C"]
    assert under.data["page"]["parent_id"] == b["id"]
    assert [n["title"] for n in children.data["pages"]] == ["A"]
    assert not_a_sibling.error["code"] == inside.error["code"] == itself.error["code"]
    assert not_a_sibling.error["code"] == "request.conflict"
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert [(e["metadata"]["tool"], e["target_id"]) for e in reversed(events)] == [
        ("move_page", c["id"]),
        ("move_page", c["id"]),
        ("move_page", a["id"]),
    ]
    assert all(e["metadata"]["token_id"] for e in events)
    # Titles are content: never in the audit metadata.
    assert not {"A", "B", "C"} & {str(v) for e in events for v in e["metadata"].values()}


async def test_a_page_moved_under_a_more_confidential_one_takes_its_level(
    api: Api, world: World
) -> None:
    notes = await page(world.owner, world.general, "Notes", level_rank=0)
    vault = await page(world.owner, world.general, "Vault", level_rank=20)
    async with connect(await token(api, world.owner)) as client:
        moved = await ok(client, "move_page", id=notes["id"], parent_id=vault["id"])
    assert moved.data["page"]["level"]["rank"] == 20
    assert (await world.owner.client.get(f"/pages/{notes['id']}")).json()["level_rank"] == 20


async def test_a_row_stays_in_its_database(api: Api, world: World) -> None:
    from .database_support import create_database, create_row

    database = await create_database(world.owner, world.general, "Pumps", level_rank=0)
    row = await create_row(world.owner, database, "Pump A")
    async with connect(await token(api, world.owner)) as client:
        refused = await call(client, "move_page", id=row["id"])
    assert refused.error["code"] == "request.conflict"


async def test_a_move_to_another_project_follows_the_api(api: Api, world: World) -> None:
    lab = await api.create_project(world.owner, world.acme, "Lab")
    idea = await page(world.owner, world.general, "Idea", level_rank=10)
    detail = await page(world.owner, world.general, "Detail", level_rank=10, parent_id=idea["id"])
    async with connect(await token(api, world.owner)) as client:
        moved = await ok(client, "move_page", id=idea["id"], project_id=lab["id"])
        elsewhere = await call(client, "move_page", id=idea["id"], project_id=world.other_general)
    assert moved.data["page"]["project"]["id"] == lab["id"]
    assert (await world.owner.client.get(f"/pages/{detail['id']}")).json()["project_id"] == lab[
        "id"
    ]
    assert elsewhere.error["code"] == "request.conflict"
    assert "another workspace" in elsewhere.error["message"]


async def test_a_move_that_widens_the_audience_is_left_to_a_person(api: Api, world: World) -> None:
    root = await page(world.owner, world.secret, "Plans", level_rank=10)
    await page(world.owner, world.secret, "Numbers", parent_id=root["id"], level_rank=20)
    rest, created = await api.token(world.owner)
    into_general = {"project_id": world.general, "parent_id": None}
    by_api = await rest.post(f"/pages/{root['id']}/move", json=into_general)
    confirmed = await rest.post(
        f"/pages/{root['id']}/move", json={**into_general, "confirm_widening": True}
    )
    async with connect(created["token"]) as client:
        refused = await call(client, "move_page", id=root["id"], project_id=world.general)
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        # Moving to a project with fewer readers widens nothing.
        general_root = await page(world.owner, world.general, "Open", level_rank=10)
        narrowed = await ok(client, "move_page", id=general_root["id"], project_id=world.secret)
    assert by_api.status_code == 409
    assert confirmed.json()["code"] == "auth.session_required"
    assert refused.error["code"] == by_api.json()["code"]
    assert refused.error["code"] == "page.widening_confirmation_required"
    assert refused.error["params"]["move_change"] == by_api.json()["params"]["move_change"]
    assert refused.error["params"]["move_change"]["widening"] is True
    assert narrowed.data["page"]["project"]["id"] == world.secret
    # Nothing that changes who reads a page is offered.
    assert "confirm_widening" not in tools["move_page"].input_schema["properties"]
    assert "dry_run" not in tools["move_page"].input_schema["properties"]
    assert (await world.owner.client.get(f"/pages/{root['id']}")).json()["project_id"] == (
        world.secret
    )


# --- Trash --------------------------------------------------------------------


async def test_pages_are_trashed_listed_and_restored(api: Api, world: World) -> None:
    team = await page(world.editor, world.general, "Team", level_rank=0)
    child = await page(world.editor, world.general, "Child", level_rank=0, parent_id=team["id"])
    other = await page(world.editor, world.general, "Other", level_rank=0)
    async with connect(await token(api, world.editor)) as client:
        trashed = await ok(client, "trash_page", id=team["id"])
        listed = await ok(client, "list_trash", project_id=world.general)
        tree = await ok(client, "list_pages", project_id=world.general)
        not_twice = await call(client, "trash_page", id=team["id"])
        restored = await ok(client, "restore_page", id=team["id"])
        not_in_trash = await call(client, "restore_page", id=team["id"])
        again = await ok(client, "list_trash", project_id=world.general)
    assert trashed.data["trashed_pages"] == 2
    assert trashed.data["in_trash"] is True
    # One entry per subtree trashed together, with when it goes for good.
    assert [(p["id"], p["title"]) for p in listed.data["pages"]] == [(team["id"], "Team")]
    assert listed.data["pages"][0]["purge_at"] > listed.data["pages"][0]["trashed_at"]
    assert [p["id"] for p in tree.data["pages"]] == [other["id"]]
    assert not_twice.error["code"] == not_in_trash.error["code"] == "request.conflict"
    assert restored.data["restored_pages"] == 2
    assert again.data["pages"] == []
    for sample in (team, child):
        stored = (await world.editor.client.get(f"/pages/{sample['id']}")).json()
        assert stored["trashed_at"] is None
    by_api = await world.editor.client.get(f"/projects/{world.general}/trash")
    assert by_api.json() == []
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert [(e["metadata"]["tool"], e["target_id"]) for e in reversed(events)] == [
        ("trash_page", team["id"]),
        ("restore_page", team["id"]),
    ]
    # The sub-pages taken along are named, so that the entry is listed only to who reads them.
    assert [e["metadata"]["page_ids"] for e in events] == [[child["id"]], [child["id"]]]


async def test_the_trash_lists_what_the_api_lists(api: Api, world: World) -> None:
    open_page = await page(world.owner, world.general, "Lunch", level_rank=0)
    inner = await page(world.owner, world.general, "Roadmap", level_rank=10)
    vault = await page(world.owner, world.general, "Merger", level_rank=20)
    for sample in (open_page, inner, vault):
        assert (await world.owner.client.delete(f"/pages/{sample['id']}")).status_code == 204
    rest, _ = await api.token(world.editor)
    by_api = (await rest.get(f"/projects/{world.general}/trash")).json()
    async with connect(await token(api, world.editor)) as client:
        listed = await ok(client, "list_trash", project_id=world.general)
        paged = await ok(client, "list_trash", project_id=world.general, limit=1)
        rest_of = await ok(
            client,
            "list_trash",
            project_id=world.general,
            limit=1,
            offset=paged.data["next_offset"],
        )
    async with connect(await token(api, world.editor, max_level_rank=0)) as client:
        capped = await ok(client, "list_trash", project_id=world.general)
    assert [p["id"] for p in listed.data["pages"]] == [p["id"] for p in by_api]
    assert {p["title"] for p in listed.data["pages"]} == {"Lunch", "Roadmap"}
    assert "Merger" not in listed.dump()
    assert [p["title"] for p in capped.data["pages"]] == ["Lunch"]
    assert (len(paged.data["pages"]), paged.data["next_offset"]) == (1, 1)
    assert rest_of.data["pages"][0]["id"] != paged.data["pages"][0]["id"]


async def test_the_trash_needs_the_editor_role_and_a_reachable_project(
    api: Api, world: World
) -> None:
    rest, created = await api.token(world.viewer)
    refused_by_api = await rest.get(f"/projects/{world.general}/trash")
    missing = str(uuid.uuid4())
    async with connect(created["token"]) as client:
        refused = await call(client, "list_trash", project_id=world.general)
    async with connect(await token(api, world.editor)) as client:
        hidden = await call(client, "list_trash", project_id=world.secret)
        absent = await call(client, "list_trash", project_id=missing)
    async with connect(await token(api, world.owner, project_ids=[world.secret])) as client:
        outside = await call(client, "list_trash", project_id=world.general)
        inside = await ok(client, "list_trash", project_id=world.secret)
    assert refused_by_api.status_code == 403
    assert refused.error["code"] == refused_by_api.json()["code"] == "permission.role_required"
    assert hidden.error == absent.error == outside.error
    assert inside.data["pages"] == []


async def test_a_subtree_with_pages_beyond_the_caller_stays_out_of_the_trash(
    api: Api, world: World
) -> None:
    team = await page(world.owner, world.general, "Team", level_rank=0)
    hidden = await page(world.owner, world.general, "Layoffs", level_rank=30, parent_id=team["id"])
    async with connect(await token(api, world.editor)) as client:
        refused = await call(client, "trash_page", id=team["id"])
    by_api = await world.editor.client.delete(f"/pages/{team['id']}")
    assert by_api.status_code == 403
    # The service refuses with a plain 403, which a tool answers with the generic code.
    assert refused.error["code"] == "permission.denied"
    assert "sub-pages you cannot access" in refused.error["message"]
    assert "Layoffs" not in refused.dump()
    for sample in (team, hidden):
        stored = (await world.owner.client.get(f"/pages/{sample['id']}")).json()
        assert stored["trashed_at"] is None


async def test_a_child_of_a_trashed_page_is_restored_at_the_root(api: Api, world: World) -> None:
    team = await page(world.editor, world.general, "Team", level_rank=0)
    child = await page(world.editor, world.general, "Child", level_rank=0, parent_id=team["id"])
    async with connect(await token(api, world.editor)) as client:
        await ok(client, "trash_page", id=child["id"])
        await ok(client, "trash_page", id=team["id"])
        restored = await ok(client, "restore_page", id=child["id"])
    assert restored.data["page"]["parent_id"] is None
    assert (await world.editor.client.get(f"/pages/{team['id']}")).json()["trashed_at"]


async def test_no_purge_is_offered(api: Api, world: World) -> None:
    async with connect(await token(api, world.owner)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        refused = await call(client, "purge_page", id=str(uuid.uuid4()))
    assert not any("purge" in name for name in names)
    assert refused.error["code"] == "tool.not_found"


# --- Scope --------------------------------------------------------------------

# Each write tool: its arguments for a page, and the request of the API that does the same.
WRITES = {
    "set_page_icon": (
        lambda page_id: {"id": page_id, "icon": "📄"},
        "patch",
        "/pages/{}",
        {"icon": "📄"},
    ),
    "move_page": (lambda page_id: {"id": page_id}, "post", "/pages/{}/move", {"parent_id": None}),
    "trash_page": (lambda page_id: {"id": page_id}, "delete", "/pages/{}", None),
    "restore_page": (lambda page_id: {"id": page_id}, "post", "/pages/{}/restore", None),
}


async def scope_pages(world: World, name: str) -> tuple[dict, dict]:
    """A page of General at level 10 and one of Secret at level 0, in the state the tool needs."""
    internal = await page(world.owner, world.general, "Roadmap", level_rank=10)
    secret = await page(world.owner, world.secret, "Payroll", level_rank=0)
    if name == "restore_page":
        for sample in (internal, secret):
            assert (await world.owner.client.delete(f"/pages/{sample['id']}")).status_code == 204
    return internal, secret


@pytest.mark.parametrize("name", sorted(WRITES))
async def test_what_is_out_of_reach_cannot_be_changed(api: Api, world: World, name: str) -> None:
    """A page of a project the token is not limited to, one above its level cap, one of a
    project nobody reaches and one that does not exist all answer alike."""
    internal, secret = await scope_pages(world, name)
    arguments = WRITES[name][0]
    capped = await token(api, world.editor, max_level_rank=0)
    limited = await token(api, world.owner, project_ids=[world.secret])
    async with connect(await token(api, world.editor)) as client:
        baseline = (await call(client, name, **arguments(str(uuid.uuid4())))).error
        hidden = await call(client, name, **arguments(secret["id"]))
    async with connect(capped) as client:
        above_cap = await call(client, name, **arguments(internal["id"]))
    async with connect(limited) as client:
        outside = await call(client, name, **arguments(internal["id"]))
        inside = await call(client, name, **arguments(secret["id"]))
    assert baseline["code"] == "page.not_found"
    assert hidden.error == above_cap.error == outside.error == baseline
    assert not inside.is_error, inside.text


@pytest.mark.parametrize("name", sorted(WRITES))
async def test_a_viewer_is_refused_like_the_api_refuses_them(
    api: Api, world: World, name: str
) -> None:
    arguments, method, path, body = WRITES[name]
    rest, created = await api.token(world.viewer)
    sample = await page(world.owner, world.general, "Open", level_rank=0)
    if name == "restore_page":
        assert (await world.owner.client.delete(f"/pages/{sample['id']}")).status_code == 204
    response = await rest.request(method, path.format(sample["id"]), json=body)
    async with connect(created["token"]) as client:
        refused = await call(client, name, **arguments(sample["id"]))
    assert response.status_code == 403
    assert refused.error["code"] == response.json()["code"] == "permission.role_required"
    stored = (await world.owner.client.get(f"/pages/{sample['id']}")).json()
    assert (stored["icon"], stored["parent_id"]) == (None, None)


# --- A token revoked while the call runs ----------------------------------------


async def test_a_token_revoked_during_a_write_changes_nothing(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every write ends with the audit entry, where the call is checked again: a token
    revoked before that rolls back what the call did, whichever tool it is."""
    parent = await page(world.owner, world.general, "Parent", level_rank=0)
    sample = await page(world.owner, world.general, "Handbook", level_rank=0)
    current: dict = {}
    audit = pages_tools._audit_write

    async def revoked_meanwhile(*args, **kwargs):
        await revoke(current["id"])
        return await audit(*args, **kwargs)

    monkeypatch.setattr(pages_tools, "_audit_write", revoked_meanwhile)
    before = {
        p["id"]: (await world.owner.client.get(f"/pages/{p['id']}")).json()
        for p in (parent, sample)
    }
    attempts = {
        "set_page_icon": {"id": sample["id"], "icon": "📄"},
        "move_page": {"id": sample["id"], "parent_id": parent["id"]},
        "trash_page": {"id": sample["id"]},
    }
    for name, arguments in attempts.items():
        _, current = await api.token(world.editor)
        async with connect(current["token"]) as client:
            await client.list_tools()
            late = await call(client, name, **arguments)
        assert late.error["code"] == "auth.token_revoked", name
    for page_id, stored in before.items():
        assert (await world.owner.client.get(f"/pages/{page_id}")).json() == stored
    assert await api.audit(world.owner, world.acme, action="mcp.write") == []
