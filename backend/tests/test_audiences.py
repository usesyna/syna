"""Private audiences: the primitive, the predicate of ``syna.permissions`` and the memory.

The fixture is a direct conversation between Acme's editor and viewer, mirrored
into the General project at level 0. Acme's owner (who is also the instance
admin) and its admin are not part of it.
"""

import uuid
from dataclasses import dataclass, replace

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import Column, Integer, MetaData, Table, Uuid, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.audiences import service as audiences
from syna.audiences.models import AudienceMember
from syna.memory import access, service
from syna.memory.access import ReferenceState
from syna.memory.content import SourceItem
from syna.memory.errors import ItemNotFound, RuleViolation
from syna.memory.models import FactOrigin, MemoryItem

from .conftest import Actor, Api, World


@dataclass
class Conversation:
    """Stands for the messaging domain: a conversation with an audience, mirrored into memory."""

    db: AsyncSession
    project_id: uuid.UUID
    audience_id: uuid.UUID | None
    id: uuid.UUID

    async def message(self, external_id: str, *, level_rank: int = 0, **fields) -> MemoryItem:
        result = await service.upsert_source_item(
            self.db,
            connection_id=self.id,
            project_id=self.project_id,
            level_rank=level_rank,
            source_type="message",
            audience_id=self.audience_id,
            item=SourceItem(
                external_id=external_id, **{"type": "message", "title": external_id, **fields}
            ),
        )
        await self.db.commit()
        return result.item


async def conversation(
    db: AsyncSession, workspace_id: str, project_id: str, *members: Actor
) -> Conversation:
    audience = await audiences.create_audience(
        db, uuid.UUID(workspace_id), [member.id for member in members]
    )
    await db.commit()
    return Conversation(db, uuid.UUID(project_id), audience.id, uuid.uuid4())


def channel(db: AsyncSession, project_id: str) -> Conversation:
    """A public channel: no audience."""
    return Conversation(db, uuid.UUID(project_id), None, uuid.uuid4())


@pytest.fixture
async def dm(db: AsyncSession, world: World) -> Conversation:
    return await conversation(db, world.acme, world.general, world.editor, world.viewer)


async def titles(actor: Actor | AsyncClient, **params) -> set[str]:
    client = actor.client if isinstance(actor, Actor) else actor
    response = await client.get("/memory/items", params=params)
    assert response.status_code == 200, response.text
    return {item["title"] or item["excerpt"] for item in response.json()["items"]}


async def status_of(actor: Actor | AsyncClient, item_id: uuid.UUID | str) -> int:
    client = actor.client if isinstance(actor, Actor) else actor
    return (await client.get(f"/memory/items/{item_id}")).status_code


async def extracted(db: AsyncSession, body: str, *evidence: MemoryItem) -> MemoryItem:
    fact = await service.create_fact(
        db, None, body=body, evidence_ids=[item.id for item in evidence], origin=FactOrigin.AUTO
    )
    await db.commit()
    return fact


async def audience_of(db: AsyncSession, item_id: uuid.UUID) -> uuid.UUID | None:
    return await db.scalar(select(MemoryItem.audience_id).where(MemoryItem.id == item_id))


def is_placeholder(entry: dict) -> bool:
    return entry["state"] == "restricted" and all(
        value is None for key, value in entry.items() if key != "state"
    )


# --- The primitive ----------------------------------------------------------


async def test_audience_members_are_set_added_and_removed(
    api: Api, db: AsyncSession, world: World
) -> None:
    audience = await audiences.create_audience(db, uuid.UUID(world.acme), [world.editor.id])
    assert await audiences.list_audience_members(db, audience.id) == {world.editor.id}

    await audiences.add_audience_members(db, audience.id, [world.viewer.id, world.editor.id])
    assert await audiences.list_audience_members(db, audience.id) == {
        world.editor.id,
        world.viewer.id,
    }

    await audiences.remove_audience_members(db, audience.id, [world.editor.id, world.admin.id])
    assert await audiences.list_audience_members(db, audience.id) == {world.viewer.id}

    await audiences.set_audience_members(db, audience.id, [world.admin.id, world.owner.id])
    assert await audiences.list_audience_members(db, audience.id) == {
        world.admin.id,
        world.owner.id,
    }
    await db.commit()

    # Who is in a private audience is an access change: it is in the audit log.
    events = await api.audit(world.owner, world.acme)
    changes = [e["metadata"] for e in events if e["action"] == "audience.change_members"]
    assert changes[0] == {
        "added": sorted([str(world.admin.id), str(world.owner.id)]),
        "removed": [str(world.viewer.id)],
    }
    assert [e["target_id"] for e in events if e["action"] == "audience.create"] == [
        str(audience.id)
    ]


