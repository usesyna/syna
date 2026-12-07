"""The memory over REST: what each caller sees and may do, and the trust rules.

Acme's General project has the default level 10. Its members read up to their
clearance: owner (everything), admin (20), editor (10), viewer (0). At level 30
the audience of an item is 1 person, at 20 it is 2, at 10 it is 3 and at 0 it
is 4.
"""

import asyncio
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.extensions import registry
from syna.memory import service
from syna.memory.content import SourceItem
from syna.memory.models import FactOrigin, MemoryItem
from syna.pages import tasks as page_tasks
from syna.whiteboards import tasks as whiteboard_tasks

from .conftest import Actor, Api, World, wait_until_blocked
from .test_page_memory import create as create_page
from .test_page_memory import store as save_page
from .test_whiteboards import create as create_whiteboard
from .test_whiteboards import label, put_scene

READ_ONLY = "This access token is read-only"


async def note(
    actor: Actor | AsyncClient,
    project_id: str,
    title: str,
    *,
    level_rank: int | None = None,
    **fields,
) -> dict:
    client = actor.client if isinstance(actor, Actor) else actor
    response = await client.post(
        "/memory/items",
        json={"project_id": project_id, "title": title, "body": f"Body of {title}", **fields}
        | ({"level_rank": level_rank} if level_rank is not None else {}),
    )
    assert response.status_code == 201, response.text
    return response.json()


async def fact(actor: Actor, body: str, **fields) -> dict:
    response = await actor.client.post(
        "/memory/items", json={"kind": "fact", "body": body, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def titles(actor: Actor | AsyncClient, **params) -> set[str]:
    client = actor.client if isinstance(actor, Actor) else actor
    response = await client.get("/memory/items", params=params)
    assert response.status_code == 200, response.text
    return {item["title"] or item["excerpt"] for item in response.json()["items"]}


async def get(actor: Actor, item_id: str | uuid.UUID) -> dict:
    response = await actor.client.get(f"/memory/items/{item_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def status_of(actor: Actor | AsyncClient, item_id: str | uuid.UUID) -> int:
    client = actor.client if isinstance(actor, Actor) else actor
    return (await client.get(f"/memory/items/{item_id}")).status_code


async def imported(
    db: AsyncSession, project_id: str, external_id: str, *, level_rank: int = 10, **fields
) -> MemoryItem:
    """An item imported by a connector, which is how items of any level get into a project."""
    result = await service.upsert_source_item(
        db,
        connection_id=uuid.UUID(int=1),
        project_id=uuid.UUID(project_id),
        level_rank=level_rank,
        source_type="github",
        item=SourceItem(
            external_id=external_id, **{"type": "issue", "title": external_id, **fields}
        ),
    )
    await db.commit()
    return result.item


async def extracted(db: AsyncSession, body: str, *evidence: MemoryItem, **fields) -> MemoryItem:
    """A fact written by an automation."""
    created = await service.create_fact(
        db,
        None,
        body=body,
        evidence_ids=[item.id for item in evidence],
        origin=FactOrigin.AUTO,
        **fields,
    )
    await db.commit()
    return created


async def queue_reviews(world: World, project_id: str) -> None:
    response = await world.owner.client.patch(
        f"/projects/{project_id}", json={"fact_review_mode": "queue"}
    )
    assert response.status_code == 200, response.text


async def one_per_level(world: World, project_id: str) -> None:
    for level in (0, 10, 20, 30):
        await note(world.owner, project_id, f"L{level}", level_rank=level)


def is_placeholder(entry: dict, state: str = "restricted") -> bool:
    return entry["state"] == state and all(
        value is None for key, value in entry.items() if key != "state"
    )


# --- Reading: clearance, projects, workspaces -------------------------------


async def test_list_and_get_are_filtered_by_clearance(world: World) -> None:
    await one_per_level(world, world.general)

    assert await titles(world.viewer) == {"L0"}
    assert await titles(world.editor) == {"L0", "L10"}
    assert await titles(world.admin) == {"L0", "L10", "L20"}
    assert await titles(world.owner) == {"L0", "L10", "L20", "L30"}

    listed = (await world.owner.client.get("/memory/items")).json()
    by_title = {item["title"]: item["id"] for item in listed["items"]}
    assert await status_of(world.editor, by_title["L10"]) == 200
    assert await status_of(world.editor, by_title["L20"]) == 404
    assert await status_of(world.viewer, by_title["L10"]) == 404
    # No total: it would count what the caller cannot see.
    assert set(listed) == {"items", "next_cursor"}


async def test_private_project_is_invisible_to_those_outside_it(world: World) -> None:
    hidden = await note(world.owner, world.secret, "Secret plan", level_rank=0)
    await note(world.owner, world.general, "Lunch menu", level_rank=0)

    for actor in (world.editor, world.viewer):
        assert await titles(actor) == {"Lunch menu"}
        assert await titles(actor, project_id=world.secret) == set()
        assert await status_of(actor, hidden["id"]) == 404
    # Workspace admins reach every project.
    assert await titles(world.admin) == {"Secret plan", "Lunch menu"}

    await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.viewer.id)}
    )
    assert await titles(world.viewer, project_id=world.secret) == {"Secret plan"}
    assert await status_of(world.editor, hidden["id"]) == 404


async def test_each_workspace_applies_its_own_membership_and_clearance(world: World) -> None:
    await one_per_level(world, world.general)
    await note(world.outsider, world.other_general, "Other 30", level_rank=30)

    # Acme's editor is a viewer with clearance 30 in Other.
    assert await titles(world.editor) == {"L0", "L10", "Other 30"}
    assert await titles(world.editor, workspace_id=world.other) == {"Other 30"}
    assert await titles(world.editor, workspace_id=world.acme) == {"L0", "L10"}
    assert await titles(world.outsider) == {"Other 30"}
    assert await titles(world.outsider, workspace_id=world.acme) == set()
    assert await titles(world.outsider, project_id=world.general) == set()


async def test_instance_admin_without_membership_reads_nothing(api: Api, world: World) -> None:
    await note(world.outsider, world.other_general, "Other note")
    response = await world.owner.client.patch(
        f"/instance/users/{world.viewer.id}", json={"is_instance_admin": True}
    )
    assert response.status_code == 200, response.text

    assert await titles(world.viewer, workspace_id=world.other) == set()


async def test_list_filters(db: AsyncSession, world: World) -> None:
    issue = await imported(db, world.general, "issue-1", created_at="2026-01-10T00:00:00Z")
    await imported(
        db,
        world.general,
        "comment-1",
        type="comment",
        parent_external_id="issue-1",
        author={"name": "Ada Lovelace", "external_id": "ada"},
        created_at="2026-02-10T00:00:00Z",
    )
    mine = await note(world.editor, world.general, "My note")
    verified = await fact(world.editor, "Verified fact", project_id=world.general)
    await world.editor.client.put(
        f"/memory/items/{verified['id']}/verified", json={"verified": True}
    )
    await fact(world.editor, "Plain fact", project_id=world.general)
    owner = world.owner

    assert await titles(owner, kind="source") == {"issue-1", "comment-1", "My note"}
    assert await titles(owner, kind="fact") == {"Verified fact", "Plain fact"}
    assert await titles(owner, source_type="github") == {"issue-1", "comment-1"}
    assert await titles(owner, item_type="comment") == {"comment-1"}
    assert await titles(owner, item_type="note") == {"My note"}
    assert await titles(owner, author="ada lovelace") == {"comment-1"}
    assert await titles(owner, author_user_id=str(world.editor.id)) == {
        "My note",
        "Verified fact",
        "Plain fact",
    }
    assert await titles(owner, parent_id=str(issue.id)) == {"comment-1"}
    assert await titles(owner, verified=True) == {"Verified fact"}
    assert await titles(owner, verified=False) == {"Plain fact"}
    assert await titles(owner, review_status="approved") == {"Verified fact", "Plain fact"}
    assert await titles(owner, since="2026-02-01T00:00:00Z", until="2026-03-01T00:00:00Z") == {
        "comment-1"
    }
    assert await titles(owner, until="2026-02-01T00:00:00Z") == {"issue-1"}
    assert await titles(owner, workspace_id=world.other) == set()
    assert mine["author"]["user_id"] == str(world.editor.id)


async def test_list_pagination_follows_the_cursor(world: World) -> None:
    for number in range(5):
        await note(world.editor, world.general, f"N{number}")

    seen, cursor, pages = [], None, 0
    while True:
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        page = (await world.viewer.client.get("/memory/items", params=params)).json()
        assert page == {"items": [], "next_cursor": None}
        page = (await world.editor.client.get("/memory/items", params=params)).json()
        seen += [item["title"] for item in page["items"]]
        cursor, pages = page["next_cursor"], pages + 1
        if cursor is None:
            break

    assert (seen, pages) == (["N4", "N3", "N2", "N1", "N0"], 3)
    bad = await world.editor.client.get("/memory/items", params={"cursor": "not-a-cursor"})
    assert bad.status_code == 422


async def test_anonymous_callers_are_refused(anonymous: AsyncClient, world: World) -> None:
    for request in (
        anonymous.get("/memory/items"),
        anonymous.get("/memory/review"),
        anonymous.get("/memory/trash"),
        anonymous.post("/ingest", json={"project_id": world.general, "title": "T", "body": "B"}),
    ):
        assert (await request).status_code == 401


