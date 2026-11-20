"""Workspaces, projects, the review inbox and sources through the MCP server, exactly as far as
the API lets the same token go: icons, creating and renaming projects, deciding on facts that
wait for review, and reading the sources of a project.

Nothing here changes who can read anything.
"""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from syna.memory import service as memory
from syna.memory.models import FactOrigin

from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok
from .search_support import note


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
    db: AsyncSession, actor: Actor, project: str, text: str, *, level_rank: int | None = None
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
        source_type="mcp",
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
    async with connect(await token(api, world.editor)) as client:
        assert "Seals last a year" not in await found(client, "seals")
        done = await ok(client, "approve_fact", id=str(fact.id))
        visible = await found(client, "seals")
        listed = await ok(client, "list_review_items")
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


async def test_a_fact_an_agent_writes_waits_in_a_queue_project_and_is_saved_in_an_auto_one(
    api: Api, world: World
) -> None:
    queue = await queue_project(api, world)
    async with connect(await token(api, world.editor)) as client:
        waiting = await ok(client, "add_fact", project_id=queue, text="Queued fact")
        saved = await ok(client, "add_fact", project_id=world.general, text="Saved fact")
        listed = await ok(client, "list_review_items")
        # Nothing waits in a project that approves what is written: nothing to decide.
        approve = await call(client, "approve_fact", id=saved.data["item"]["id"])
        reject = await call(client, "reject_fact", id=saved.data["item"]["id"])
        approved = await ok(client, "approve_fact", id=waiting.data["item"]["id"])
        again = await call(client, "approve_fact", id=waiting.data["item"]["id"])
        reverse = await call(client, "reject_fact", id=waiting.data["item"]["id"])
        text = await ok(client, "create_note", project_id=world.general, text="A note")
        not_a_fact = await call(client, "approve_fact", id=text.data["item"]["id"])
    assert waiting.data["item"]["review_status"] == "pending"
    assert saved.data["item"]["review_status"] == "approved"
    assert [i["id"] for i in listed.data["items"]] == [waiting.data["item"]["id"]]
    for refused in (approve, reject, again, reverse):
        assert refused.error["code"] == "fact.not_pending"
    assert approved.data["item"]["verified"] is False
    assert (await stored(world.editor, waiting.data["item"]["id"]))["review_status"] == "approved"
    # An item that is not a fact cannot be reviewed.
    assert not_a_fact.error["code"] == "request.invalid"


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
        refused = await call(client, "approve_fact", id=str(fact.id))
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
        approve = await call(client, "approve_fact", id=str(fact.id))
        missing = await call(client, "approve_fact", id=str(uuid.uuid4()))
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
        hidden = await call(client, "approve_fact", id=str(hidden_fact.id))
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
        approve = await call(client, "approve_fact", id=str(fact.id))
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
    open_fact, _ = await waiting_fact(db, world.owner, queue, "Open fact", level_rank=0)
    async with connect(await token(api, world.owner, project_ids=[world.general])) as client:
        listed = await ok(client, "list_review_items")
        outside = await call(client, "list_review_items", project_id=queue)
        missing = await call(client, "list_review_items", project_id=str(uuid.uuid4()))
        approve = await call(client, "approve_fact", id=str(internal.id))
        nothing = await call(client, "approve_fact", id=str(uuid.uuid4()))
    assert listed.data["items"] == []
    _same_refusal(outside, missing)
    _same_refusal(approve, nothing)
    async with connect(await token(api, world.owner, workspace_id=world.other)) as client:
        elsewhere = await call(client, "list_review_items", workspace_id=world.acme)
        hidden = await call(client, "approve_fact", id=str(internal.id))
    assert elsewhere.error["code"] == "workspace.not_found"
    _same_refusal(hidden, nothing)
    # A token capped at level 0 reads and decides on what is at level 0 only.
    async with connect(await token(api, world.owner, max_level_rank=0)) as client:
        capped = await ok(client, "list_review_items")
        too_high = await call(client, "approve_fact", id=str(internal.id))
        low = await ok(client, "approve_fact", id=str(open_fact.id))
    assert [i["title"] for i in capped.data["items"]] == ["Open fact"]
    _same_refusal(too_high, nothing)
    assert low.data["item"]["review_status"] == "approved"
    assert (await stored(world.owner, internal.id))["review_status"] == "pending"
    assert await mcp_writes(api, world) == [("approve_fact", str(open_fact.id))]