async def test_only_members_of_the_workspace_can_be_in_an_audience(
    db: AsyncSession, world: World
) -> None:
    acme = uuid.UUID(world.acme)

    with pytest.raises(HTTPException) as refused:
        await audiences.create_audience(db, acme, [world.editor.id, world.outsider.id])
    assert refused.value.status_code == 422
    await db.rollback()

    audience = await audiences.create_audience(db, acme, [world.editor.id])
    with pytest.raises(HTTPException) as refused:
        await audiences.add_audience_members(db, audience.id, [world.outsider.id])
    assert refused.value.status_code == 422
    with pytest.raises(HTTPException) as missing:
        await audiences.set_audience_members(db, uuid.uuid4(), [world.editor.id])
    assert missing.value.status_code == 404
    # The database holds the same line.
    db.add(AudienceMember(workspace_id=acme, audience_id=audience.id, user_id=world.outsider.id))
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


async def test_leaving_the_workspace_leaves_its_audiences(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    await dm.message("hello")

    response = await world.owner.client.delete(
        f"/workspaces/{world.acme}/members/{world.viewer.id}"
    )

    assert response.status_code == 204
    assert await audiences.list_audience_members(db, dm.audience_id) == {world.editor.id}


async def test_audience_cannot_be_deleted_from_under_its_content(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    message = await dm.message("hello")

    with pytest.raises(HTTPException) as refused:
        await audiences.delete_audience(db, dm.audience_id)
    assert refused.value.status_code == 409
    assert await audience_of(db, message.id) == dm.audience_id
    assert await titles(world.owner) == set()

    await service.purge_item(db, message.id)
    await audiences.delete_audience(db, dm.audience_id)
    await db.commit()
    assert await audiences.list_audience_members(db, dm.audience_id) == set()
    with pytest.raises(HTTPException) as missing:
        await audiences.delete_audience(db, dm.audience_id)
    assert missing.value.status_code == 404


async def test_item_cannot_carry_an_audience_of_another_workspace(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    elsewhere = Conversation(db, uuid.UUID(world.other_general), dm.audience_id, uuid.uuid4())

    with pytest.raises(IntegrityError):
        await elsewhere.message("hello")
    await db.rollback()


# --- The predicate ----------------------------------------------------------

rows = Table(
    "audience_test_rows",
    MetaData(),
    Column("project_id", Uuid),
    Column("level_rank", Integer),
    Column("audience_id", Uuid),
)


async def test_predicate_restricts_any_content_table_with_an_audience(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    other = await audiences.create_audience(db, uuid.UUID(world.acme), [world.admin.id])
    await db.execute(
        text(
            "CREATE TEMP TABLE audience_test_rows "
            "(project_id uuid, level_rank int, audience_id uuid) ON COMMIT DROP"
        )
    )
    await db.execute(
        rows.insert(),
        [
            {"project_id": uuid.UUID(world.general), "level_rank": 0, "audience_id": audience}
            for audience in (None, dm.audience_id, other.id)
        ],
    )

    async def visible(principal: permissions.Principal, *, with_audience: bool = True) -> set:
        scope = permissions.access_scope_cte(principal)
        condition = permissions.content_visible(
            principal,
            scope,
            rows.c.project_id,
            rows.c.level_rank,
            audience_id=rows.c.audience_id if with_audience else None,
        )
        return set(await db.scalars(select(rows.c.audience_id).join(scope, condition)))

    assert await visible(world.editor.principal) == {None, dm.audience_id}
    assert await visible(world.admin.principal) == {None, other.id}
    assert await visible(world.owner.principal) == {None}
    assert await visible(world.outsider.principal) == set()
    # A token needs the option; a session does not.
    token = replace(world.editor.principal, token_id=uuid.uuid4())
    assert await visible(token) == {None}
    assert await visible(replace(token, include_conversations=True)) == {None, dm.audience_id}
    # The option gives a token nothing its owner does not have.
    owner_token = replace(world.owner.principal, token_id=uuid.uuid4(), include_conversations=True)
    assert await visible(owner_token) == {None}
    # Without the column the check is the one it always was.
    assert await visible(world.owner.principal, with_audience=False) == {
        None,
        dm.audience_id,
        other.id,
    }
    # The predicate also composes on its own.
    alone = select(rows.c.audience_id).where(
        permissions.audience_visible(world.viewer.principal, rows.c.audience_id)
    )
    assert set(await db.scalars(alone)) == {None, dm.audience_id}
    await db.rollback()


# --- Memory: who reads a private item ---------------------------------------


async def test_private_item_is_read_only_by_the_members_of_its_audience(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    private = await dm.message("Salary talk", body="I got an offer from Initech")
    await channel(db, world.general).message("Lunch at noon")

    for member in (world.editor, world.viewer):
        assert await titles(member) == {"Salary talk", "Lunch at noon"}
        assert await status_of(member, private.id) == 200
    listed = await world.viewer.client.get("/memory/items", params={"source_type": "message"})
    by_title = {item["title"]: item["audience_id"] for item in listed.json()["items"]}
    assert by_title == {"Salary talk": str(dm.audience_id), "Lunch at noon": None}

    # Not the workspace owner (also the instance admin), not the admin, not a stranger.
    for other in (world.owner, world.admin, world.outsider):
        assert "Salary talk" not in await titles(other)
        assert await titles(other, project_id=world.general) <= {"Lunch at noon"}
        assert await status_of(other, private.id) == 404
    assert await titles(world.owner) == {"Lunch at noon"}
    assert await titles(world.owner, source_type="message", item_type="message") == {
        "Lunch at noon"
    }


async def test_instance_admin_gets_nothing_from_the_role(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    private = await dm.message("Salary talk")
    promoted = await world.owner.client.patch(
        f"/instance/users/{world.admin.id}", json={"is_instance_admin": True}
    )
    assert promoted.status_code == 200, promoted.text

    assert await permissions.is_instance_admin(db, world.admin.principal)
    assert await titles(world.admin) == set()
    assert await status_of(world.admin, private.id) == 404


async def test_audience_does_not_replace_the_level_and_project_checks(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    above = await dm.message("Above the viewer", level_rank=10)
    in_secret = await conversation(db, world.acme, world.secret, world.editor, world.admin)
    hidden = await in_secret.message("In a project the editor is not in")

    assert await status_of(world.editor, above.id) == 200
    assert await status_of(world.viewer, above.id) == 404
    assert await status_of(world.editor, hidden.id) == 404
    assert await status_of(world.admin, hidden.id) == 200
    # A suspended member reads nothing, audience or not.
    await world.admin.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
    )
    assert await status_of(world.editor, above.id) == 404


async def test_changing_the_members_changes_who_reads_at_once(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    private = await dm.message("Salary talk")

    await audiences.set_audience_members(db, dm.audience_id, [world.admin.id, world.editor.id])
    await db.commit()

    assert await status_of(world.admin, private.id) == 200
    assert await status_of(world.viewer, private.id) == 404
    assert await status_of(world.editor, private.id) == 200


async def test_token_reads_conversations_only_with_the_option(
    api: Api, db: AsyncSession, world: World, dm: Conversation
) -> None:
    private = await dm.message("Salary talk")
    await channel(db, world.general).message("Lunch at noon")
    plain, created = await api.token(world.editor)
    opted, opted_in = await api.token(world.editor, include_conversations=True)
    read_only, _ = await api.token(world.viewer, read_only=True, include_conversations=True)
    outsider, _ = await api.token(world.owner, include_conversations=True)

    assert (created["include_conversations"], opted_in["include_conversations"]) == (False, True)
    assert await titles(plain) == {"Lunch at noon"}
    assert await status_of(plain, private.id) == 404
    assert await titles(opted) == {"Salary talk", "Lunch at noon"}
    assert await status_of(opted, private.id) == 200
    assert await titles(read_only) == {"Salary talk", "Lunch at noon"}
    # The option opens the conversations of the owner of the token, not everybody's.
    assert await titles(outsider) == {"Lunch at noon"}
    # Without it the token cannot touch the item either.
    assert (await plain.delete(f"/memory/items/{private.id}")).status_code == 404
    cited = await plain.post(
        "/memory/items", json={"kind": "fact", "body": "F", "evidence_ids": [str(private.id)]}
    )
    assert cited.status_code == 404
    listed = (await world.editor.client.get("/auth/tokens")).json()
    assert sorted(token["include_conversations"] for token in listed) == [False, True]


async def test_limited_tokens_keep_private_channels_and_lose_direct_conversations(
    api: Api, db: AsyncSession, world: World, dm: Conversation
) -> None:
    """``dm`` stands for a private channel of General here; the direct conversation is
    kept in the same project, at the same level."""
    people = await audiences.create_audience(
        db, uuid.UUID(world.acme), [world.editor.id, world.viewer.id], direct=True
    )
    direct = Conversation(db, uuid.UUID(world.general), people.id, uuid.uuid4())
    await dm.message("In the channel", level_rank=10)
    between = await direct.message("Between us", level_rank=10)

    async def token(**limits) -> AsyncClient:
        client, _ = await api.token(world.editor, include_conversations=True, **limits)
        return client

    everything = {"In the channel", "Between us"}
    assert await titles(world.editor) == everything
    assert await titles(await token()) == everything
    # A workspace is not a limit on what is read inside it.
    assert await titles(await token(workspace_id=world.acme)) == everything
    # The channel follows its project and its level; the direct conversation has neither.
    assert await titles(await token(project_ids=[world.general])) == {"In the channel"}
    assert await titles(await token(max_level_rank=10)) == {"In the channel"}
    assert await titles(await token(max_level_rank=0)) == set()
    assert await status_of(await token(max_level_rank=30), between.id) == 404


async def test_those_outside_the_audience_cannot_change_a_private_item(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    private = await dm.message("Salary talk")
    url = f"/memory/items/{private.id}"

    for outsider in (world.owner, world.admin):
        client = outsider.client
        refused = [
            client.patch(url, json={"title": "X"}),
            client.delete(url),
            client.put(f"{url}/level", json={"level_rank": 10}),
            client.get(f"{url}/level-change", params={"level_rank": 10}),
            client.post(f"{url}/reports", json={"reason": "wrong"}),
            client.post(f"{url}/review", json={"decision": "reject"}),
            client.post(f"{url}/restore"),
        ]
        for request in refused:
            assert (await request).status_code == 404
    assert (
        await world.viewer.client.post(f"{url}/reports", json={"reason": "wrong"})
    ).status_code == 201
    # The report waits for an editor who is in the conversation.
    assert (await world.admin.client.get("/memory/review")).json()["items"] == []
    [entry] = (await world.editor.client.get("/memory/review")).json()["items"]
    assert entry["item"]["id"] == str(private.id)
    assert (await world.editor.client.delete(url)).status_code == 204
    assert (await world.admin.client.get("/memory/trash")).json()["items"] == []
    assert len((await world.editor.client.get("/memory/trash")).json()["items"]) == 1


async def test_audience_is_not_settable_through_the_api(world: World, dm: Conversation) -> None:
    private = await dm.message("Salary talk")
    audience = str(dm.audience_id)
    base = {"project_id": world.general, "title": "T", "body": "B"}
    editor = world.editor.client

    refused = [
        editor.post("/memory/items", json={**base, "audience_id": audience}),
        editor.post("/ingest", json={**base, "audience_id": audience}),
        editor.post("/ingest/batch", json={"items": [{**base, "audience_id": audience}]}),
        editor.patch(f"/memory/items/{private.id}", json={"audience_id": None}),
        editor.put(
            f"/memory/items/{private.id}/level", json={"level_rank": 0, "audience_id": None}
        ),
    ]
    for request in refused:
        assert (await request).status_code == 422
    assert (await editor.post("/ingest", json=base)).json()["item"]["audience_id"] is None
    assert await status_of(world.owner, private.id) == 404


# --- Memory: placeholders ---------------------------------------------------


async def test_private_parent_of_a_public_reply_is_a_placeholder(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    await dm.message("Salary talk", body="I got an offer from Initech")
    public = replace(dm, audience_id=None)
    reply = await public.message("Public reply", parent_external_id="Salary talk")

    response = await world.owner.client.get(f"/memory/items/{reply.id}")

    assert is_placeholder(response.json()["parent"])
    assert "Salary" not in response.text
    assert "Initech" not in response.text
    member = (await world.viewer.client.get(f"/memory/items/{reply.id}")).json()
    assert member["parent"]["title"] == "Salary talk"


async def test_private_facts_of_a_public_item_collapse_into_one_placeholder(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    private = await dm.message("Salary talk", body="I got an offer from Initech")
    public = await channel(db, world.general).message("Team page")
    for body in ("Ada considers leaving", "Initech pays more"):
        await extracted(db, body, public, private)

    response = await world.owner.client.get(f"/memory/items/{public.id}")

    [placeholder] = response.json()["facts"]
    assert is_placeholder(placeholder)
    assert "Ada" not in response.text
    assert "Initech" not in response.text
    assert await titles(world.owner, kind="fact") == set()
    member = (await world.viewer.client.get(f"/memory/items/{public.id}")).json()
    assert {fact["excerpt"] for fact in member["facts"]} == {
        "Ada considers leaving",
        "Initech pays more",
    }


async def test_references_to_private_items_are_restricted(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    private = await dm.message("Salary talk")

    for outsider in (world.owner, world.admin, world.outsider):
        references = await access.resolve_references(db, outsider.principal, [private.id])
        assert references == {private.id: access.RESTRICTED}
    token = replace(world.editor.principal, token_id=uuid.uuid4())
    assert (await access.resolve_references(db, token, [private.id]))[
        private.id
    ].state is ReferenceState.RESTRICTED
    member = await access.resolve_references(db, world.viewer.principal, [private.id])
    assert member[private.id].state is ReferenceState.AVAILABLE


async def test_evidence_hidden_by_its_audience_is_a_placeholder(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    public = channel(db, world.general)
    evidence = await public.message("Becomes private", body="Initech offer")
    other = await public.message("Stays public")
    fact = await extracted(db, "Derived while public", evidence, other)
    # Reading never trusts the write side: evidence restricted behind the back of
    # the service is still hidden from those outside its audience.
    await db.execute(
        update(MemoryItem).where(MemoryItem.id == evidence.id).values(audience_id=dm.audience_id)
    )
    await db.commit()

    response = await world.owner.client.get(f"/memory/items/{fact.id}")

    evidence_out = response.json()["evidence"]
    assert [entry["state"] for entry in evidence_out] == ["available", "restricted"]
    assert is_placeholder(evidence_out[1])
    assert "Initech" not in response.text
    assert "Becomes private" not in response.text
    member = (await world.viewer.client.get(f"/memory/items/{fact.id}")).json()
    assert {entry["title"] for entry in member["evidence"]} == {"Becomes private", "Stays public"}


async def test_pending_private_fact_is_reviewed_only_inside_its_audience(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    await world.owner.client.patch(f"/projects/{world.general}", json={"fact_review_mode": "queue"})
    private = await dm.message("Salary talk")
    pending = await extracted(db, "Ada considers leaving", private)

    assert (await world.owner.client.get("/memory/review")).json()["items"] == []
    assert await titles(world.admin, review_status="pending") == set()
    review = await world.admin.client.post(
        f"/memory/items/{pending.id}/review", json={"decision": "approve"}
    )
    assert review.status_code == 404
    [entry] = (await world.editor.client.get("/memory/review")).json()["items"]
    assert entry["item"]["audience_id"] == str(dm.audience_id)
    assert entry["evidence"][0]["title"] == "Salary talk"


# --- Memory: derived content inherits the audience --------------------------


async def test_fact_takes_the_audience_of_its_evidence(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    private = await dm.message("Salary talk")
    also_private = await dm.message("More salary talk")
    public = await channel(db, world.general).message("Team page")

    from_private = await extracted(db, "From one conversation", private, also_private)
    mixed = await extracted(db, "Private and public", public, private)
    from_public = await extracted(db, "From public", public)

    assert from_private.audience_id == dm.audience_id
    # Mixing never produces something less restricted than its most private input.
    assert mixed.audience_id == dm.audience_id
    assert from_public.audience_id is None
    assert await titles(world.viewer, kind="fact") == {
        "From one conversation",
        "Private and public",
        "From public",
    }
    assert await titles(world.owner, kind="fact") == {"From public"}


async def test_evidence_of_two_audiences_is_refused(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    other = await conversation(db, world.acme, world.general, world.editor, world.admin)
    one = await dm.message("In the first conversation")
    two = await other.message("In the second conversation")

    with pytest.raises(RuleViolation, match="one audience"):
        await extracted(db, "Across conversations", one, two)
    # The editor is in both and still cannot merge them.
    response = await world.editor.client.post(
        "/memory/items",
        json={"kind": "fact", "body": "F", "evidence_ids": [str(one.id), str(two.id)]},
    )
    assert response.status_code == 422
    assert "one audience" in response.json()["detail"]
    assert await titles(world.editor, kind="fact") == set()


async def test_manual_fact_on_private_evidence_stays_private(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    private = await dm.message("Salary talk")
    payload = {"kind": "fact", "body": "Ada got an offer", "evidence_ids": [str(private.id)]}

    by_member = await world.editor.client.post("/memory/items", json=payload)
    by_owner = await world.owner.client.post("/memory/items", json=payload)

    assert by_member.status_code == 201
    assert by_member.json()["audience_id"] == str(dm.audience_id)
    # Evidence the author cannot read does not exist for them.
    assert by_owner.status_code == 404
    assert await status_of(world.owner, by_member.json()["id"]) == 404
    assert await status_of(world.viewer, by_member.json()["id"]) == 200
    with pytest.raises(ItemNotFound):
        await service.create_fact(db, world.admin.principal, body="F", evidence_ids=[private.id])


async def test_import_never_opens_or_moves_a_private_item(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    private = await dm.message("Salary talk", body="v1")
    other = await audiences.create_audience(db, uuid.UUID(world.acme), [world.owner.id])
    await db.commit()

    for audience_id in (None, other.id):
        await replace(dm, audience_id=audience_id).message("Salary talk", body=f"{audience_id}")

    assert await audience_of(db, private.id) == dm.audience_id
    assert await status_of(world.owner, private.id) == 404


async def test_set_audience_moves_items_and_their_facts(
    api: Api, db: AsyncSession, world: World, dm: Conversation
) -> None:
    public = channel(db, world.general)
    one = await public.message("One")
    two = await public.message("Two")
    fact = await extracted(db, "From both", one, two)
    # A refused change rolls back and expires the loaded rows: keep their ids.
    one_id, two_id, fact_id = one.id, two.id, fact.id
    assert await titles(world.owner) == {"One", "Two", "From both"}

    # The channel becomes private.
    changed = await service.set_audience(db, [one_id, two_id], dm.audience_id)
    await db.commit()

    assert changed == 3
    assert await audience_of(db, fact_id) == dm.audience_id
    assert await titles(world.owner) == set()
    assert await titles(world.viewer) == {"One", "Two", "From both"}

    # Opening only one of them keeps the fact with its most private evidence.
    assert await service.set_audience(db, [one_id], None) == 1
    await db.commit()
    assert await audience_of(db, fact_id) == dm.audience_id
    assert await titles(world.owner) == {"One"}

    # Two audiences behind one fact are refused, and a fact has no audience of its own.
    other = await audiences.create_audience(db, uuid.UUID(world.acme), [world.owner.id])
    with pytest.raises(RuleViolation, match="different audiences"):
        await service.set_audience(db, [one_id], other.id)
    await db.rollback()
    with pytest.raises(RuleViolation, match="audience of its evidence"):
        await service.set_audience(db, [fact_id], None)
    await db.rollback()

    assert await service.set_audience(db, [two_id], None) == 2
    await db.commit()
    assert await titles(world.owner) == {"One", "Two", "From both"}
    # Opening a private item widens its audience: every change is in the audit log.
    events = await api.audit(world.owner, world.acme, action="memory_item.change_audience")
    assert len(events) == 6
    opened = events[0]["metadata"]
    assert (opened["from"], opened["to"]) == (str(dm.audience_id), None)


async def test_level_change_counts_only_the_members_of_the_audience(
    db: AsyncSession, world: World, dm: Conversation
) -> None:
    private = await dm.message("Salary talk", level_rank=10)

    preview = await world.editor.client.get(
        f"/memory/items/{private.id}/level-change", params={"level_rank": 0}
    )

    # Of the four people who read level 0 in General, two are in the conversation.
    assert preview.json() == {
        "from_level_rank": 10,
        "to_level_rank": 0,
        "before": 1,
        "after": 2,
        "gained": 1,
    }