# --- Tokens -----------------------------------------------------------------


async def test_token_limited_to_projects_reads_and_writes_only_there(
    api: Api, world: World
) -> None:
    await note(world.owner, world.general, "In general")
    await note(world.owner, world.secret, "In secret")
    client, _ = await api.token(world.owner, project_ids=[world.secret])

    assert await titles(client) == {"In secret"}
    assert await titles(client, project_id=world.general) == set()
    elsewhere = await client.post(
        "/ingest", json={"project_id": world.general, "title": "T", "body": "B"}
    )
    assert elsewhere.status_code == 404
    inside = await client.post(
        "/ingest", json={"project_id": world.secret, "title": "T", "body": "B"}
    )
    assert inside.status_code == 201


async def test_token_with_a_level_ceiling_never_goes_above_it(api: Api, world: World) -> None:
    await one_per_level(world, world.general)
    client, _ = await api.token(world.owner, max_level_rank=10)
    by_title = {
        item["title"]: item["id"]
        for item in (await world.owner.client.get("/memory/items")).json()["items"]
    }

    assert await titles(client) == {"L0", "L10"}
    assert await status_of(client, by_title["L20"]) == 404
    above = await client.post(
        "/ingest", json={"project_id": world.general, "title": "T", "body": "B", "level_rank": 20}
    )
    assert above.status_code == 403
    # It cannot raise an item out of its own sight, nor touch what is above it.
    raised = await client.put(f"/memory/items/{by_title['L10']}/level", json={"level_rank": 20})
    assert raised.status_code == 403
    lowered = await client.put(
        f"/memory/items/{by_title['L20']}/level", json={"level_rank": 0, "lowering": True}
    )
    assert lowered.status_code == 404
    assert (await client.delete(f"/memory/items/{by_title['L30']}")).status_code == 404


async def test_read_only_token_reads_but_never_writes(api: Api, world: World) -> None:
    item = await note(world.owner, world.general, "Readable")
    client, _ = await api.token(world.owner, read_only=True)

    assert await titles(client) == {"Readable"}
    assert await status_of(client, item["id"]) == 200
    item_url = f"/memory/items/{item['id']}"
    writes = [
        client.post("/ingest", json={"project_id": world.general, "title": "T", "body": "B"}),
        client.post(
            "/ingest/batch",
            json={"items": [{"project_id": world.general, "title": "T", "body": "B"}]},
        ),
        client.post("/memory/items", json={"project_id": world.general, "body": "B"}),
        client.patch(item_url, json={"title": "X"}),
        client.put(f"{item_url}/level", json={"level_rank": 0, "lowering": True}),
        client.put(f"{item_url}/verified", json={"verified": True}),
        client.delete(item_url),
        client.post(f"{item_url}/restore"),
        client.post(f"{item_url}/review", json={"decision": "approve"}),
        client.post(f"{item_url}/reports", json={"reason": "wrong"}),
        client.post(
            "/memory/review/decisions",
            json={"decisions": [{"item_id": item["id"], "decision": "reject"}]},
        ),
    ]
    for write in writes:
        response = await write
        assert response.status_code == 403, response.request
        assert response.json()["detail"] == READ_ONLY
    # Even for the owner, such a token is a viewer: no inbox, no trash.
    assert (await client.get("/memory/review")).json()["items"] == []
    assert (await get(world.owner, item["id"]))["title"] == "Readable"


async def test_token_stops_working_when_its_owner_is_suspended(api: Api, world: World) -> None:
    item = await note(world.editor, world.general, "Mine")
    client, _ = await api.token(world.editor)
    member_url = f"/workspaces/{world.acme}/members/{world.editor.id}"

    await world.admin.client.patch(member_url, json={"status": "suspended"})

    for reader in (world.editor.client, client):
        assert await titles(reader, workspace_id=world.acme) == set()
        assert await titles(reader, project_id=world.general) == set()
        assert await status_of(reader, item["id"]) == 404
        assert (await reader.delete(f"/memory/items/{item['id']}")).status_code == 404
        ingest = await reader.post(
            "/ingest", json={"project_id": world.general, "title": "T", "body": "B"}
        )
        assert ingest.status_code == 404
    # The suspension is of the Acme membership only.
    assert (await world.editor.client.get(f"/workspaces/{world.other}")).status_code == 200

    await world.admin.client.patch(member_url, json={"status": "active"})
    assert await titles(client) == {"Mine"}


async def test_deactivated_account_reads_nothing(api: Api, world: World) -> None:
    await note(world.editor, world.general, "Mine")
    client, _ = await api.token(world.editor)

    await world.owner.client.patch(f"/instance/users/{world.editor.id}", json={"is_active": False})

    assert (await client.get("/memory/items")).status_code == 401
    assert (await world.editor.client.get("/memory/items")).status_code == 401


# --- Facts: review status ---------------------------------------------------


@pytest.mark.parametrize("mode", ["auto", "queue"])
async def test_http_token_fact_follows_project_review_mode(
    api: Api, world: World, mode: str
) -> None:
    if mode == "queue":
        await queue_reviews(world, world.general)
    author, _ = await api.token(world.editor)
    created = await author.post(
        "/memory/items",
        json={"kind": "fact", "project_id": world.general, "level_rank": 0, "body": "A fact"},
    )
    assert created.status_code == 201, created.text
    item = created.json()
    assert (item["origin"], item["review_status"]) == (
        "auto",
        "pending" if mode == "queue" else "approved",
    )
    assert item["verified"] is False
    if mode == "auto":
        assert await status_of(world.viewer, item["id"]) == 200
        return

    url = f"/memory/items/{item['id']}/review"
    decision = {"decision": "approve", "review_revision": item["review_revision"]}
    sibling, _ = await api.token(world.editor)
    for same_author in (author, sibling):
        denied = await same_author.post(url, json=decision)
        assert denied.status_code == 403
        assert denied.json()["code"] == "fact.self_review"
    assert await status_of(world.viewer, item["id"]) == 404

    reviewer, _ = await api.token(world.admin)
    approved = await reviewer.post(url, json=decision)
    assert approved.status_code == 200, approved.text
    assert approved.json()["review_status"] == "approved"
    assert await status_of(world.viewer, item["id"]) == 200


async def test_verification_requires_a_browser_session(api: Api, world: World) -> None:
    item = await fact(world.editor, "A fact", project_id=world.general)
    url = f"/memory/items/{item['id']}"
    token, _ = await api.token(world.editor)

    assert (await token.get(url)).json()["can"]["verify"] is False
    assert (await get(world.editor, item["id"]))["can"]["verify"] is True
    denied = await token.put(f"{url}/verified", json={"verified": True})
    assert denied.status_code == 403
    assert denied.json()["code"] == "auth.session_required"
    assert (await get(world.editor, item["id"]))["verified"] is False

    verified = await world.editor.client.put(f"{url}/verified", json={"verified": True})
    assert verified.status_code == 200, verified.text
    assert verified.json()["verified"] is True
    denied = await token.put(f"{url}/verified", json={"verified": False})
    assert denied.status_code == 403
    assert denied.json()["code"] == "auth.session_required"
    assert (await get(world.editor, item["id"]))["verified"] is True


