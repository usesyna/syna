"""Workspaces, projects, the review inbox and sources through the MCP server, exactly as far as
the API lets the same token go: icons, creating and renaming projects, deciding on facts that
wait for review, and reading the sources of a project.

Nothing here changes who can read anything.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.connections.models import Connection, ConnectionState
from syna.memory import service as memory
from syna.memory.models import FactOrigin

from .conftest import Actor, Api, World
from .connection_fakes import TOKEN, WEBHOOK_SECRET, Scenario, install, item
from .mcp_support import call, connect, ok
from .search_support import note
from .test_connections_api import activate, create


async def token(api: Api, actor: Actor, **fields) -> str:
    _, created = await api.token(actor, **fields)
    return created["token"]


async def mcp_writes(api: Api, world: World) -> list[tuple[str, str]]:
    """(tool, target) of the ``mcp.write`` entries of Acme, oldest first."""
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert all(event["metadata"]["token_id"] for event in events)
    return [(event["metadata"]["tool"], event["target_id"]) for event in reversed(events)]


async def make_project_admin(world: World, actor: Actor, project_id: str) -> None:
    response = await world.owner.client.post(
        f"/projects/{project_id}/members", json={"user_id": str(actor.id), "role": "admin"}
    )
    assert response.status_code == 201, response.text


def _same_refusal(refused, nonexistent) -> None:
    assert refused.error == nonexistent.error, (refused.text, nonexistent.text)
    assert refused.text == nonexistent.text


# --- Icons ----------------------------------------------------------------------


async def test_a_workspace_icon_is_set_and_removed_by_who_administers_it(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.admin)) as client:
        done = await ok(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
        listed = await ok(client, "list_workspaces")
        stored = (await world.owner.client.get(f"/workspaces/{world.acme}")).json()
        removed = await ok(client, "set_workspace_icon", workspace_id=world.acme)
    assert done.data["workspace"] == {"id": world.acme, "name": "Acme", "icon": "🚀"}
    assert "🚀" in done.text
    assert stored["icon"] == "🚀"
    icons = {w["id"]: w["icon"] for w in listed.data["workspaces"]}
    assert icons[world.acme] == "🚀"
    assert removed.data["workspace"]["icon"] is None
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).json()["icon"] is None
    # Audited as the API change, and as a write made through MCP with the token.
    assert await mcp_writes(api, world) == [
        ("set_workspace_icon", world.acme),
        ("set_workspace_icon", world.acme),
    ]
    changes = await api.audit(world.owner, world.acme, action="workspace.update")
    assert [e["metadata"]["changes"]["icon"] for e in reversed(changes)] == [
        {"from": None, "to": "🚀"},
        {"from": "🚀", "to": None},
    ]


async def test_only_an_admin_of_the_workspace_sets_its_icon(api: Api, world: World) -> None:
    async with connect(await token(api, world.owner)) as client:
        assert not (
            await call(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
        ).is_error
    for actor in (world.editor, world.viewer):
        async with connect(await token(api, actor)) as client:
            if actor is world.viewer:
                # A viewer's token is not read-only: the tool is listed, the role refuses.
                assert "set_workspace_icon" in {t.name for t in (await client.list_tools()).tools}
            refused = await call(client, "set_workspace_icon", workspace_id=world.acme, icon="🌍")
        assert refused.error["code"] == "permission.role_required"
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).json()["icon"] == "🚀"
    assert len(await mcp_writes(api, world)) == 1


async def test_a_workspace_out_of_reach_answers_like_one_that_does_not_exist(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.admin)) as client:
        missing = await call(
            client, "set_workspace_icon", workspace_id=str(uuid.uuid4()), icon="🚀"
        )
        other = await call(client, "set_workspace_icon", workspace_id=world.other, icon="🚀")
    _same_refusal(other, missing)
    assert missing.error["code"] == "workspace.not_found"
    # A token limited to another workspace does not reach this one either.
    async with connect(await token(api, world.owner, workspace_id=world.other)) as client:
        elsewhere = await call(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
    assert elsewhere.error["code"] == "workspace.not_found"
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).json()["icon"] is None
    assert await mcp_writes(api, world) == []


async def test_a_token_limited_to_projects_does_not_administer_the_workspace(
    api: Api, world: World
) -> None:
    limited = await token(api, world.admin, project_ids=[world.general])
    async with connect(limited) as client:
        refused = await call(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
    assert refused.error["code"] == "permission.role_required"
    # A token capped at a level still administers it: levels play no part in an icon.
    async with connect(await token(api, world.admin, max_level_rank=0)) as client:
        capped = await ok(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
    assert capped.data["workspace"]["icon"] == "🚀"


async def test_a_project_icon_is_set_and_removed_by_who_administers_it(
    api: Api, world: World
) -> None:
    await make_project_admin(world, world.editor, world.general)
    async with connect(await token(api, world.editor)) as client:
        done = await ok(client, "set_project_icon", project_id=world.general, icon="📚")
        listed = await ok(client, "list_projects", workspace_id=world.acme)
        stored = (await world.owner.client.get(f"/projects/{world.general}")).json()
        removed = await ok(client, "set_project_icon", project_id=world.general)
    assert done.data["project"]["icon"] == "📚"
    assert done.data["project"]["workspace"] == {"id": world.acme, "name": "Acme"}
    assert done.data["project"]["role"] == "admin"
    assert stored["icon"] == "📚"
    assert {p["id"]: p["icon"] for p in listed.data["projects"]}[world.general] == "📚"
    assert removed.data["project"]["icon"] is None
    assert (await world.owner.client.get(f"/projects/{world.general}")).json()["icon"] is None
    assert await mcp_writes(api, world) == [
        ("set_project_icon", world.general),
        ("set_project_icon", world.general),
    ]
    changes = await api.audit(world.owner, world.acme, action="project.change_icon")
    assert [(e["metadata"]["from"], e["metadata"]["to"]) for e in reversed(changes)] == [
        (None, "📚"),
        ("📚", None),
    ]


async def test_only_an_admin_of_the_project_sets_its_icon(api: Api, world: World) -> None:
    for actor in (world.editor, world.viewer):
        async with connect(await token(api, actor)) as client:
            refused = await call(client, "set_project_icon", project_id=world.general, icon="📚")
        assert refused.error["code"] == "permission.role_required"
    for actor in (world.admin, world.owner):
        async with connect(await token(api, actor)) as client:
            await ok(client, "set_project_icon", project_id=world.general, icon="📚")
    assert (await world.owner.client.get(f"/projects/{world.general}")).json()["icon"] == "📚"
    assert [tool for tool, _ in await mcp_writes(api, world)] == ["set_project_icon"] * 2


async def test_a_project_outside_the_limits_of_the_token_does_not_exist(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.admin, project_ids=[world.general])) as client:
        ours = await ok(client, "set_project_icon", project_id=world.general, icon="📚")
        outside = await call(client, "set_project_icon", project_id=world.secret, icon="🔒")
        missing = await call(client, "set_project_icon", project_id=str(uuid.uuid4()), icon="🔒")
    assert ours.data["project"]["icon"] == "📚"
    _same_refusal(outside, missing)
    assert missing.error["code"] == "project.not_found"
    async with connect(await token(api, world.owner, workspace_id=world.other)) as client:
        elsewhere = await call(client, "set_project_icon", project_id=world.general, icon="🔒")
    assert elsewhere.error["code"] == "project.not_found"
    assert (await world.owner.client.get(f"/projects/{world.secret}")).json()["icon"] is None
    # A token capped at a level still administers the project.
    async with connect(await token(api, world.admin, max_level_rank=0)) as client:
        capped = await ok(client, "set_project_icon", project_id=world.general, icon="🗂️")
    assert capped.data["project"]["icon"] == "🗂️"


@pytest.mark.parametrize("icon", ["star", ":party-parrot:", "A🙂", "1", "📄 📄", "é", "x" * 65])
async def test_only_a_standard_emoji_is_an_icon_of_a_workspace_or_project(
    api: Api, world: World, icon: str
) -> None:
    async with connect(await token(api, world.admin)) as client:
        workspace = await call(client, "set_workspace_icon", workspace_id=world.acme, icon=icon)
        project = await call(client, "set_project_icon", project_id=world.general, icon=icon)
    assert workspace.error["code"] == project.error["code"] == "request.invalid"
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).json()["icon"] is None
    assert (await world.owner.client.get(f"/projects/{world.general}")).json()["icon"] is None
    assert await mcp_writes(api, world) == []


@pytest.mark.parametrize("icon", ["🚀", "👩‍💻", "🇮🇹", "👍🏽", "1️⃣", "🗂️"])
async def test_the_emoji_of_the_picker_are_accepted_for_both(
    api: Api, world: World, icon: str
) -> None:
    async with connect(await token(api, world.admin)) as client:
        workspace = await ok(client, "set_workspace_icon", workspace_id=world.acme, icon=icon)
        project = await ok(client, "set_project_icon", project_id=world.general, icon=icon)
    assert workspace.data["workspace"]["icon"] == project.data["project"]["icon"] == icon


async def test_icon_tools_need_a_read_write_token(api: Api, world: World) -> None:
    async with connect(await token(api, world.owner, read_only=True)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        workspace = await call(client, "set_workspace_icon", workspace_id=world.acme, icon="🚀")
        project = await call(client, "set_project_icon", project_id=world.general, icon="📚")
    assert not names & {"set_workspace_icon", "set_project_icon"}
    assert workspace.error["code"] == project.error["code"] == "tool.not_found"
    assert (await world.owner.client.get(f"/workspaces/{world.acme}")).json()["icon"] is None
    assert (await world.owner.client.get(f"/projects/{world.general}")).json()["icon"] is None


# --- The review inbox -------------------------------------------------------------


async def queue_project(api: Api, world: World, name: str = "Queue", **fields) -> str:
    project = await api.create_project(
        world.owner, world.acme, name, fact_review_mode="queue", **fields
    )
    return project["id"]


async def waiting_fact(
    db: AsyncSession,
    actor: Actor,
    project: str,
    text: str,
    *,
    level_rank: int | None = None,
    source_type: str = "mcp",
):
    """A fact an agent wrote in a project, resting on a note of its own: it waits for review
    in a project that queues facts."""
    source = await note(
        db, actor, project, f"Source of {text}", f"Body of {text}", level_rank=level_rank
    )
    fact = await memory.create_fact(
        db,
        actor.principal,
        body=text,
        title=text,
        evidence_ids=[source.id],
        level_rank=level_rank,
        origin=FactOrigin.AUTO,
        source_type=source_type,
    )
    await db.commit()
    return fact, source


async def stored(actor: Actor, item_id) -> dict:
    response = await actor.client.get(f"/memory/items/{item_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def found(client, query: str) -> set[str]:
    result = await ok(client, "search", query=query, limit=50)
    return {hit["title"] for hit in result.data["hits"]}


async def test_the_inbox_lists_the_facts_that_wait_with_their_sources(
    api: Api, world: World, db: AsyncSession
) -> None:
    queue = await queue_project(api, world)
    first, source = await waiting_fact(db, world.editor, queue, "Pumps need seals")
    second, _ = await waiting_fact(db, world.editor, queue, "Valves leak")
    # Saved approved in a project that does not queue facts: never waits.
    auto, _ = await waiting_fact(db, world.editor, world.general, "Gauges drift")
    async with connect(await token(api, world.editor)) as client:
        listed = await ok(client, "list_review_items")
        one_project = await ok(client, "list_review_items", project_id=queue)
        elsewhere = await ok(client, "list_review_items", project_id=world.general)
        in_workspace = await ok(client, "list_review_items", workspace_id=world.acme)
        projects = await ok(client, "list_projects", workspace_id=world.acme)
    [line] = [line for line in projects.text.splitlines() if f"id={queue}" in line]
    assert line.endswith("; new facts wait for review")
    items = listed.data["items"]
    assert [item["title"] for item in items] == ["Valves leak", "Pumps need seals"]
    assert listed.data["next_cursor"] is None
    entry = items[1]
    assert entry["id"] == str(first.id)
    assert entry["body"] == "Pumps need seals"
    assert entry["kind"] == "fact"
    assert entry["review_status"] == "pending"
    assert entry["verified"] is False
    assert entry["untrusted"] is True
    assert entry["project"] == {"id": queue, "name": "Queue"}
    assert [(s["id"], s["title"], s["changed"]) for s in entry["sources"]] == [
        (str(source.id), "Source of Pumps need seals", False)
    ]
    assert entry["sources"][0]["excerpt"] == "Body of Pumps need seals"
    assert "Pumps need seals" in listed.text
    assert f"syna://memory/{source.id}\n    Body of Pumps need seals" in listed.text
    assert one_project.data["items"] == items
    assert in_workspace.data["items"] == items
    assert elsewhere.data["items"] == []
    assert str(auto.id) not in listed.dump()
    assert second.review_status == "pending"
    assert auto.review_status == "approved"


async def test_the_inbox_is_paged(api: Api, world: World, db: AsyncSession) -> None:
    queue = await queue_project(api, world)
    for number in range(3):
        await waiting_fact(db, world.editor, queue, f"Fact number {number}")
    async with connect(await token(api, world.editor)) as client:
        page = await ok(client, "list_review_items", limit=2)
        rest = await ok(client, "list_review_items", limit=2, cursor=page.data["next_cursor"])
        bad = await call(client, "list_review_items", cursor="nonsense")
    assert [i["title"] for i in page.data["items"]] == ["Fact number 2", "Fact number 1"]
    assert page.data["next_cursor"]
    assert [i["title"] for i in rest.data["items"]] == ["Fact number 0"]
    assert rest.data["next_cursor"] is None
    assert bad.error["code"] == "request.invalid"


async def test_a_fact_is_approved_through_mcp_but_never_verified(
    api: Api, world: World, db: AsyncSession
) -> None:
    queue = await queue_project(api, world)
    fact, _ = await waiting_fact(db, world.editor, queue, "Seals last a year")
    async with connect(await token(api, world.owner)) as client:
        assert "Seals last a year" not in await found(client, "seals")
        done = await ok(
            client, "approve_fact", id=str(fact.id), review_revision=fact.review_revision
        )
        visible = await found(client, "seals")
        listed = await ok(client, "list_review_items")
        feed = await ok(
            client,
            "recent_changes",
            project_id=queue,
            kinds=["fact"],
            since=fact.created_at.isoformat(),
        )
    [change] = feed.data["changes"]
    assert change["by"]["name"] == "Olivia Owner"
    assert change["by"]["agent"] is True
    assert change["by"]["client"].startswith("mcp")
    assert done.data["item"]["review_status"] == "approved"
    assert done.data["item"]["verified"] is False
    assert "not verified" in done.text
    assert "Seals last a year" in visible
    assert listed.data["items"] == []
    item = await stored(world.editor, fact.id)
    assert (item["review_status"], item["verified"]) == ("approved", False)
    assert await mcp_writes(api, world) == [("approve_fact", str(fact.id))]
    [event] = await api.audit(world.owner, world.acme, action="mcp.write")
    assert event["metadata"]["decision"] == "approve"
    assert event["metadata"]["token_id"]
    assert event["metadata"]["client_name"]
    assert await api.audit(world.owner, world.acme, action="memory_item.approve")


async def test_a_fact_is_rejected_through_mcp(api: Api, world: World, db: AsyncSession) -> None:
    queue = await queue_project(api, world)
    fact, _ = await waiting_fact(db, world.editor, queue, "Seals last a decade")
    async with connect(await token(api, world.editor)) as client:
        done = await ok(client, "reject_fact", id=str(fact.id))
        visible = await found(client, "seals")
        listed = await ok(client, "list_review_items")
    assert done.data["item"]["review_status"] == "rejected"
    assert done.data["item"]["verified"] is False
    assert "Seals last a decade" not in visible
    assert listed.data["items"] == []
    assert (await stored(world.editor, fact.id))["review_status"] == "rejected"
    assert await mcp_writes(api, world) == [("reject_fact", str(fact.id))]
    [event] = await api.audit(world.owner, world.acme, action="mcp.write")
    assert event["metadata"]["decision"] == "reject"


async def test_mcp_approval_requires_the_revision_read_in_the_inbox(
    api: Api, world: World, db: AsyncSession
) -> None:
    queue = await queue_project(api, world)
    fact, _ = await waiting_fact(db, world.editor, queue, "Original text")
    fact_id = str(fact.id)
    editor, _ = await api.token(world.editor)

    async with connect(await token(api, world.owner)) as client:
        [entry] = (await ok(client, "list_review_items", project_id=queue)).data["items"]
        missing = await call(client, "approve_fact", id=fact_id)
        assert missing.error["code"] == "request.invalid"

        edited = await editor.patch(f"/memory/items/{fact_id}", json={"body": "Replacement"})
        assert edited.status_code == 200, edited.text
        stale = await call(
            client, "approve_fact", id=fact_id, review_revision=entry["review_revision"]
        )
        assert stale.error["code"] == "fact.revision_conflict"
        assert (await stored(world.editor, fact_id))["review_status"] == "pending"
        assert await mcp_writes(api, world) == []

        [current] = (await ok(client, "list_review_items", project_id=queue)).data["items"]
        assert current["body"] == "Replacement"
        assert current["review_revision"] != entry["review_revision"]
        approved = await ok(
            client, "approve_fact", id=fact_id, review_revision=current["review_revision"]
        )
    assert approved.data["item"]["review_status"] == "approved"


async def test_a_fact_an_agent_writes_waits_in_a_queue_project_and_is_saved_in_an_auto_one(
    api: Api, world: World
) -> None:
    queue = await queue_project(api, world)
    async with connect(await token(api, world.editor)) as client:
        waiting = await ok(client, "add_fact", project_id=queue, text="Queued fact")
        saved = await ok(client, "add_fact", project_id=world.general, text="Saved fact")
        listed = await ok(client, "list_review_items")
        # Nothing waits in a project that approves what is written: nothing to decide.
        approve = await call(
            client, "approve_fact", id=saved.data["item"]["id"], review_revision=""
        )
        reject = await call(client, "reject_fact", id=saved.data["item"]["id"])
        fact_id = waiting.data["item"]["id"]
        revision = listed.data["items"][0]["review_revision"]
        own = await call(client, "approve_fact", id=fact_id, review_revision=revision)
        text = await ok(client, "create_note", project_id=world.general, text="A note")
        not_a_fact = await call(
            client, "approve_fact", id=text.data["item"]["id"], review_revision=""
        )
    async with connect(await token(api, world.editor)) as client:
        same_person = await call(client, "approve_fact", id=fact_id, review_revision=revision)
    assert own.error["code"] == same_person.error["code"] == "fact.self_review"
    assert (await stored(world.editor, fact_id))["review_status"] == "pending"
    assert await api.audit(world.owner, world.acme, action="memory_item.approve") == []
    assert ("approve_fact", fact_id) not in await mcp_writes(api, world)
    async with connect(await token(api, world.owner)) as client:
        approved = await ok(client, "approve_fact", id=fact_id, review_revision=revision)
        again = await call(client, "approve_fact", id=fact_id, review_revision=revision)
        reverse = await call(client, "reject_fact", id=fact_id)
    assert waiting.data["item"]["review_status"] == "pending"
    assert saved.data["item"]["review_status"] == "approved"
    assert [i["id"] for i in listed.data["items"]] == [fact_id]
    for refused in (approve, reject, again, reverse):
        assert refused.error["code"] == "fact.not_pending"
    assert approved.data["item"]["verified"] is False
    assert (await stored(world.editor, fact_id))["review_status"] == "approved"
    # An item that is not a fact cannot be reviewed.
    assert not_a_fact.error["code"] == "request.invalid"


async def test_the_author_can_approve_an_assistant_fact_in_a_browser(
    api: Api, world: World, db: AsyncSession
) -> None:
    queue = await queue_project(api, world)
    fact, _ = await waiting_fact(db, world.editor, queue, "Queued fact", source_type="assistant")
    http, credential = await api.token(world.editor)
    async with connect(credential["token"]) as client:
        refused = await call(
            client, "approve_fact", id=str(fact.id), review_revision=fact.review_revision
        )
    assert refused.error["code"] == "fact.self_review"

    url = f"/memory/items/{fact.id}/review"
    decision = {"decision": "approve", "review_revision": fact.review_revision}
    by_token = await http.post(url, json=decision)
    assert by_token.status_code == 403
    assert by_token.json()["code"] == "fact.self_review"
    batch = await http.post(
        "/memory/review/decisions",
        json={"decisions": [{"item_id": str(fact.id), **decision}]},
    )
    assert batch.status_code == 200, batch.text
    assert batch.json()["results"][0]["ok"] is False
    assert (await stored(world.editor, fact.id))["review_status"] == "pending"

    by_browser = await world.editor.client.post(url, json=decision)
    assert by_browser.status_code == 200, by_browser.text
    assert by_browser.json()["review_status"] == "approved"


async def test_a_fact_decided_by_a_person_is_not_overturned_through_mcp(
    api: Api, world: World, db: AsyncSession
) -> None:
    queue = await queue_project(api, world)
    fact, _ = await waiting_fact(db, world.editor, queue, "Decided by a person")
    response = await world.owner.client.post(
        f"/memory/items/{fact.id}/review", json={"decision": "reject"}
    )
    assert response.status_code == 200, response.text
    async with connect(await token(api, world.editor)) as client:
        refused = await call(
            client, "approve_fact", id=str(fact.id), review_revision=fact.review_revision
        )
    assert refused.error["code"] == "fact.not_pending"
    assert (await stored(world.owner, fact.id))["review_status"] == "rejected"
    assert await mcp_writes(api, world) == []


async def test_the_review_tools_need_the_editor_role(
    api: Api, world: World, db: AsyncSession
) -> None:
    queue = await queue_project(api, world)
    fact, _ = await waiting_fact(db, world.editor, queue, "Only editors decide")
    async with connect(await token(api, world.viewer)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        listed = await ok(client, "list_review_items")
        project = await ok(client, "list_review_items", project_id=queue)
        approve = await call(
            client, "approve_fact", id=str(fact.id), review_revision=fact.review_revision
        )
        missing = await call(client, "approve_fact", id=str(uuid.uuid4()), review_revision="")
    assert {"list_review_items", "approve_fact", "reject_fact"} <= names
    # The inbox of someone who cannot edit is empty, and a fact that waits does not exist for them.
    assert listed.data["items"] == []
    assert project.data["items"] == []
    assert "Only editors decide" not in listed.dump() + approve.dump()
    _same_refusal(approve, missing)
    assert approve.error["code"] == "memory_item.not_found"
    assert (await stored(world.owner, fact.id))["review_status"] == "pending"
    # A fact in a private project the editor does not belong to does not exist for them either.
    private = await queue_project(api, world, "Reviewed by few", visibility="private")
    hidden_fact, _ = await waiting_fact(db, world.owner, private, "Private queue")
    async with connect(await token(api, world.editor)) as client:
        hidden = await call(client, "approve_fact", id=str(hidden_fact.id), review_revision="")
    _same_refusal(hidden, missing)
    assert await mcp_writes(api, world) == []


async def test_a_read_only_token_reads_an_empty_inbox_and_decides_nothing(
    api: Api, world: World, db: AsyncSession
) -> None:
    queue = await queue_project(api, world)
    fact, _ = await waiting_fact(db, world.editor, queue, "Read only")
    async with connect(await token(api, world.owner, read_only=True)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        listed = await ok(client, "list_review_items")
        approve = await call(
            client, "approve_fact", id=str(fact.id), review_revision=fact.review_revision
        )
        reject = await call(client, "reject_fact", id=str(fact.id))
    assert "list_review_items" in names
    assert not names & {"approve_fact", "reject_fact"}
    assert listed.data["items"] == []
    assert approve.error["code"] == reject.error["code"] == "tool.not_found"
    assert (await stored(world.owner, fact.id))["review_status"] == "pending"


async def test_the_review_tools_stay_within_the_limits_of_the_token(
    api: Api, world: World, db: AsyncSession
) -> None:
    queue = await queue_project(api, world)
    internal, _ = await waiting_fact(db, world.editor, queue, "Internal fact")
    open_fact, _ = await waiting_fact(db, world.editor, queue, "Open fact", level_rank=0)
    async with connect(await token(api, world.owner, project_ids=[world.general])) as client:
        listed = await ok(client, "list_review_items")
        outside = await call(client, "list_review_items", project_id=queue)
        missing = await call(client, "list_review_items", project_id=str(uuid.uuid4()))
        approve = await call(client, "approve_fact", id=str(internal.id), review_revision="")
        nothing = await call(client, "approve_fact", id=str(uuid.uuid4()), review_revision="")
    assert listed.data["items"] == []
    _same_refusal(outside, missing)
    _same_refusal(approve, nothing)
    async with connect(await token(api, world.owner, workspace_id=world.other)) as client:
        elsewhere = await call(client, "list_review_items", workspace_id=world.acme)
        hidden = await call(client, "approve_fact", id=str(internal.id), review_revision="")
    assert elsewhere.error["code"] == "workspace.not_found"
    _same_refusal(hidden, nothing)
    # A token capped at level 0 reads and decides on what is at level 0 only.
    async with connect(await token(api, world.owner, max_level_rank=0)) as client:
        capped = await ok(client, "list_review_items")
        too_high = await call(client, "approve_fact", id=str(internal.id), review_revision="")
        low = await ok(
            client, "approve_fact", id=str(open_fact.id), review_revision=open_fact.review_revision
        )
    assert [i["title"] for i in capped.data["items"]] == ["Open fact"]
    _same_refusal(too_high, nothing)
    assert low.data["item"]["review_status"] == "approved"
    assert (await stored(world.owner, internal.id))["review_status"] == "pending"
    assert await mcp_writes(api, world) == [("approve_fact", str(open_fact.id))]


# --- Sources ----------------------------------------------------------------------


@pytest.fixture
def scenario(monkeypatch) -> Scenario:
    return install(monkeypatch, Scenario(pages=[[item(1)]]))


@dataclass
class Sources:
    tracker: dict
    broken: dict
    draft: dict
    hidden: dict
    mine: dict
    admins: dict


@pytest.fixture
async def sources(api: Api, world: World, db: AsyncSession, scenario: Scenario) -> Sources:
    """Shared sources of General (one working, one stopped, one being set up), a shared one in
    the private project at a higher level, and a personal one of the editor and of the admin."""
    tracker = await activate(world.admin, await create(world.admin, world.acme, name="Tracker"))
    broken = await activate(world.admin, await create(world.admin, world.acme, name="Broken"))
    draft = await create(world.admin, world.acme, name="Draft")
    hidden = await create(
        world.admin, world.acme, name="Hidden", project_id=world.secret, level_rank=20
    )
    mine = await create(world.editor, world.acme, scope="personal", name="Mine")
    admins = await create(world.admin, world.acme, scope="personal", name="Admins own")
    await db.execute(
        update(Connection)
        .where(Connection.id == uuid.UUID(tracker["id"]))
        .values(
            last_success_at=datetime(2030, 1, 2, 3, 4, tzinfo=UTC),
            config={"collections": ["alpha"], "token": "leaked-in-config"},
        )
    )
    await db.execute(
        update(Connection)
        .where(Connection.id == uuid.UUID(broken["id"]))
        .values(
            state=ConnectionState.ERROR,
            next_sync_at=None,
            consecutive_failures=3,
            error_code="authentication_failed",
            error_message="The token was refused.",
            error_fix="Paste a new token in the source settings.",
        )
    )
    await db.commit()
    return Sources(tracker, broken, draft, hidden, mine, admins)


def named(result) -> dict[str, dict]:
    return {source["name"]: source for source in result.data["sources"]}


async def test_the_sources_of_a_project_are_listed_as_the_tab_shows_them(
    api: Api, world: World, sources: Sources
) -> None:
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        listed = await ok(client, "list_sources")
        in_project = await ok(client, "list_sources", project_id=world.general)
        in_workspace = await ok(client, "list_sources", workspace_id=world.acme)
        private = await call(client, "list_sources", project_id=world.secret)
    found = named(listed)
    # Shared sources of the projects the person edits, and their own personal ones.
    assert set(found) == {"Tracker", "Broken", "Draft", "Mine"}
    assert named(in_project) == named(in_workspace) == found
    assert private.error["code"] == "project.not_found"
    api_list = (await world.editor.client.get(f"/workspaces/{world.acme}/connections")).json()
    assert {s["id"] for s in found.values()} == {c["id"] for c in api_list}

    tracker = found["Tracker"]
    assert tracker["state"] == "active"
    assert tracker["connector"] == "fake"
    assert tracker["scope"] == "shared"
    assert tracker["status"] == "Up to date."
    assert tracker["last_success_at"].startswith("2030-01-02T03:04")
    assert tracker["next_run_at"] is not None
    assert tracker["last_error"] is None
    assert tracker["project"] == {"id": world.general, "name": "General"}
    assert tracker["level"] == {"rank": 10, "name": "Internal"}
    assert tracker["untrusted"] is True

    broken = found["Broken"]
    assert broken["state"] == "error"
    assert broken["status"].startswith("Stopped: The token was refused.")
    assert broken["next_run_at"] is None
    assert broken["consecutive_failures"] == 3
    assert broken["last_error"] == {
        "code": "authentication_failed",
        "message": "The token was refused.",
        "fix": "Paste a new token in the source settings.",
    }
    assert "last error: The token was refused. Paste a new token" in listed.text

    draft = found["Draft"]
    assert draft["state"] == "draft"
    assert draft["status"].startswith("Setup is not finished")
    assert (draft["last_success_at"], draft["next_run_at"], draft["last_error"]) == (None,) * 3
    assert found["Mine"]["scope"] == "personal"
    assert await mcp_writes(api, world) == []


async def test_a_source_is_read_with_its_settings(api: Api, world: World, sources: Sources) -> None:
    async with connect(await token(api, world.editor)) as client:
        read = await ok(client, "get_source", id=sources.broken["id"])
        tracker = await ok(client, "get_source", id=sources.tracker["id"])
    source = read.data["source"]
    assert source["id"] == sources.broken["id"]
    assert source["name"] == "Broken"
    assert source["state"] == "error"
    assert source["last_error"]["fix"] == "Paste a new token in the source settings."
    assert source["settings"] == {"collections": []}
    assert tracker.data["source"]["settings"] == {"collections": ["alpha"]}
    assert tracker.data["source"]["sync_interval_minutes"] == 60
    assert "Broken" in read.text
    # A client gets the settings and the count on the wire, as text.
    async with connect(await token(api, world.editor), structured=False) as client:
        text = (await ok(client, "get_source", id=sources.tracker["id"])).text
    assert 'Settings: {"collections":["alpha"]}' in text
    assert "Items you can read: 0; runs every 60 minutes" in text


async def test_no_secret_comes_with_a_source(
    api: Api, world: World, db: AsyncSession, sources: Sources
) -> None:
    hook_id = await db.scalar(
        select(Connection.hook_id).where(Connection.id == uuid.UUID(sources.tracker["id"]))
    )
    assert hook_id
    async with connect(await token(api, world.admin, include_conversations=True)) as client:
        everything = [
            await ok(client, "list_sources"),
            *[
                await ok(client, "get_source", id=source["id"])
                for source in (sources.tracker, sources.broken, sources.draft, sources.admins)
            ],
        ]
    for result in everything:
        dumped = result.dump()
        for secret in (TOKEN, WEBHOOK_SECRET, hook_id, "leaked-in-config", "webhook"):
            assert secret not in dumped, (secret, dumped)
    # Neither the settings that name a secret nor the webhook address are fields of a source.
    for source in everything[0].data["sources"]:
        assert not {"config", "secrets", "webhook_url", "settings", "hook_id"} & set(source)


async def test_viewers_and_other_people_see_no_source_of_a_project_they_do_not_edit(
    api: Api, world: World, sources: Sources
) -> None:
    async with connect(await token(api, world.viewer)) as client:
        listed = await ok(client, "list_sources")
        read = await call(client, "get_source", id=sources.tracker["id"])
        missing = await call(client, "get_source", id=str(uuid.uuid4()))
    assert listed.data["sources"] == []
    _same_refusal(read, missing)
    assert missing.error["code"] == "source.not_found"
    # A personal source belongs to its owner alone: not even the owner of the workspace sees it.
    async with connect(await token(api, world.owner, include_conversations=True)) as client:
        owner_list = await ok(client, "list_sources", project_id=world.general)
        personal = await call(client, "get_source", id=sources.mine["id"])
    assert "Mine" not in named(owner_list)
    assert "Admins own" not in named(owner_list)
    assert personal.error == missing.error
    # The admin reads the shared source above the editor's clearance too: clearance 20 reaches it.
    async with connect(await token(api, world.admin, include_conversations=True)) as client:
        admin_list = await ok(client, "list_sources")
        hidden = await ok(client, "get_source", id=sources.hidden["id"])
    assert set(named(admin_list)) == {"Tracker", "Broken", "Draft", "Hidden", "Admins own"}
    assert hidden.data["source"]["level"] == {"rank": 20, "name": "Restricted"}
    async with connect(await token(api, world.editor)) as client:
        above = await call(client, "get_source", id=sources.hidden["id"])
    _same_refusal(above, missing)


async def test_a_personal_source_needs_a_token_that_reaches_private_audiences(
    api: Api, world: World, sources: Sources
) -> None:
    async with connect(await token(api, world.editor)) as client:
        without = await ok(client, "list_sources")
        refused = await call(client, "get_source", id=sources.mine["id"])
    async with connect(await token(api, world.editor, include_conversations=True)) as client:
        with_option = await ok(client, "list_sources")
        read = await ok(client, "get_source", id=sources.mine["id"])
    assert set(named(without)) == {"Tracker", "Broken", "Draft"}
    assert refused.error["code"] == "source.not_found"
    assert "Mine" in named(with_option)
    assert read.data["source"]["scope"] == "personal"


async def test_sources_stay_within_the_projects_and_the_level_of_the_token(
    api: Api, world: World, sources: Sources
) -> None:
    async with connect(await token(api, world.admin, project_ids=[world.general])) as client:
        limited = await ok(client, "list_sources")
        outside = await call(client, "list_sources", project_id=world.secret)
        missing = await call(client, "list_sources", project_id=str(uuid.uuid4()))
        read = await call(client, "get_source", id=sources.hidden["id"])
        nothing = await call(client, "get_source", id=str(uuid.uuid4()))
        inside = await ok(client, "get_source", id=sources.tracker["id"])
    # A token limited to projects reads the sources of those projects, never another's.
    assert set(named(limited)) == {"Tracker", "Broken", "Draft"}
    assert inside.data["source"]["name"] == "Tracker"
    _same_refusal(outside, missing)
    assert missing.error["code"] == "project.not_found"
    _same_refusal(read, nothing)
    async with connect(await token(api, world.owner, workspace_id=world.other)) as client:
        elsewhere = await call(client, "list_sources", workspace_id=world.acme)
        foreign = await call(client, "get_source", id=sources.tracker["id"])
    assert elsewhere.error["code"] == "workspace.not_found"
    _same_refusal(foreign, nothing)
    # A source at level 10 is out of reach of a token capped at level 0.
    async with connect(await token(api, world.admin, max_level_rank=0)) as client:
        capped = await ok(client, "list_sources")
        capped_read = await call(client, "get_source", id=sources.tracker["id"])
    assert capped.data["sources"] == []
    _same_refusal(capped_read, nothing)
    async with connect(await token(api, world.admin, max_level_rank=10)) as client:
        partly = await ok(client, "list_sources")
    assert "Hidden" not in named(partly)
    assert {"Tracker", "Broken", "Draft"} <= set(named(partly))


async def test_read_only_tokens_read_sources_like_the_api_shows_them_and_nothing_changes_one(
    api: Api, world: World, sources: Sources
) -> None:
    # A read-only token is a viewer wherever it goes: the API shows it no shared source, only
    # the person's own, and so do the tools.
    async with connect(
        await token(api, world.editor, read_only=True, include_conversations=True)
    ) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        listed = await ok(client, "list_sources")
        read = await ok(client, "get_source", id=sources.mine["id"])
        shared = await call(client, "get_source", id=sources.tracker["id"])
    assert {"list_sources", "get_source"} <= names
    assert set(named(listed)) == {"Mine"}
    assert read.data["source"]["name"] == "Mine"
    assert shared.error["code"] == "source.not_found"
    # Nothing sets up, runs, pauses or changes a source, with any token.
    others = {name for name in names if "source" in name or "connection" in name}
    assert others == {"list_sources", "get_source"}
    async with connect(await token(api, world.admin)) as client:
        everything = {tool.name for tool in (await client.list_tools()).tools}
        refused = [
            await call(client, name, id=sources.tracker["id"])
            for name in ("pause_source", "sync_source", "update_source", "delete_source")
        ]
    assert {name for name in everything if "source" in name or "connection" in name} == others
    assert [r.error["code"] for r in refused] == ["tool.not_found"] * 4
    stored = (await world.admin.client.get(f"/connections/{sources.tracker['id']}")).json()
    assert stored["state"] == "active"
    assert await mcp_writes(api, world) == []


# --- Creating and renaming projects ---------------------------------------------


async def projects_of(actor: Actor, workspace_id: str) -> dict[str, dict]:
    response = await actor.client.get(f"/workspaces/{workspace_id}/projects")
    assert response.status_code == 200, response.text
    return {project["name"]: project for project in response.json()}


async def test_a_project_is_created_with_the_defaults_of_the_workspace(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.admin)) as client:
        created = await ok(
            client, "create_project", workspace_id=world.acme, name="  Apollo  ", icon="🚀"
        )
        listed = await ok(client, "list_projects", workspace_id=world.acme)
    project = created.data["project"]
    assert project["name"] == "Apollo"
    assert project["icon"] == "🚀"
    assert project["workspace"] == {"id": world.acme, "name": "Acme"}
    assert project["role"] == "admin"
    assert project["is_default"] is False
    # The API's default visibility, the level of the General project and no fact review.
    assert project["visibility"] == "workspace"
    assert project["default_level"] == {"rank": 10, "name": "Internal"}
    assert project["fact_review_mode"] == "auto"
    stored = (await world.owner.client.get(f"/projects/{project['id']}")).json()
    assert (stored["name"], stored["slug"], stored["icon"]) == ("Apollo", "apollo", "🚀")
    assert (stored["visibility"], stored["default_level_rank"]) == ("workspace", 10)
    assert stored["fact_review_mode"] == "auto"
    assert project["id"] in {p["id"] for p in listed.data["projects"]}
    # Everyone of the workspace reaches it, like any project created without choosing.
    assert "Apollo" in await projects_of(world.viewer, world.acme)
    assert await mcp_writes(api, world) == [("create_project", project["id"])]
    event = (await api.audit(world.owner, world.acme, action="project.create"))[0]
    assert event["target_id"] == project["id"]
    assert event["metadata"]["visibility"] == "workspace"


async def test_a_project_without_icon_and_one_named_like_another(api: Api, world: World) -> None:
    async with connect(await token(api, world.owner)) as client:
        first = await ok(client, "create_project", workspace_id=world.acme, name="Apollo")
        second = await ok(client, "create_project", workspace_id=world.acme, name="Apollo")
    assert first.data["project"]["icon"] is None
    assert first.data["project"]["role"] == "owner"
    assert first.data["project"]["id"] != second.data["project"]["id"]
    response = await world.owner.client.get(f"/workspaces/{world.acme}/projects")
    slugs = [p["slug"] for p in response.json() if p["name"] == "Apollo"]
    assert len(slugs) == 2
    assert len(set(slugs)) == 2
    assert "apollo" in slugs


async def test_a_new_project_takes_the_default_level_of_the_workspace(
    api: Api, world: World
) -> None:
    response = await world.owner.client.patch(
        f"/projects/{world.general}", json={"default_level_rank": 20}
    )
    assert response.status_code == 200, response.text
    async with connect(await token(api, world.admin)) as client:
        created = await ok(client, "create_project", workspace_id=world.acme, name="Apollo")
    assert created.data["project"]["default_level"] == {"rank": 20, "name": "Restricted"}


@pytest.mark.parametrize(
    "extra",
    [
        {"visibility": "workspace"},
        {"visibility": "private"},
        {"default_level_rank": 0},
        {"fact_review_mode": "queue"},
        {"slug": "apollo"},
        {"description": "The moon"},
    ],
)
async def test_visibility_and_level_cannot_be_chosen_through_mcp(
    api: Api, world: World, extra: dict
) -> None:
    async with connect(await token(api, world.owner)) as client:
        schema = next(t for t in (await client.list_tools()).tools if t.name == "create_project")
        refused = await call(
            client, "create_project", workspace_id=world.acme, name="Apollo", **extra
        )
    assert set(schema.input_schema["properties"]) == {
        "workspace_id",
        "name",
        "icon",
        "template",
        "language",
        "skip_automations",
        "idempotency_key",
    }
    assert refused.error["code"] == "request.invalid"
    assert "Apollo" not in await projects_of(world.owner, world.acme)
    assert await mcp_writes(api, world) == []


async def test_only_an_admin_of_the_workspace_creates_a_project(api: Api, world: World) -> None:
    # Where the settings do not say otherwise: see ``test_switches``.
    for actor, code in (
        (world.editor, "permission.not_allowed_here"),
        (world.viewer, "permission.role_required"),
    ):
        async with connect(await token(api, actor)) as client:
            refused = await call(client, "create_project", workspace_id=world.acme, name="Apollo")
        assert refused.error["code"] == code
    async with connect(await token(api, world.admin)) as client:
        missing = await call(client, "create_project", workspace_id=str(uuid.uuid4()), name="A")
        other = await call(client, "create_project", workspace_id=world.other, name="Apollo")
    _same_refusal(other, missing)
    assert missing.error["code"] == "workspace.not_found"
    assert "Apollo" not in await projects_of(world.owner, world.acme)
    assert "Apollo" not in await projects_of(world.outsider, world.other)
    assert await mcp_writes(api, world) == []


async def test_creating_a_project_stays_within_the_limits_of_the_token(
    api: Api, world: World
) -> None:
    async with connect(await token(api, world.admin, project_ids=[world.general])) as client:
        limited = await call(client, "create_project", workspace_id=world.acme, name="Apollo")
    assert limited.error["code"] == "permission.role_required"
    async with connect(await token(api, world.owner, workspace_id=world.other)) as client:
        elsewhere = await call(client, "create_project", workspace_id=world.acme, name="Apollo")
    assert elsewhere.error["code"] == "workspace.not_found"
    # The default level is Internal: a token capped below it cannot give it to a project.
    async with connect(await token(api, world.owner, max_level_rank=0)) as client:
        capped = await call(client, "create_project", workspace_id=world.acme, name="Apollo")
    assert capped.error["code"] == "permission.level_above_clearance"
    async with connect(await token(api, world.owner, max_level_rank=10)) as client:
        allowed = await ok(client, "create_project", workspace_id=world.acme, name="Apollo")
    assert allowed.data["project"]["default_level"]["rank"] == 10
    assert list(await projects_of(world.owner, world.acme)).count("Apollo") == 1
    assert [tool for tool, _ in await mcp_writes(api, world)] == ["create_project"]


@pytest.mark.parametrize("name", ["", "   ", "x" * 121])
async def test_a_project_needs_a_name_of_a_sensible_size(api: Api, world: World, name: str) -> None:
    async with connect(await token(api, world.owner)) as client:
        created = await call(client, "create_project", workspace_id=world.acme, name=name)
        renamed = await call(client, "rename_project", project_id=world.general, name=name)
        bad_icon = await call(
            client, "create_project", workspace_id=world.acme, name="Apollo", icon="star"
        )
    assert created.error["code"] == renamed.error["code"] == bad_icon.error["code"]
    assert created.error["code"] == "request.invalid"
    assert set(await projects_of(world.owner, world.acme)) == {"General", "Secret"}
    assert await mcp_writes(api, world) == []


async def test_a_project_is_renamed_by_who_administers_it(api: Api, world: World) -> None:
    await make_project_admin(world, world.editor, world.general)
    async with connect(await token(api, world.editor)) as client:
        done = await ok(client, "rename_project", project_id=world.general, name="Main")
        listed = await ok(client, "list_projects", workspace_id=world.acme)
    assert done.data["project"]["name"] == "Main"
    assert done.data["project"]["role"] == "admin"
    assert "Main" in done.text
    stored = (await world.owner.client.get(f"/projects/{world.general}")).json()
    # Only the name changes: the address, the level and the visibility stay.
    assert (stored["name"], stored["slug"], stored["is_default"]) == ("Main", "general", True)
    assert (stored["visibility"], stored["default_level_rank"]) == ("workspace", 10)
    assert "Main" in {p["name"] for p in listed.data["projects"]}
    assert await mcp_writes(api, world) == [("rename_project", world.general)]
    [event] = await api.audit(world.owner, world.acme, action="project.rename")
    assert (event["metadata"]["from"], event["metadata"]["to"]) == ("General", "Main")


async def test_only_an_admin_of_the_project_renames_it(api: Api, world: World) -> None:
    for actor in (world.editor, world.viewer):
        async with connect(await token(api, actor)) as client:
            refused = await call(client, "rename_project", project_id=world.general, name="Main")
        assert refused.error["code"] == "permission.role_required"
    async with connect(await token(api, world.admin)) as client:
        await ok(client, "rename_project", project_id=world.general, name="Main")
    async with connect(await token(api, world.editor)) as client:
        hidden = await call(client, "rename_project", project_id=world.secret, name="Main")
        missing = await call(client, "rename_project", project_id=str(uuid.uuid4()), name="Main")
    _same_refusal(hidden, missing)
    assert missing.error["code"] == "project.not_found"
    assert (await world.owner.client.get(f"/projects/{world.secret}")).json()["name"] == "Secret"
    assert [tool for tool, _ in await mcp_writes(api, world)] == ["rename_project"]


async def test_renaming_stays_within_the_limits_of_the_token(api: Api, world: World) -> None:
    async with connect(await token(api, world.admin, project_ids=[world.general])) as client:
        ours = await ok(client, "rename_project", project_id=world.general, name="Main")
        outside = await call(client, "rename_project", project_id=world.secret, name="Hidden")
        missing = await call(client, "rename_project", project_id=str(uuid.uuid4()), name="Hidden")
    assert ours.data["project"]["name"] == "Main"
    _same_refusal(outside, missing)
    async with connect(await token(api, world.owner, workspace_id=world.other)) as client:
        elsewhere = await call(client, "rename_project", project_id=world.general, name="Hidden")
    assert elsewhere.error["code"] == "project.not_found"
    # Levels play no part in a name.
    async with connect(await token(api, world.admin, max_level_rank=0)) as client:
        capped = await ok(client, "rename_project", project_id=world.general, name="Main again")
    assert capped.data["project"]["name"] == "Main again"
    assert (await world.owner.client.get(f"/projects/{world.secret}")).json()["name"] == "Secret"


async def test_project_tools_need_a_read_write_token(api: Api, world: World) -> None:
    async with connect(await token(api, world.owner, read_only=True)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        created = await call(client, "create_project", workspace_id=world.acme, name="Apollo")
        renamed = await call(client, "rename_project", project_id=world.general, name="Main")
    assert not names & {"create_project", "rename_project"}
    assert created.error["code"] == renamed.error["code"] == "tool.not_found"
    assert set(await projects_of(world.owner, world.acme)) == {"General", "Secret"}
    assert await mcp_writes(api, world) == []