@pytest.mark.parametrize("field", ["title", "body"])
async def test_token_approval_cannot_replace_fact_text(api: Api, world: World, field: str) -> None:
    await queue_reviews(world, world.general)
    author, _ = await api.token(world.admin)
    created = await author.post(
        "/memory/items",
        json={"kind": "fact", "project_id": world.general, "title": "Title", "body": "Body"},
    )
    assert created.status_code == 201, created.text
    item_id = created.json()["id"]
    reviewer, _ = await api.token(world.editor)
    decision = {
        "decision": "approve",
        "review_revision": created.json()["review_revision"],
        field: "Replacement",
    }

    refused = await reviewer.post(f"/memory/items/{item_id}/review", json=decision)
    assert refused.status_code == 403
    assert refused.json()["code"] == "fact.self_review"
    batch = await reviewer.post(
        "/memory/review/decisions", json={"decisions": [{"item_id": item_id, **decision}]}
    )
    assert batch.status_code == 200, batch.text
    assert batch.json()["results"][0]["ok"] is False
    pending = await get(world.editor, item_id)
    assert (pending["title"], pending["body"], pending["review_status"]) == (
        "Title",
        "Body",
        "pending",
    )

    approved = await reviewer.post(
        f"/memory/items/{item_id}/review", json={**decision, field: pending[field]}
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["review_status"] == "approved"


async def test_token_text_edit_returns_approved_fact_to_queue(api: Api, world: World) -> None:
    await queue_reviews(world, world.general)
    item = await fact(world.admin, "Original text", project_id=world.general, level_rank=0)
    url = f"/memory/items/{item['id']}"
    verified = await world.admin.client.put(f"{url}/verified", json={"verified": True})
    assert verified.status_code == 200, verified.text
    writer, _ = await api.token(world.editor)

    edited = await writer.patch(url, json={"body": "Revised text"})
    assert edited.status_code == 200, edited.text
    assert (edited.json()["review_status"], edited.json()["verified"]) == ("pending", False)
    assert await status_of(world.viewer, item["id"]) == 404

    # Editing the title leaves the token's body subject to independent review.
    retitled = await world.admin.client.patch(url, json={"title": "New title"})
    assert retitled.status_code == 200, retitled.text
    sibling, _ = await api.token(world.editor)
    decision = {"decision": "approve", "review_revision": retitled.json()["review_revision"]}
    for same_writer in (writer, sibling):
        denied = await same_writer.post(f"{url}/review", json=decision)
        assert denied.status_code == 403
        assert denied.json()["code"] == "fact.self_review"

    reviewer, _ = await api.token(world.owner)
    approved = await reviewer.post(f"{url}/review", json=decision)
    assert approved.status_code == 200, approved.text
    visible = await get(world.viewer, item["id"])
    assert (visible["title"], visible["body"]) == ("New title", "Revised text")


async def test_rejecting_with_an_edit_records_the_writer(
    api: Api, db: AsyncSession, world: World
) -> None:
    await queue_reviews(world, world.general)
    item = await extracted(db, "Original text", project_id=uuid.UUID(world.general))
    url = f"/memory/items/{item.id}/review"
    token, _ = await api.token(world.editor)

    rejected = await token.post(url, json={"decision": "reject", "body": "Revised text"})
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["review_status"] == "rejected"
    denied = await token.post(
        url, json={"decision": "approve", "review_revision": rejected.json()["review_revision"]}
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "fact.self_review"

    revised = await world.admin.client.patch(f"/memory/items/{item.id}", json={"body": "Fixed"})
    assert revised.status_code == 200, revised.text
    approved = await token.post(
        url, json={"decision": "approve", "review_revision": revised.json()["review_revision"]}
    )
    assert approved.status_code == 200, approved.text
    assert (approved.json()["review_status"], approved.json()["excerpt"]) == ("approved", "Fixed")


async def test_pending_and_rejected_facts_are_invisible_outside_the_inbox(
    db: AsyncSession, world: World
) -> None:
    await queue_reviews(world, world.general)
    source = await imported(db, world.general, "issue-1", level_rank=0)
    pending = await extracted(db, "Pending fact", source)
    rejected = await extracted(db, "Rejected fact", source)
    await world.editor.client.post(
        f"/memory/items/{rejected.id}/review", json={"decision": "reject"}
    )

    for actor in (world.viewer, world.editor, world.owner):
        assert await titles(actor) == {"issue-1"}
        assert await titles(actor, kind="fact") == set()
        assert (await get(actor, source.id))["facts"] == []
    # A reader cannot ask for them, whatever the filter.
    for status in ("pending", "rejected"):
        assert await titles(world.viewer, review_status=status) == set()
    assert await status_of(world.viewer, pending.id) == 404
    assert await status_of(world.viewer, rejected.id) == 404
    for path in ("review", "reports", "restore"):
        url = f"/memory/items/{pending.id}/{path}"
        refused = await world.viewer.client.post(
            url, json={"decision": "approve", "reason": "wrong"}
        )
        assert refused.status_code == 404, path
    assert (await world.viewer.client.delete(f"/memory/items/{pending.id}")).status_code == 404

    # Editors find them through the status filter and the inbox, and can open them.
    assert await titles(world.editor, review_status="pending") == {"Pending fact"}
    assert await titles(world.editor, review_status="rejected") == {"Rejected fact"}
    assert await status_of(world.editor, pending.id) == 200

    await world.editor.client.post(
        f"/memory/items/{pending.id}/review",
        json={"decision": "approve", "review_revision": pending.review_revision},
    )
    assert await titles(world.viewer, kind="fact") == {"Pending fact"}
    assert [entry["title"] for entry in (await get(world.viewer, source.id))["facts"]] == [None]
    assert (await get(world.viewer, source.id))["facts"][0]["excerpt"] == "Pending fact"


async def test_editor_of_one_project_does_not_review_another(
    db: AsyncSession, world: World
) -> None:
    await queue_reviews(world, world.secret)
    source = await imported(db, world.secret, "issue-1", level_rank=0)
    pending = await extracted(db, "Pending in secret", source)

    assert await titles(world.editor, review_status="pending") == set()
    assert (await world.editor.client.get("/memory/review")).json()["items"] == []
    review = await world.editor.client.post(
        f"/memory/items/{pending.id}/review", json={"decision": "approve"}
    )
    assert review.status_code == 404
    # A project member who is only a viewer there cannot review either.
    await world.owner.client.post(
        f"/projects/{world.secret}/members",
        json={"user_id": str(world.editor.id), "role": "viewer"},
    )
    assert (await world.editor.client.get("/memory/review")).json()["items"] == []
    assert await status_of(world.editor, pending.id) == 404


# --- Restricted placeholders ------------------------------------------------


async def test_facts_beyond_access_collapse_into_one_placeholder(
    db: AsyncSession, world: World
) -> None:
    source = await note(world.owner, world.general, "Roadmap", level_rank=0)
    await fact(world.owner, "We open an office in Rome", evidence_ids=[source["id"]])
    for plan in ("Acquire Initech", "Close the Milan office"):
        await fact(
            world.owner, plan, title=f"Title of {plan}", evidence_ids=[source["id"]], level_rank=30
        )

    response = await world.viewer.client.get(f"/memory/items/{source['id']}")

    facts = response.json()["facts"]
    assert [entry["state"] for entry in facts] == ["available", "restricted"]
    assert facts[0]["excerpt"] == "We open an office in Rome"
    assert is_placeholder(facts[1])
    assert "Initech" not in response.text
    assert "Milan" not in response.text
    # Those who can read them see both.
    assert len((await get(world.owner, source["id"]))["facts"]) == 3
    # And nothing says there is something hidden when there is not.
    assert [entry["state"] for entry in (await get(world.admin, source["id"]))["facts"]] == [
        "available",
        "restricted",
    ]
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.admin.id}", json={"clearance_rank": 30}
    )
    assert "restricted" not in {
        entry["state"] for entry in (await get(world.admin, source["id"]))["facts"]
    }


async def test_parent_beyond_access_is_a_placeholder(db: AsyncSession, world: World) -> None:
    parent = await imported(
        db, world.general, "issue-1", level_rank=30, title="Layoffs in Q3", body="Names inside"
    )
    child = await imported(
        db, world.general, "comment-1", level_rank=0, parent_external_id="issue-1"
    )

    response = await world.editor.client.get(f"/memory/items/{child.id}")

    assert is_placeholder(response.json()["parent"])
    assert "Layoffs" not in response.text
    assert "Names inside" not in response.text
    assert (await get(world.owner, child.id))["parent"]["title"] == "Layoffs in Q3"
    assert await status_of(world.editor, parent.id) == 404
    assert await titles(world.editor, parent_id=str(parent.id)) == {"comment-1"}
    # Not even the id of the parent is given, in any answer that carries the child.
    assert response.json()["parent_id"] is None
    listed = (await world.editor.client.get("/memory/items")).json()["items"]
    assert [item["parent_id"] for item in listed] == [None]
    assert str(parent.id) not in str(listed)
    assert (await get(world.owner, child.id))["parent_id"] == str(parent.id)


async def test_evidence_hidden_by_a_scope_policy_is_a_placeholder(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = await imported(db, world.general, "issue-1", level_rank=10, title="Hidden by policy")
    two = await imported(db, world.general, "issue-2", level_rank=10, title="Hidden too")
    derived = await fact(
        world.owner, "Derived", evidence_ids=[str(one.id), str(two.id)], level_rank=20
    )

    def hide_level_ten(target: permissions.ContentTarget):
        return target.level_rank != 10

    monkeypatch.setattr(registry, "scope_policies", [hide_level_ten])
    response = await world.owner.client.get(f"/memory/items/{derived['id']}")

    [placeholder] = response.json()["evidence"]
    assert is_placeholder(placeholder)
    assert "Hidden" not in response.text
    assert await titles(world.owner) == {"Derived"}
    # A fact cannot be built on evidence the caller does not see.
    blind = await world.owner.client.post(
        "/memory/items", json={"kind": "fact", "body": "F", "evidence_ids": [str(one.id)]}
    )
    assert blind.status_code == 404


async def test_evidence_in_the_trash_shows_as_removed(db: AsyncSession, world: World) -> None:
    source = await note(world.editor, world.general, "Old decision")
    derived = await fact(world.editor, "We decided X", evidence_ids=[source["id"]])

    await world.editor.client.delete(f"/memory/items/{source['id']}")

    response = await world.viewer.client.get(f"/memory/items/{derived['id']}")
    assert response.status_code == 404  # the fact is at level 10
    response = await world.editor.client.get(f"/memory/items/{derived['id']}")
    [evidence] = response.json()["evidence"]
    assert is_placeholder(evidence, "removed")
    assert "Old decision" not in response.text


# --- Facts: the derived-content rule ----------------------------------------


async def test_manual_fact_takes_project_and_highest_level_of_its_evidence(
    db: AsyncSession, world: World
) -> None:
    low = await imported(db, world.general, "low", level_rank=0)
    high = await imported(db, world.general, "high", level_rank=20)

    created = await fact(world.admin, "Derived", evidence_ids=[str(low.id), str(high.id)])

    assert (created["project_id"], created["level_rank"]) == (world.general, 20)
    assert (created["origin"], created["review_status"], created["verified"]) == (
        "manual",
        "approved",
        False,
    )
    evidence = (await get(world.admin, created["id"]))["evidence"]
    assert {entry["title"] for entry in evidence} == {"low", "high"}
    assert {entry["changed"] for entry in evidence} == {False}
    for source in (low, high):
        [derived] = (await get(world.admin, source.id))["facts"]
        assert derived["id"] == created["id"]
    # The editor reads the low evidence but not the fact, which sits at 20.
    assert await status_of(world.editor, created["id"]) == 404
    assert is_placeholder((await get(world.editor, low.id))["facts"][0])


async def test_fact_cannot_be_created_below_its_evidence(db: AsyncSession, world: World) -> None:
    high = await imported(db, world.general, "high", level_rank=20)
    payload = {"kind": "fact", "body": "F", "evidence_ids": [str(high.id)]}

    below = await world.admin.client.post("/memory/items", json={**payload, "level_rank": 10})
    above = await world.owner.client.post("/memory/items", json={**payload, "level_rank": 30})
    beyond = await world.admin.client.post("/memory/items", json={**payload, "level_rank": 30})

    assert below.status_code == 422
    assert "below its evidence" in below.json()["detail"]
    assert (above.status_code, above.json()["level_rank"]) == (201, 30)
    assert beyond.status_code == 403


async def test_fact_cannot_cite_evidence_the_author_does_not_see(
    db: AsyncSession, world: World
) -> None:
    high = await imported(db, world.general, "high", level_rank=20)
    private = await imported(db, world.secret, "private", level_rank=0)

    for evidence in (high, private):
        response = await world.editor.client.post(
            "/memory/items", json={"kind": "fact", "body": "F", "evidence_ids": [str(evidence.id)]}
        )
        assert response.status_code == 404
    assert await titles(world.owner, kind="fact") == set()


async def test_evidence_across_projects_is_refused(db: AsyncSession, world: World) -> None:
    here = await imported(db, world.general, "here")
    there = await imported(db, world.secret, "there")

    mixed = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "F", "evidence_ids": [str(here.id), str(there.id)]},
    )
    moved = await world.owner.client.post(
        "/memory/items",
        json={
            "kind": "fact",
            "body": "F",
            "evidence_ids": [str(here.id)],
            "project_id": world.secret,
        },
    )
    other_workspace = await imported(db, world.other_general, "elsewhere")
    across = await world.owner.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "F", "evidence_ids": [str(here.id), str(other_workspace.id)]},
    )

    assert (mixed.status_code, moved.status_code, across.status_code) == (422, 422, 422)
    assert "one project" in mixed.json()["detail"]
    assert await titles(world.owner, kind="fact") == set()


async def test_fact_and_note_payloads_are_validated(world: World) -> None:
    source = await note(world.editor, world.general, "Source")
    derived = await fact(world.editor, "F", evidence_ids=[source["id"]])
    post = world.editor.client.post

    invalid = [
        {"kind": "fact", "body": "F"},  # neither a project nor evidence
        {"kind": "fact", "body": "F", "evidence_ids": [derived["id"]]},  # a fact as evidence
        {"kind": "note", "body": "B"},  # no project
        {"kind": "note", "body": "B", "project_id": world.general, "evidence_ids": [source["id"]]},
        {"kind": "note", "body": "", "project_id": world.general},
        {"kind": "note", "body": "B", "project_id": world.general, "level_rank": 15},
    ]
    for payload in invalid:
        assert (await post("/memory/items", json=payload)).status_code == 422, payload
    as_viewer = await world.viewer.client.post(
        "/memory/items", json={"body": "B", "project_id": world.general, "level_rank": 0}
    )
    assert as_viewer.status_code == 403


# --- Levels -----------------------------------------------------------------


async def test_editor_raises_a_level_within_their_clearance(world: World) -> None:
    item = await note(world.editor, world.general, "Note", level_rank=0)
    url = f"/memory/items/{item['id']}/level"

    raised = await world.editor.client.put(url, json={"level_rank": 10})

    assert raised.status_code == 200
    assert raised.json()["item"]["level_rank"] == 10
    assert raised.json()["audience"] == {
        "from_level_rank": 0,
        "to_level_rank": 10,
        "before": 4,
        "after": 3,
        "gained": -1,
    }
    assert await status_of(world.viewer, item["id"]) == 404
    # Not above their own clearance, not to a level that does not exist, not as a viewer.
    assert (await world.editor.client.put(url, json={"level_rank": 20})).status_code == 403
    assert (await world.editor.client.put(url, json={"level_rank": 15})).status_code == 422
    await world.owner.client.put(url, json={"level_rank": 0, "lowering": True})
    assert (await world.viewer.client.put(url, json={"level_rank": 10})).status_code == 403


async def test_raising_a_source_over_rest_raises_its_facts(world: World) -> None:
    source = await note(world.admin, world.general, "Source", level_rank=10)
    derived = await fact(world.admin, "Derived", evidence_ids=[source["id"]])
    assert await titles(world.editor, kind="fact") == {"Derived"}

    await world.admin.client.put(f"/memory/items/{source['id']}/level", json={"level_rank": 20})

    assert (await get(world.admin, derived["id"]))["level_rank"] == 20
    assert await titles(world.editor) == set()


async def test_lowering_must_be_explicit_and_is_audited_with_the_audience(
    api: Api, world: World
) -> None:
    item = await note(world.owner, world.general, "Board minutes", level_rank=20)
    url = f"/memory/items/{item['id']}/level"

    implicit = await world.admin.client.put(url, json={"level_rank": 0})
    assert implicit.status_code == 422
    assert (await get(world.admin, item["id"]))["level_rank"] == 20

    preview = await world.admin.client.get(f"{url}-change", params={"level_rank": 0})
    assert preview.json() == {
        "from_level_rank": 20,
        "to_level_rank": 0,
        "before": 2,
        "after": 4,
        "gained": 2,
    }
    assert (await get(world.admin, item["id"]))["level_rank"] == 20
    assert await api.audit(world.owner, world.acme, action="memory_item.lower_level") == []

    lowered = await world.admin.client.put(url, json={"level_rank": 0, "lowering": True})

    assert lowered.status_code == 200
    assert lowered.json()["audience"] == preview.json()
    assert lowered.json()["item"]["level_rank"] == 0
    assert await titles(world.viewer) == {"Board minutes"}
    [event] = await api.audit(world.owner, world.acme, action="memory_item.lower_level")
    assert (event["actor"]["user_id"], event["target_type"], event["target_id"]) == (
        str(world.admin.id),
        "memory_item",
        item["id"],
    )
    assert event["metadata"] | {"kind": "source"} == {
        "kind": "source",
        "project_id": world.general,
        "source_type": "manual",
        "level_rank": 0,
        "audience_id": None,
        "from": 20,
        "to": 0,
        "audience_before": 2,
        "audience_after": 4,
        "gained": 2,
    }
    # The audit event explains the change without carrying the content.
    assert "Board minutes" not in str(event)
    # "Lowering" to a higher or equal level is not a way around the raise rules.
    assert (
        await world.admin.client.put(url, json={"level_rank": 30, "lowering": True})
    ).status_code == 422


async def test_a_level_change_waiting_for_the_item_is_checked_again(
    db: AsyncSession, world: World
) -> None:
    item = await note(world.owner, world.general, "Plan", level_rank=0)
    await service.raise_level(db, world.owner.principal, uuid.UUID(item["id"]), 30)

    lowering = asyncio.create_task(
        world.editor.client.put(
            f"/memory/items/{item['id']}/level", json={"level_rank": 0, "lowering": True}
        )
    )
    await wait_until_blocked(lowering)
    await db.commit()

    assert (await lowering).status_code == 404
    assert (await get(world.owner, item["id"]))["level_rank"] == 30


async def test_audience_counts_only_people_with_access_to_the_project(
    api: Api, world: World
) -> None:
    item = await note(world.owner, world.secret, "Private", level_rank=20)
    url = f"/memory/items/{item['id']}/level-change"

    # Secret is private: only the owner and the admin reach it.
    preview = (await world.owner.client.get(url, params={"level_rank": 0})).json()
    assert (preview["before"], preview["after"]) == (2, 2)

    await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(world.viewer.id)}
    )
    await world.admin.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
    )
    preview = (await world.owner.client.get(url, params={"level_rank": 0})).json()
    assert (preview["before"], preview["after"], preview["gained"]) == (2, 3, 1)
    assert (await world.viewer.client.get(url, params={"level_rank": 0})).status_code == 404


async def test_fact_never_ends_below_its_evidence(db: AsyncSession, world: World) -> None:
    low = await imported(db, world.general, "low", level_rank=10)
    high = await imported(db, world.general, "high", level_rank=20)
    derived = await fact(
        world.owner, "Derived", evidence_ids=[str(low.id), str(high.id)], level_rank=30
    )
    url = f"/memory/items/{derived['id']}/level"

    to_evidence = await world.owner.client.put(url, json={"level_rank": 20, "lowering": True})
    below = await world.owner.client.put(url, json={"level_rank": 10, "lowering": True})

    assert to_evidence.status_code == 200
    assert below.status_code == 422
    assert "below its evidence" in below.json()["detail"]
    # Evidence in the trash still holds the fact up.
    await world.owner.client.delete(f"/memory/items/{high.id}")
    below = await world.owner.client.put(url, json={"level_rank": 10, "lowering": True})
    assert below.status_code == 422
    assert (await get(world.owner, derived["id"]))["level_rank"] == 20
    # Lowering the evidence itself does not pull the fact down.
    await world.owner.client.put(
        f"/memory/items/{low.id}/level", json={"level_rank": 0, "lowering": True}
    )
    assert (await get(world.owner, derived["id"]))["level_rank"] == 20


async def test_imports_and_edits_never_change_a_level(db: AsyncSession, world: World) -> None:
    item = await imported(db, world.general, "issue-1", level_rank=20)

    await imported(db, world.general, "issue-1", level_rank=0, body="changed in the source")
    edited = await world.admin.client.patch(f"/memory/items/{item.id}", json={"level_rank": 0})

    assert edited.status_code == 422
    assert (await get(world.admin, item.id))["level_rank"] == 20
    assert await titles(world.editor) == set()


# --- Notes and edits --------------------------------------------------------


async def test_note_defaults_to_the_level_of_the_project(world: World) -> None:
    created = await note(world.editor, world.general, "Standup notes", labels=["team"])

    assert (created["kind"], created["source_type"], created["item_type"]) == (
        "source",
        "manual",
        "note",
    )
    assert created["level_rank"] == 10
    assert created["author"] == {
        "name": "Editor",
        "external_id": None,
        "user_id": str(world.editor.id),
    }
    assert created["provenance"] == {
        "user_id": str(world.editor.id),
        "token_id": None,
        "client_name": None,
    }
    assert (created["labels"], created["excerpt"]) == (["team"], "Body of Standup notes")
    assert (await get(world.editor, created["id"]))["body"] == "Body of Standup notes"


async def test_nobody_writes_above_their_clearance(api: Api, world: World) -> None:
    junior = await api.join(world.owner, world.acme, "junior@example.com", clearance_rank=0)
    payload = {"project_id": world.general, "title": "T", "body": "B"}

    # The default of the project (10) is above the junior's clearance (0).
    for path in ("/memory/items", "/ingest"):
        by_default = await junior.client.post(path, json=payload)
        explicit = await junior.client.post(path, json={**payload, "level_rank": 0})
        above = await junior.client.post(path, json={**payload, "level_rank": 10})
        assert by_default.status_code == 403, path
        assert "above your clearance" in by_default.json()["detail"]
        assert explicit.status_code == 201, path
        assert above.status_code == 403, path
    as_fact = await junior.client.post(
        "/memory/items", json={"kind": "fact", "body": "F", "project_id": world.general}
    )
    assert as_fact.status_code == 403
    assert {
        item["level_rank"] for item in (await junior.client.get("/memory/items")).json()["items"]
    } == {0}


async def test_editing_a_note_and_who_may_do_it(db: AsyncSession, world: World) -> None:
    item = await note(world.editor, world.general, "Draft", level_rank=0, url="https://a.example")
    url = f"/memory/items/{item['id']}"

    edited = await world.editor.client.patch(url, json={"title": "Final", "url": None})

    assert edited.status_code == 200
    assert (edited.json()["title"], edited.json()["url"]) == ("Final", None)
    assert edited.json()["excerpt"] == "Body of Draft"
    assert (await world.viewer.client.patch(url, json={"title": "X"})).status_code == 403
    assert (await world.outsider.client.patch(url, json={"title": "X"})).status_code == 404
    assert (await world.editor.client.patch(url, json={"body": None})).status_code == 422
    assert (await get(world.viewer, item["id"]))["title"] == "Final"

    above = await note(world.owner, world.general, "Above", level_rank=20)
    hidden = await world.editor.client.patch(f"/memory/items/{above['id']}", json={"title": "X"})
    assert hidden.status_code == 404
    synced = await imported(db, world.general, "issue-1")
    from_source = await world.owner.client.patch(f"/memory/items/{synced.id}", json={"title": "X"})
    assert from_source.status_code == 422
    assert "in its source" in from_source.json()["detail"]


async def test_editing_evidence_flags_the_fact_until_someone_verifies_it_again(
    world: World,
) -> None:
    source = await note(world.editor, world.general, "Policy")
    derived = await fact(world.editor, "Refunds within 30 days", evidence_ids=[source["id"]])
    verify = f"/memory/items/{derived['id']}/verified"
    await world.editor.client.put(verify, json={"verified": True})

    await world.editor.client.patch(
        f"/memory/items/{source['id']}", json={"body": "Refunds within 14 days"}
    )

    flagged = await get(world.editor, derived["id"])
    assert (flagged["evidence_changed"], flagged["verified"]) == (True, True)
    assert flagged["evidence"][0]["changed"] is True

    # Verifying the fact as shown confirms it: without that, the flag stays.
    kept = await world.editor.client.put(verify, json={"verified": True})
    assert kept.json()["evidence_changed"] is True
    shown = await world.editor.client.get(f"/memory/items/{derived['id']}/summary")
    confirmed = await world.editor.client.put(
        verify, json={"verified": True, "summary_revision": shown.json()["revision"]}
    )
    assert confirmed.json()["evidence_changed"] is False
    assert (await get(world.editor, derived["id"]))["evidence"][0]["changed"] is False


async def test_editing_a_verified_fact_clears_the_verification(world: World) -> None:
    created = await fact(world.editor, "We ship on Fridays", project_id=world.general)
    url = f"/memory/items/{created['id']}"
    verified = await world.editor.client.put(f"{url}/verified", json={"verified": True})
    assert (verified.json()["verified"], verified.json()["verified_by_id"]) == (
        True,
        str(world.editor.id),
    )
    assert verified.json()["verified_at"] is not None

    edited = await world.editor.client.patch(url, json={"body": "We ship on Mondays"})

    assert (edited.json()["verified"], edited.json()["verified_by_id"]) == (False, None)
    # The fact is at level 10: the viewer cannot even see it, the admin can verify it.
    as_viewer = await world.viewer.client.put(f"{url}/verified", json={"verified": True})
    as_admin = await world.admin.client.put(f"{url}/verified", json={"verified": True})
    assert (as_viewer.status_code, as_admin.status_code) == (404, 200)
    source = await note(world.editor, world.general, "A note")
    not_a_fact = await world.editor.client.put(
        f"/memory/items/{source['id']}/verified", json={"verified": True}
    )
    assert not_a_fact.status_code == 422


# --- Trash ------------------------------------------------------------------


async def trash_titles(actor: Actor, **params) -> set[str]:
    response = await actor.client.get("/memory/trash", params=params)
    assert response.status_code == 200, response.text
    return {item["title"] for item in response.json()["items"]}


async def test_trash_hides_an_item_and_restore_brings_it_back(world: World) -> None:
    item = await note(world.editor, world.general, "Mistake", level_rank=0)
    url = f"/memory/items/{item['id']}"

    assert (await world.viewer.client.delete(url)).status_code == 403
    assert (await world.editor.client.delete(url)).status_code == 204

    for actor in (world.viewer, world.editor, world.owner):
        assert await titles(actor) == set()
        assert await status_of(actor, item["id"]) == 404
    assert (await world.editor.client.delete(url)).status_code == 404
    assert (await world.editor.client.patch(url, json={"title": "X"})).status_code == 404
    assert await trash_titles(world.editor) == {"Mistake"}
    [listed] = (await world.editor.client.get("/memory/trash")).json()["items"]
    assert listed["trashed_at"] is not None
    assert listed["purge_at"] > listed["trashed_at"]

    assert (await world.viewer.client.post(f"{url}/restore")).status_code == 404
    restored = await world.editor.client.post(f"{url}/restore")
    assert restored.status_code == 200
    assert (restored.json()["trashed_at"], restored.json()["purge_at"]) == (None, None)
    assert await titles(world.viewer) == {"Mistake"}
    assert await trash_titles(world.editor) == set()
    assert (await world.editor.client.post(f"{url}/restore")).status_code == 409


async def test_trash_listing_is_for_editors_within_their_access(world: World) -> None:
    for title, project, level in (
        ("General 0", world.general, 0),
        ("General 20", world.general, 20),
        ("Secret 0", world.secret, 0),
    ):
        item = await note(world.owner, project, title, level_rank=level)
        await world.owner.client.delete(f"/memory/items/{item['id']}")

    assert await trash_titles(world.viewer) == set()
    assert await trash_titles(world.editor) == {"General 0"}
    assert await trash_titles(world.admin) == {"General 0", "General 20", "Secret 0"}
    assert await trash_titles(world.admin, project_id=world.secret) == {"Secret 0"}
    assert await trash_titles(world.outsider) == set()
    # An editor cannot restore what is above their clearance.
    hidden = (
        await world.admin.client.get("/memory/trash", params={"project_id": world.general})
    ).json()
    by_title = {item["title"]: item["id"] for item in hidden["items"]}
    restore = await world.editor.client.post(f"/memory/items/{by_title['General 20']}/restore")
    assert restore.status_code == 404


async def test_replies_beyond_the_caller_keep_an_item_out_of_their_hands(
    db: AsyncSession, world: World
) -> None:
    issue = await imported(db, world.general, "issue-1", level_rank=0)
    hidden = await imported(
        db, world.general, "comment-1", level_rank=30, parent_external_id="issue-1"
    )
    url = f"/memory/items/{issue.id}"

    trashed = await world.editor.client.delete(url)

    assert trashed.status_code == 403
    assert "you cannot access" in trashed.json()["detail"]
    assert await status_of(world.owner, hidden.id) == 200
    assert await status_of(world.editor, issue.id) == 200
    # Out of the trash only with everything that went there with it.
    assert (await world.owner.client.delete(url)).status_code == 204
    assert (await world.editor.client.post(f"{url}/restore")).status_code == 403
    assert (await world.owner.client.post(f"{url}/restore")).status_code == 200
    assert await status_of(world.owner, hidden.id) == 200


async def test_trashing_a_source_hides_its_auto_facts(db: AsyncSession, world: World) -> None:
    source = await imported(db, world.general, "issue-1", level_rank=0)
    await imported(db, world.general, "comment-1", level_rank=0, parent_external_id="issue-1")
    await extracted(db, "Extracted fact", source)
    await fact(world.editor, "Manual fact", evidence_ids=[str(source.id)], level_rank=0)

    await world.editor.client.delete(f"/memory/items/{source.id}")

    assert await titles(world.viewer) == {"Manual fact"}
    assert await trash_titles(world.editor) == {"issue-1", "comment-1", None}

    await world.editor.client.post(f"/memory/items/{source.id}/restore")
    assert await titles(world.viewer) == {"issue-1", "comment-1", "Extracted fact", "Manual fact"}


# --- Review inbox -----------------------------------------------------------


async def inbox(actor: Actor, **params) -> list[dict]:
    response = await actor.client.get("/memory/review", params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_review_inbox_lists_pending_facts_with_their_evidence(
    db: AsyncSession, world: World
) -> None:
    await queue_reviews(world, world.general)
    source = await imported(
        db, world.general, "issue-1", level_rank=0, body="The API limit is 100 requests per minute"
    )
    pending = await extracted(db, "The API limit is 100 rpm", source)
    await fact(world.editor, "Manual facts skip the queue", project_id=world.general)

    [entry] = await inbox(world.editor)

    assert entry["item"]["id"] == str(pending.id)
    assert (entry["item"]["review_status"], entry["item"]["origin"]) == ("pending", "auto")
    assert entry["body"] == "The API limit is 100 rpm"
    [evidence] = entry["evidence"]
    assert (evidence["state"], evidence["title"], evidence["changed"]) == (
        "available",
        "issue-1",
        False,
    )
    assert evidence["excerpt"] == "The API limit is 100 requests per minute"
    assert entry["reports"] == []
    assert await inbox(world.viewer) == []
    assert await inbox(world.outsider) == []
    assert await inbox(world.editor, project_id=world.secret) == []
    assert await inbox(world.editor, workspace_id=world.other) == []


async def test_inbox_shows_only_what_the_editor_may_read(db: AsyncSession, world: World) -> None:
    await queue_reviews(world, world.general)
    source = await imported(db, world.general, "issue-1", level_rank=20)
    await extracted(db, "Restricted pending fact", source)

    assert await inbox(world.editor) == []
    assert len(await inbox(world.admin)) == 1


async def test_approve_reject_and_edit_then_approve(
    db: AsyncSession, api: Api, world: World
) -> None:
    await queue_reviews(world, world.general)
    source = await imported(db, world.general, "issue-1", level_rank=0)
    first = await extracted(db, "Right", source)
    second = await extracted(db, "Wrong", source)
    third = await extracted(db, "Almost rihgt", source)
    review = world.editor.client.post

    approved = await review(
        f"/memory/items/{first.id}/review",
        json={"decision": "approve", "review_revision": first.review_revision},
    )
    rejected = await review(f"/memory/items/{second.id}/review", json={"decision": "reject"})
    corrected = await review(
        f"/memory/items/{third.id}/review",
        json={
            "decision": "approve",
            "review_revision": third.review_revision,
            "body": "Almost right",
        },
    )

    assert [response.status_code for response in (approved, rejected, corrected)] == [200] * 3
    assert approved.json()["review_status"] == "approved"
    assert rejected.json()["review_status"] == "rejected"
    assert (corrected.json()["review_status"], corrected.json()["excerpt"]) == (
        "approved",
        "Almost right",
    )
    # Approving is not verifying, and the fact stays labelled as extracted.
    assert (approved.json()["verified"], approved.json()["origin"]) == (False, "auto")
    assert await inbox(world.editor) == []
    assert await titles(world.viewer, kind="fact") == {"Right", "Almost right"}
    events = await api.audit(world.owner, world.acme)
    decisions = [
        event
        for event in events
        if event["action"] in ("memory_item.approve", "memory_item.reject")
    ]
    assert {(event["action"], event["target_id"]) for event in decisions} == {
        ("memory_item.approve", str(first.id)),
        ("memory_item.reject", str(second.id)),
        ("memory_item.approve", str(third.id)),
    }
    assert {event["actor"]["user_id"] for event in decisions} == {str(world.editor.id)}

    # A decision can be reversed, and only facts are reviewed.
    again = await review(
        f"/memory/items/{second.id}/review",
        json={"decision": "approve", "review_revision": second.review_revision},
    )
    assert again.json()["review_status"] == "approved"
    on_source = await review(f"/memory/items/{source.id}/review", json={"decision": "reject"})
    assert on_source.status_code == 422
    as_viewer = await world.viewer.client.post(
        f"/memory/items/{first.id}/review", json={"decision": "reject"}
    )
    assert as_viewer.status_code == 403
    assert (await get(world.viewer, first.id))["review_status"] == "approved"


async def test_batch_decisions_succeed_or_fail_one_by_one(db: AsyncSession, world: World) -> None:
    await queue_reviews(world, world.general)
    await queue_reviews(world, world.secret)
    source = await imported(db, world.general, "issue-1", level_rank=0)
    private = await imported(db, world.secret, "issue-2", level_rank=0)
    keep, drop, fix = [await extracted(db, body, source) for body in ("Keep", "Drop", "Fxi")]
    unreachable = await extracted(db, "Private", private)
    decisions = [
        {"item_id": str(keep.id), "decision": "approve", "review_revision": keep.review_revision},
        {"item_id": str(unreachable.id), "decision": "approve"},
        {"item_id": str(drop.id), "decision": "reject"},
        {"item_id": str(uuid.uuid4()), "decision": "approve"},
        {"item_id": str(source.id), "decision": "approve"},
        {
            "item_id": str(fix.id),
            "decision": "approve",
            "review_revision": fix.review_revision,
            "body": "Fix",
        },
    ]

    response = await world.editor.client.post(
        "/memory/review/decisions", json={"decisions": decisions}
    )

    assert response.status_code == 200
    results = response.json()["results"]
    assert [result["ok"] for result in results] == [True, False, True, False, False, True]
    assert [result["error"] for result in results] == [
        None,
        "Memory item not found",
        None,
        "Memory item not found",
        "Only facts can be reviewed and verified",
        None,
    ]
    assert results[5]["item"]["excerpt"] == "Fix"
    assert await titles(world.viewer, kind="fact") == {"Keep", "Fix"}
    assert await titles(world.owner, review_status="pending") == {"Private"}
    too_many = await world.editor.client.post(
        "/memory/review/decisions",
        json={"decisions": [{"item_id": str(keep.id), "decision": "approve"}] * 101},
    )
    assert too_many.status_code == 422


async def test_safe_batch_rechecks_pending_status_evidence_and_reviewed_text(
    db: AsyncSession, world: World
) -> None:
    await queue_reviews(world, world.general)
    source = await db.get_one(
        MemoryItem,
        uuid.UUID((await note(world.editor, world.general, "Source", level_rank=0))["id"]),
    )
    other_source = await db.get_one(
        MemoryItem,
        uuid.UUID((await note(world.editor, world.general, "Other", level_rank=0))["id"]),
    )
    rejected, edited, safe = [
        await extracted(db, body, source) for body in ("Rejected", "Edited", "Safe")
    ]
    changed_evidence = await extracted(db, "Changed evidence", other_source)
    without_evidence = await extracted(
        db, "No evidence", project_id=uuid.UUID(world.general), level_rank=0
    )
    revisions = {
        row["item"]["id"]: row["item"]["review_revision"] for row in await inbox(world.admin)
    }
    decisions = [
        {"item_id": str(item.id), "decision": "approve", "review_revision": revisions[str(item.id)]}
        for item in (rejected, changed_evidence, without_evidence, edited, safe)
    ]
    await service.update_item(db, world.editor.principal, other_source.id, {"body": "New source"})
    await service.update_item(db, world.editor.principal, edited.id, {"body": "New fact"})
    await service.review_fact(
        db, world.editor.principal, rejected.id, service.ReviewDecision.REJECT
    )
    assert rejected.review_revision == revisions[str(rejected.id)]

    approval = asyncio.create_task(
        world.admin.client.post(
            "/memory/review/decisions", json={"safe_only": True, "decisions": decisions}
        )
    )
    await wait_until_blocked(approval)
    assert not approval.done()
    await db.commit()
    response = await approval
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [result["ok"] for result in results] == [False, False, False, False, True]
    assert [result["error"] for result in results[:4]] == [
        "This fact is no longer eligible for safe approval.",
        "This fact is no longer eligible for safe approval.",
        "This fact is no longer eligible for safe approval.",
        "The fact changed. Read it again before approving.",
    ]
    assert (await get(world.admin, rejected.id))["review_status"] == "rejected"
    assert await titles(world.viewer, kind="fact") == {"Safe"}


async def test_safe_batch_rejects_evidence_awaiting_confirmation(
    db: AsyncSession, world: World
) -> None:
    await queue_reviews(world, world.general)
    original = await note(world.editor, world.general, "Source", level_rank=0)
    source = await db.get_one(MemoryItem, uuid.UUID(original["id"]))
    pending = await extracted(db, "Unconfirmed fact", source)
    pending.evidence_needs_confirmation = True
    await db.commit()

    [review] = await inbox(world.admin)
    assert not review["item"]["evidence_changed"]
    [evidence] = review["evidence"]
    assert (evidence["state"], evidence["changed"]) == ("available", False)
    decision = {
        "item_id": str(pending.id),
        "decision": "approve",
        "review_revision": review["item"]["review_revision"],
    }
    response = await world.admin.client.post(
        "/memory/review/decisions", json={"safe_only": True, "decisions": [decision]}
    )
    assert response.status_code == 200, response.text
    [result] = response.json()["results"]
    assert not result["ok"]
    assert result["error"] == "This fact is no longer eligible for safe approval."
    assert (await get(world.admin, pending.id))["review_status"] == "pending"


async def test_safe_batch_rejects_a_fact_that_lost_evidence(
    api: Api, db: AsyncSession, world: World
) -> None:
    await queue_reviews(world, world.general)
    lost = await note(world.editor, world.general, "Lost source", level_rank=0)
    kept = await note(world.editor, world.general, "Surviving source", level_rank=0)
    manual = await fact(world.editor, "Original text", evidence_ids=[lost["id"], kept["id"]])
    assert (manual["origin"], manual["review_status"]) == ("manual", "approved")

    token, _ = await api.token(world.editor)
    edited = await token.patch(f"/memory/items/{manual['id']}", json={"body": "Revised text"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["review_status"] == "pending"
    assert await service.purge_item(db, uuid.UUID(lost["id"])) == 1
    await db.commit()

    [pending] = await inbox(world.admin)
    assert pending["item"]["id"] == manual["id"]
    assert pending["item"]["evidence_lost"] is True
    assert pending["item"]["evidence_changed"] is False
    assert pending["reports"] == []
    [evidence] = pending["evidence"]
    assert (evidence["title"], evidence["state"], evidence["changed"]) == (
        kept["title"],
        "available",
        False,
    )
    decision = {
        "item_id": manual["id"],
        "decision": "approve",
        "review_revision": pending["item"]["review_revision"],
    }
    response = await world.admin.client.post(
        "/memory/review/decisions", json={"safe_only": True, "decisions": [decision]}
    )
    assert response.status_code == 200, response.text
    [result] = response.json()["results"]
    assert not result["ok"]
    assert result["error"] == "This fact is no longer eligible for safe approval."
    assert (await get(world.admin, manual["id"]))["review_status"] == "pending"


@pytest.mark.parametrize("kind", ["page", "whiteboard"])
async def test_safe_batch_refuses_evidence_with_a_pending_mirror(
    db: AsyncSession, world: World, kind: str
) -> None:
    await queue_reviews(world, world.general)
    actor = world.editor
    if kind == "page":
        original = await create_page(actor, world.general, level_rank=0)
        await save_page(original["id"], ["Original text"])
        await page_tasks.sync_memory.func(page_id=original["id"])
    else:
        original = await create_whiteboard(actor, world.general, level_rank=0)
        assert (await put_scene(actor, original, [label("a", "Original text")])).status_code == 200
        await whiteboard_tasks.mirror.func(whiteboard_id=original["id"])
    source = await db.scalar(select(MemoryItem).where(MemoryItem.external_id == original["id"]))
    assert source.body == "Original text"
    derived = await extracted(db, "Fact from original text", source)
    item_id = str(derived.id)

    if kind == "page":
        await save_page(original["id"], ["Edited text"])
    else:
        assert (await put_scene(actor, original, [label("a", "Edited text")])).status_code == 200
    [entry] = await inbox(world.admin)
    assert entry["evidence"][0]["changed"] is False

    response = await world.admin.client.post(
        "/memory/review/decisions",
        json={
            "safe_only": True,
            "decisions": [
                {
                    "item_id": item_id,
                    "decision": "approve",
                    "review_revision": entry["item"]["review_revision"],
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    [result] = response.json()["results"]
    assert result["ok"] is False
    assert result["error"] == "This fact is no longer eligible for safe approval."
    assert (await get(world.admin, item_id))["review_status"] == "pending"


@pytest.mark.parametrize("batch", [False, True], ids=["single", "batch"])
async def test_approval_distinguishes_a_cleared_title_from_an_omitted_title(
    api: Api, db: AsyncSession, world: World, batch: bool
) -> None:
    await queue_reviews(world, world.general)
    token_client, _ = await api.token(world.editor)

    async def approve(client: AsyncClient, item: MemoryItem, **edit):
        decision = {"decision": "approve", "review_revision": item.review_revision, **edit}
        if batch:
            return await client.post(
                "/memory/review/decisions",
                json={"decisions": [{"item_id": str(item.id), **decision}]},
            )
        return await client.post(f"/memory/items/{item.id}/review", json=decision)

    clear, keep = [
        await extracted(
            db, "Reviewed text", project_id=uuid.UUID(world.general), level_rank=0, title="Title"
        )
        for _ in range(2)
    ]
    denied = await approve(token_client, clear, title=None)
    if batch:
        [result] = denied.json()["results"]
        assert not result["ok"]
    else:
        assert denied.status_code == 403
        assert denied.json()["code"] == "fact.self_review"

    for item, edit, expected_title in [(clear, {"title": None}, None), (keep, {}, "Title")]:
        response = await approve(world.admin.client, item, **edit)
        assert response.status_code == 200, response.text
        if batch:
            [result] = response.json()["results"]
            assert result["ok"], result["error"]
        published = await get(world.viewer, item.id)
        assert (published["review_status"], published["title"]) == ("approved", expected_title)


@pytest.mark.parametrize(("batch", "field"), [(False, "body"), (True, "title")])
async def test_approval_checks_the_reviewed_text_after_locking(
    db: AsyncSession, world: World, batch: bool, field: str
) -> None:
    await queue_reviews(world, world.general)
    pending = await extracted(
        db, "Reviewed text", project_id=uuid.UUID(world.general), level_rank=0
    )
    item_id = str(pending.id)
    [entry] = await inbox(world.admin)
    revision = entry["item"]["review_revision"]

    async def approve(**fields):
        decision = {"decision": "approve", **fields}
        if batch:
            return await world.admin.client.post(
                "/memory/review/decisions",
                json={"decisions": [{"item_id": item_id, **decision}]},
            )
        return await world.admin.client.post(f"/memory/items/{item_id}/review", json=decision)

    missing = await approve()
    if batch:
        [result] = missing.json()["results"]
        assert not result["ok"]
        assert result["error"] == "A review revision is required to approve a fact."
    else:
        assert missing.status_code == 422
        assert missing.json()["code"] == "fact.revision_required"

    await service.update_item(db, world.editor.principal, pending.id, {field: "Replacement"})
    approval = asyncio.create_task(approve(review_revision=revision, body="Reviewer correction"))
    await wait_until_blocked(approval)
    assert not approval.done()
    await db.commit()
    stale = await approval
    if batch:
        [result] = stale.json()["results"]
        assert not result["ok"]
        assert result["error"] == "The fact changed. Read it again before approving."
    else:
        assert stale.status_code == 409
        assert stale.json()["code"] == "fact.revision_conflict"
    assert await status_of(world.viewer, item_id) == 404
    current = await get(world.admin, item_id)
    assert current[field] == "Replacement"
    assert current["review_revision"] != revision

    accepted = await approve(review_revision=current["review_revision"])
    assert accepted.status_code == 200
    assert (await get(world.viewer, item_id))[field] == "Replacement"


async def test_verifying_needs_an_approved_fact(db: AsyncSession, world: World) -> None:
    await queue_reviews(world, world.general)
    source = await imported(db, world.general, "issue-1", level_rank=0)
    pending = await extracted(db, "Pending", source)
    url = f"/memory/items/{pending.id}"

    early = await world.editor.client.put(f"{url}/verified", json={"verified": True})
    await world.editor.client.post(
        f"{url}/review", json={"decision": "approve", "review_revision": pending.review_revision}
    )
    verified = await world.editor.client.put(f"{url}/verified", json={"verified": True})
    unverified = await world.editor.client.put(f"{url}/verified", json={"verified": False})

    assert early.status_code == 422
    assert verified.json()["verified"] is True
    assert (unverified.json()["verified"], unverified.json()["verified_at"]) == (False, None)


# --- Reports ----------------------------------------------------------------


async def test_report_lands_in_the_review_inbox(world: World) -> None:
    await note(world.editor, world.general, "Untouched", level_rank=0)
    item = await note(world.editor, world.general, "Office address", level_rank=0)
    derived = await fact(
        world.editor, "The office is in Via Roma 1", evidence_ids=[item["id"]], level_rank=0
    )

    reported = await world.viewer.client.post(
        f"/memory/items/{derived['id']}/reports", json={"reason": "outdated", "note": "We moved"}
    )
    await world.viewer.client.post(f"/memory/items/{item['id']}/reports", json={"reason": "wrong"})

    assert reported.status_code == 201
    assert (reported.json()["status"], reported.json()["reporter_id"]) == (
        "open",
        str(world.viewer.id),
    )
    entries = await inbox(world.editor)
    assert [entry["item"]["id"] for entry in entries] == [item["id"], derived["id"]]
    by_fact = entries[1]
    assert [(report["reason"], report["note"]) for report in by_fact["reports"]] == [
        ("outdated", "We moved")
    ]
    assert by_fact["evidence"][0]["title"] == "Office address"
    # A report does not hide the item, and readers do not see the inbox.
    assert await titles(world.viewer, kind="fact") == {"The office is in Via Roma 1"}
    assert await inbox(world.viewer) == []

    report_id = reported.json()["id"]
    resolve = f"/memory/reports/{report_id}/resolve"
    as_viewer = await world.viewer.client.post(resolve, json={"resolution": "resolved"})
    as_outsider = await world.outsider.client.post(resolve, json={"resolution": "resolved"})
    resolved = await world.editor.client.post(resolve, json={"resolution": "resolved"})
    twice = await world.editor.client.post(resolve, json={"resolution": "dismissed"})

    assert (as_viewer.status_code, as_outsider.status_code) == (403, 404)
    assert (resolved.json()["status"], resolved.json()["resolved_by_id"]) == (
        "resolved",
        str(world.editor.id),
    )
    assert twice.status_code == 409
    assert [entry["item"]["id"] for entry in await inbox(world.editor)] == [item["id"]]


async def test_only_what_the_caller_reads_can_be_reported(db: AsyncSession, world: World) -> None:
    hidden = await note(world.owner, world.general, "Hidden", level_rank=30)
    private = await note(world.owner, world.secret, "Private", level_rank=0)
    trashed = await note(world.editor, world.general, "Trashed", level_rank=0)
    await world.editor.client.delete(f"/memory/items/{trashed['id']}")

    for item in (hidden, private, trashed):
        response = await world.viewer.client.post(
            f"/memory/items/{item['id']}/reports", json={"reason": "wrong"}
        )
        assert response.status_code == 404
    missing = await world.viewer.client.post(
        f"/memory/items/{uuid.uuid4()}/reports", json={"reason": "wrong"}
    )
    assert missing.status_code == 404
    assert await inbox(world.owner) == []


# --- Ingest -----------------------------------------------------------------


async def test_ingest_stores_a_source_item_with_the_provenance_of_the_caller(
    api: Api, db: AsyncSession, world: World
) -> None:
    client, token = await api.token(world.editor, workspace_id=world.acme)

    response = await client.post(
        "/ingest",
        json={
            "project_id": world.general,
            "title": "Call with Initech",
            "body": "They want a discount.",
            "external_id": "call-2026-03-01",
            "url": "https://calls.example/1",
            "item_type": "transcript",
            "metadata": {"duration": 1800, "participants": ["ada", "bob"]},
            "client_name": "call-recorder",
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["outcome"] == "created"
    item = response.json()["item"]
    assert (item["kind"], item["source_type"], item["item_type"]) == (
        "source",
        "ingest",
        "transcript",
    )
    assert (item["project_id"], item["level_rank"]) == (world.general, 10)
    assert (item["external_id"], item["url"]) == ("call-2026-03-01", "https://calls.example/1")
    assert item["metadata"] == {"duration": 1800, "participants": ["ada", "bob"]}
    assert item["provenance"] == {
        "user_id": str(world.editor.id),
        "token_id": token["id"],
        "client_name": "call-recorder",
    }
    assert item["connection_id"] is None
    assert (await get(world.editor, item["id"]))["body"] == "They want a discount."


async def test_ingest_with_an_external_id_is_idempotent(db: AsyncSession, world: World) -> None:
    payload = {"project_id": world.general, "title": "Doc", "body": "v1", "external_id": "doc-1"}
    post = world.editor.client.post

    first = await post("/ingest", json=payload)
    repeat = await post("/ingest", json=payload)
    changed = await post("/ingest", json={**payload, "body": "v2", "level_rank": 0})

    assert (first.status_code, repeat.status_code, changed.status_code) == (201, 200, 200)
    assert [response.json()["outcome"] for response in (first, repeat, changed)] == [
        "created",
        "unchanged",
        "updated",
    ]
    assert first.json()["item"]["id"] == repeat.json()["item"]["id"] == changed.json()["item"]["id"]
    # The repeat changed the text; it did not lower the level.
    assert changed.json()["item"]["level_rank"] == 10
    assert await titles(world.editor) == {"Doc"}
    assert (await get(world.editor, first.json()["item"]["id"]))["body"] == "v2"

    # Without an external id every call is a new item.
    anonymous = {"project_id": world.general, "title": "Loose", "body": "same"}
    assert (await post("/ingest", json=anonymous)).status_code == 201
    assert (await post("/ingest", json=anonymous)).status_code == 201
    assert await db.scalar(
        select(MemoryItem.id).where(MemoryItem.title == "Loose").limit(1).offset(1)
    )


async def test_ingest_external_ids_belong_to_a_writer_and_a_project(api: Api, world: World) -> None:
    payload = {"project_id": world.general, "title": "Mine", "body": "B", "external_id": "x-1"}
    await world.owner.client.post("/ingest", json={**payload, "level_rank": 30, "title": "Owner's"})

    # The editor cannot learn or overwrite what the owner stored under the same id.
    by_editor = await world.editor.client.post("/ingest", json=payload)
    in_secret = await world.owner.client.post(
        "/ingest", json={**payload, "project_id": world.secret}
    )

    assert (by_editor.status_code, by_editor.json()["outcome"]) == (201, "created")
    assert (in_secret.status_code, in_secret.json()["outcome"]) == (201, "created")
    assert await titles(world.owner) == {"Owner's", "Mine"}

    # The owner's own token, capped below the item, cannot rewrite it either.
    capped, _ = await api.token(world.owner, max_level_rank=10)
    blocked = await capped.post("/ingest", json={**payload, "body": "overwritten"})
    assert blocked.status_code == 409
    assert "Owner's" not in blocked.text
    assert await titles(world.owner, project_id=world.general) == {"Owner's", "Mine"}


async def test_ingest_requires_the_editor_role_in_the_project(api: Api, world: World) -> None:
    payload = {"title": "T", "body": "B"}
    viewer_token, _ = await api.token(world.viewer)

    cases = [
        (world.viewer.client, world.general, 403),
        (viewer_token, world.general, 403),
        (world.editor.client, world.secret, 404),
        (world.outsider.client, world.general, 404),
        # Acme's editor is only a viewer in Other.
        (world.editor.client, world.other_general, 403),
        (world.editor.client, str(uuid.uuid4()), 404),
    ]
    for client, project_id, expected in cases:
        response = await client.post("/ingest", json={**payload, "project_id": project_id})
        assert response.status_code == expected, (project_id, response.text)
    assert await titles(world.owner) == set()


async def test_ingest_validates_its_payload(world: World) -> None:
    base = {"project_id": world.general, "title": "T", "body": "B"}
    invalid = [
        {**base, "title": ""},
        {**base, "body": ""},
        {**base, "item_type": "Not Snake"},
        {**base, "level_rank": 15},
        {**base, "external_id": ""},
        {**base, "body": "x" * 1_000_001},
        {"title": "T", "body": "B"},
    ]
    for payload in invalid:
        response = await world.editor.client.post("/ingest", json=payload)
        assert response.status_code == 422, payload.keys()


async def test_ingest_batch_stores_everything_or_nothing(world: World) -> None:
    def items(*titles_: str, **fields) -> list[dict]:
        return [
            {
                "project_id": world.general,
                "title": title,
                "body": "B",
                "external_id": title,
                **fields,
            }
            for title in titles_
        ]

    post = world.editor.client.post

    stored = await post("/ingest/batch", json={"items": items("A", "B"), "client_name": "sync"})
    assert stored.status_code == 200, stored.text
    assert [result["outcome"] for result in stored.json()["results"]] == ["created", "created"]
    assert {result["item"]["provenance"]["client_name"] for result in stored.json()["results"]} == {
        "sync"
    }

    again = await post("/ingest/batch", json={"items": items("A", "B", "C")})
    assert [result["outcome"] for result in again.json()["results"]] == [
        "unchanged",
        "unchanged",
        "created",
    ]

    # One item the caller may not write refuses the whole batch.
    forbidden = items("D") + items("E", project_id=world.secret) + items("F")
    refused = await post("/ingest/batch", json={"items": forbidden})
    assert refused.status_code == 404
    assert refused.json()["detail"].startswith("Item 1:")
    too_high = await post("/ingest/batch", json={"items": items("G") + items("H", level_rank=20)})
    assert too_high.status_code == 403
    assert await titles(world.editor) == {"A", "B", "C"}

    assert (await post("/ingest/batch", json={"items": []})).status_code == 422
    assert (await post("/ingest/batch", json={"items": items("X") * 101})).status_code == 422
    assert (await post("/ingest/batch", json={"items": items("X") * 100})).status_code == 200
