"""Text written from other projects is read only by who reads what it was written from, also
when it is a person whose access changes and not the content."""

import asyncio
import contextlib
import json
import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences import service as audiences
from syna.databases import handover, row_access
from syna.db import SessionLocal
from syna.memory import service as memory
from syna.memory.models import MemoryItem
from syna.messaging.models import Message
from syna.pages import dependencies
from syna.pages.models import ContentDependency, Page, PageKind
from syna.workspaces import access
from syna.workspaces.models import WorkspaceMember

from .automation_support import FakeModel, create_rule, install_model, only_defaults, run_due
from .conftest import PASSWORD, Actor, Api, World, wait_until_blocked
from .database_support import add_property, create_database, create_row, get_row, update_row
from .mcp_support import call, connect
from .messaging import add_member, create_channel, history, open_direct, post
from .search_support import note, search
from .test_automations_database_rows import rule_for
from .test_automations_living import INSTRUCTION, add_block, content
from .test_guests import invite_guest
from .test_invited_people import invite, withdraw
from .test_mcp import token as mcp_token
from .test_pages import create

WRITTEN = "on track"


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    return install_model(monkeypatch)


@dataclass
class Place:
    """Alpha and Beta are open; a page of Alpha holds text a rule wrote from both."""

    api: Api
    world: World
    alpha: str
    beta: str
    page: dict
    source: MemoryItem

    async def change(self, actor: Actor, *, expected: int = 200, **fields) -> None:
        response = await self.world.owner.client.patch(
            f"/workspaces/{self.world.acme}/members/{actor.id}", json=fields
        )
        assert response.status_code == expected, response.text

    async def limit(self, actor: Actor, *projects: str, **fields) -> None:
        await self.change(
            actor,
            all_projects=False,
            projects=[{"project_id": project, "role": None} for project in projects],
            **fields,
        )

    async def add(self, actor: Actor, project: str) -> None:
        response = await self.world.owner.client.post(
            f"/projects/{project}/members", json={"user_id": str(actor.id)}
        )
        assert response.status_code == 201, response.text

    async def account(self, actor: Actor, **fields) -> None:
        response = await self.world.owner.client.patch(f"/instance/users/{actor.id}", json=fields)
        assert response.status_code == 200, response.text

    async def sign_in(self, actor: Actor) -> None:
        response = await actor.client.post(
            "/auth/login", json={"email": actor.email, "password": PASSWORD}
        )
        assert response.status_code == 200, response.text

    async def written(self, reader: Actor | None = None) -> bool:
        return WRITTEN in json.dumps(await content(reader or self.world.owner, self.page))

    async def reads(self, actor: Actor) -> tuple[bool, bool, bool]:
        """Whether the person reads the source, the text in its page and what search shows."""
        source = await actor.client.get(f"/memory/items/{self.source.id}")
        hits = (await search(actor.client, "track"))["hits"]
        return source.status_code == 200, await self.written(actor), bool(hits)


async def _place(
    api: Api, world: World, db: AsyncSession, *, level_rank: int = 0, block: bool = True
) -> Place:
    await only_defaults(world.acme)
    alpha = (await api.create_project(world.owner, world.acme, "Alpha", default_level_rank=0))["id"]
    beta = (await api.create_project(world.owner, world.acme, "Beta", default_level_rank=0))["id"]
    page = await create(world.owner, alpha, "Risks", level_rank=level_rank)
    await note(db, world.owner, alpha, "Contract", f"{INSTRUCTION}: contract", level_rank=0)
    source = await note(db, world.owner, beta, "Supplier", f"{INSTRUCTION}: supplier", level_rank=0)
    place = Place(api, world, alpha, beta, page, source)
    if block:
        await add_block(world.owner, page)
        await run_due()
        assert await place.written()
    return place


@pytest.fixture
async def place(api: Api, world: World, model: FakeModel, db: AsyncSession) -> Place:
    return await _place(api, world, db)


# --- Every way of gaining access ---------------------------------------------


async def test_an_invitation_to_the_project_alone(place: Place) -> None:
    created = await place.world.owner.client.post(
        f"/workspaces/{place.world.acme}/invites",
        json={
            "email": "few@example.com",
            "role": "viewer",
            "clearance_rank": 10,
            "all_projects": False,
            "projects": [{"project_id": place.alpha}],
        },
    )
    assert created.status_code == 201, created.text
    assert await place.written()
    client = place.api.client()
    accepted = await client.post(
        f"/auth/invites/{created.json()['token']}/accept",
        json={"name": "Few", "password": PASSWORD},
    )
    assert accepted.status_code == 200, accepted.text
    few = Actor(client, uuid.UUID(accepted.json()["user"]["id"]), "few@example.com")
    assert await place.reads(few) == (False, False, False)


async def test_a_limited_person_added_to_the_project(place: Place) -> None:
    editor = place.world.editor
    await place.limit(editor, place.world.general)
    # They read nothing of Alpha: its text stays for the others.
    assert await place.written()
    await place.add(editor, place.alpha)
    assert await place.reads(editor) == (False, False, False)


async def test_a_person_limited_to_the_project(place: Place) -> None:
    await place.limit(place.world.editor, place.alpha)
    assert await place.reads(place.world.editor) == (False, False, False)


async def test_a_limited_person_taken_out_of_the_other_project(place: Place) -> None:
    editor = place.world.editor
    await place.limit(editor, place.alpha, place.beta)
    assert await place.reads(editor) == (True, True, True)
    response = await place.world.owner.client.delete(f"/projects/{place.beta}/members/{editor.id}")
    assert response.status_code == 204, response.text
    assert await place.reads(editor) == (False, False, False)


async def test_a_clearance_raised_to_the_level_of_the_page(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    place = await _place(api, world, db, level_rank=20)
    await place.limit(world.editor, place.alpha)
    assert await place.written()
    await place.change(world.editor, clearance_rank=20)
    assert await place.reads(world.editor) == (False, False, False)


async def test_an_admin_with_limits_made_an_editor(place: Place) -> None:
    admin = place.world.admin
    # Admins reach every project: the limit waits for the day they are not one.
    await place.limit(admin, place.alpha)
    assert await place.reads(admin) == (True, True, True)
    await place.change(admin, role="editor")
    assert await place.reads(admin) == (False, False, False)


async def test_a_suspended_person_reactivated(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"status": "suspended"}
    )
    place = await _place(api, world, db)
    await place.limit(world.editor, place.alpha)
    assert await place.written()
    await place.change(world.editor, status="active")
    assert await place.reads(world.editor) == (False, False, False)


async def test_a_deactivated_account_reactivated(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    await world.owner.client.patch(f"/instance/users/{world.editor.id}", json={"is_active": False})
    place = await _place(api, world, db)
    await place.limit(world.editor, place.alpha)
    assert await place.written()
    await place.account(world.editor, is_active=True)
    await place.sign_in(world.editor)
    assert await place.reads(world.editor) == (False, False, False)


async def test_a_guest_made_a_member_reads_the_sources_too(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    """The conversion opens every open project, so the text and its sources come together."""
    channel = await create_channel(world.owner, world.general, "partners", level_rank=0)
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    place = await _place(api, world, db)
    done = await world.owner.client.post(
        f"/workspaces/{world.acme}/guests/{guest.id}/conversion",
        json={"role": "viewer", "clearance_rank": 0, "confirm": True},
    )
    assert done.status_code == 200, done.text
    assert await place.reads(guest) == (True, True, True)


async def test_a_guest_given_the_page_never_sees_what_a_rule_wrote(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    channel = await create_channel(world.owner, world.general, "partners", level_rank=0)
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    place = await _place(api, world, db)
    shared = await world.owner.client.put(
        f"/pages/{place.page['id']}/grants/{guest.id}", json={"access": "read"}
    )
    assert shared.is_success, shared.text
    [grant] = (await guest.client.get("/shared-pages")).json()
    shown = await guest.client.get(f"/shared-pages/{grant['id']}")
    assert shown.status_code == 200, shown.text
    assert WRITTEN not in shown.text
    # The others keep it.
    assert await place.written()


async def test_projects_replaced_together_are_judged_once_at_the_end(place: Place) -> None:
    """Added to Alpha and to Beta in one change: nothing is read halfway."""
    editor = place.world.editor
    await place.limit(editor, place.world.general)
    await place.limit(editor, place.alpha, place.beta)
    assert await place.reads(editor) == (True, True, True)


# --- Everything else that is derived -------------------------------------------


async def _record(db: AsyncSession, place: Place, kind: str, target: str, **fields) -> None:
    await dependencies.record(
        db, uuid.UUID(place.world.acme), kind, uuid.UUID(target), [place.source.id], **fields
    )
    await db.commit()


async def _joins(place: Place) -> Actor:
    editor = place.world.editor
    await place.limit(editor, place.world.general)
    await place.add(editor, place.alpha)
    return editor


async def test_a_fact_written_from_the_other_project(place: Place, db: AsyncSession) -> None:
    fact = await memory.create_fact(
        db,
        place.world.owner.principal,
        body="The supplier is late.",
        evidence_ids=[],
        project_id=uuid.UUID(place.alpha),
        level_rank=0,
    )
    await db.commit()
    await _record(db, place, "memory_item", str(fact.id))
    editor = await _joins(place)
    assert (await editor.client.get(f"/memory/items/{fact.id}")).status_code == 404


async def test_a_value_written_from_the_other_project(place: Place, db: AsyncSession) -> None:
    owner = place.world.owner
    database = await create_database(owner, place.alpha)
    prop = await add_property(owner, database, "Note", "text")
    mine = await add_property(owner, database, "Mine", "text")
    row = await create_row(owner, database, "Row", values={prop["id"]: "late", mine["id"]: "kept"})
    await _record(
        db,
        place,
        dependencies.VALUES,
        row["id"],
        elements=[dependencies.value_mark(prop["id"], "late")],
    )
    editor = await _joins(place)
    values = (await get_row(editor, row))["values"]
    assert "late" not in values.values()
    assert values[mine["id"]] == "kept"


async def test_a_message_written_from_a_message_of_the_other_project(
    place: Place, db: AsyncSession
) -> None:
    """The posts of rules and answers check their items for every reader; a message is one of
    the inputs they do not list."""
    owner = place.world.owner
    talk = await create_channel(owner, place.beta, "beta-talk", level_rank=0)
    said = await post(owner, talk, "The supplier is late.")
    channel = await create_channel(owner, place.alpha, "alpha-talk", level_rank=0)
    copied = await post(owner, channel, "I read that the supplier is late.")
    kept = await post(owner, channel, "Something else.")
    await dependencies.record(
        db, uuid.UUID(place.world.acme), "message", uuid.UUID(copied["id"]), [uuid.UUID(said["id"])]
    )
    await db.commit()
    editor = await _joins(place)
    bodies = [message["body"] for message in (await history(editor, channel))["items"]]
    assert "Something else." in bodies
    assert "I read that the supplier is late." not in bodies
    assert await db.get(Message, uuid.UUID(kept["id"])) is not None


async def test_a_digest_in_a_channel_is_kept_from_who_joins_and_stays_for_the_others(
    api: Api, world: World, model: FakeModel, db: AsyncSession
) -> None:
    place = await _place(api, world, db, block=False)
    channel = await create_channel(world.owner, place.alpha, "weekly", level_rank=0)
    rule = await create_rule(
        world.owner,
        world.acme,
        name="Weekly",
        trigger={"type": "schedule", "every": "weekly", "weekday": "friday", "time": "17:00"},
        action={"type": "digest", "target": "channel", "conversation_id": channel["id"]},
    )
    assert (await world.owner.client.post(f"/automation-rules/{rule['id']}/run")).is_success
    await run_due()
    [message] = (await history(world.owner, channel))["items"]
    assert WRITTEN in message["body"]
    editor = await _joins(place)
    [hidden] = (await history(editor, channel))["items"]
    assert (hidden["withheld"], hidden["body"]) == (True, "")
    [message] = (await history(world.owner, channel))["items"]
    assert WRITTEN in message["body"]


async def test_a_group_takes_nobody_who_does_not_read_the_sources_of_its_messages(
    place: Place, db: AsyncSession
) -> None:
    owner = place.world.owner
    talk = await create_channel(owner, place.world.secret, "secret-talk", level_rank=0)
    said = await post(owner, talk, "The merger is on.")
    group = await open_direct(owner, place.world.acme, place.world.admin, place.world.viewer)
    copied = await post(owner, group, "I read that the merger is on.")
    await dependencies.record(
        db, uuid.UUID(place.world.acme), "message", uuid.UUID(copied["id"]), [uuid.UUID(said["id"])]
    )
    await db.commit()
    added = await add_member(owner, group, place.world.editor, confirm_widening=True)
    assert (added.status_code, added.json()["code"]) == (409, "content.source_audience")


@pytest.mark.parametrize("kind", ["page", "row"])
async def test_a_whole_page_is_kept_by_who_reads_its_sources(
    place: Place, db: AsyncSession, kind: str
) -> None:
    """A page made from another project may hold what people wrote since: it is taken from
    who does not read the source, not from everyone."""
    owner = place.world.owner
    if kind == "page":
        made = await create(owner, place.alpha, "Made from Beta", level_rank=0)
    else:
        made = await create_row(owner, await create_database(owner, place.alpha), "From Beta")
    await _record(db, place, "page", made["id"])
    editor = await _joins(place)
    url = f"/pages/{made['id']}"
    assert (await editor.client.get(url)).status_code == 404
    for reader in (owner, place.world.admin, place.world.viewer):
        assert (await reader.client.get(url)).status_code == 200
    # Its record stays: a later change of its readers is checked too.
    async with SessionLocal() as session:
        assert await session.scalar(
            select(ContentDependency.id).where(ContentDependency.target_id == uuid.UUID(made["id"]))
        )
        page = await session.get_one(Page, uuid.UUID(made["id"]))
        assert page.audience_id is not None
    await place.limit(place.world.viewer, place.alpha)
    assert (await place.world.viewer.client.get(url)).status_code == 404
    assert (await owner.client.get(url)).status_code == 200


async def test_who_joins_does_not_cross_a_change_of_their_access(
    place: Place, db: AsyncSession
) -> None:
    """Who accepts an invitation keeps the writers out before their membership is taken."""
    world, owner, viewer = place.world, place.world.owner, place.world.viewer
    made = await create(owner, place.alpha, "Made from Beta", level_rank=0)
    await _record(db, place, "page", made["id"])
    await _joins(place)
    acme = uuid.UUID(world.acme)

    async def joins() -> None:
        async with SessionLocal() as session:
            await handover.hold_writers(session, acme)
            await session.scalar(
                select(WorkspaceMember.id)
                .where(WorkspaceMember.workspace_id == acme, WorkspaceMember.user_id == viewer.id)
                .with_for_update()
            )
            await session.commit()

    async with SessionLocal() as session:
        await access.take_from_projects(session, acme, viewer.id, [uuid.UUID(place.beta)])
        joining = asyncio.create_task(joins())
        await wait_until_blocked(joining)
        await access.announce(session, acme, [viewer.id])
        await session.commit()
    await joining


async def test_a_page_kept_for_some_follows_the_people(place: Place, db: AsyncSession) -> None:
    """Who reads the page's place and its sources is let in; who stops reading them is not."""
    owner, viewer, editor = place.world.owner, place.world.viewer, place.world.editor
    made = await create(owner, place.alpha, "Made from Beta", level_rank=0)
    await _record(db, place, "page", made["id"])
    url = f"/pages/{made['id']}"
    await place.limit(viewer, place.world.general)
    await _joins(place)
    assert (await viewer.client.get(url)).status_code == 404
    await place.limit(viewer, place.alpha, place.beta)
    assert (await viewer.client.get(url)).status_code == 200
    await place.change(editor, all_projects=True)
    assert (await editor.client.get(url)).status_code == 200
    await place.limit(viewer, place.alpha)
    assert (await viewer.client.get(url)).status_code == 404


async def test_a_database_with_rows_kept_for_some_is_not_restricted_over_them(
    place: Place, db: AsyncSession
) -> None:
    """The people and the values of a restricted database decide who reads its rows: those
    kept for who reads their sources would be opened by them."""
    owner = place.world.owner
    database = await create_database(owner, place.alpha)
    made = await create_row(owner, database, "From Beta")
    await _record(db, place, "page", made["id"])
    editor = await _joins(place)
    refused = await owner.client.patch(
        f"/databases/{database['id']}", json={"restricted_to": [str(editor.id)]}
    )
    assert (refused.status_code, refused.json()["code"]) == (409, "content.source_audience")
    assert (await editor.client.get(f"/pages/{made['id']}")).status_code == 404


@pytest.mark.parametrize("to", ["owner", "viewer", None])
async def test_a_kept_row_stays_kept_when_its_people_change(
    place: Place, db: AsyncSession, to: str | None
) -> None:
    world, owner = place.world, place.world.owner
    invited = await invite(world)
    database = await create_database(owner, place.alpha)
    prop = (await add_property(owner, database, "Owner", "person"))["id"]
    row = await create_row(owner, database, "From Beta", values={prop: [invited.id]})
    await _record(db, place, "page", row["id"])
    editor = await _joins(place)
    chosen = {"reassign_to": str(getattr(world, to).id)} if to else {"assignments": "clear"}
    done = await withdraw(owner, world, invited, **chosen)
    assert done.status_code == 204, done.text
    assert (await editor.client.get(f"/pages/{row['id']}")).status_code == 404
    assert (await world.viewer.client.get(f"/pages/{row['id']}")).status_code == 200


async def test_a_kept_row_stays_kept_when_a_value_of_it_is_withdrawn(
    place: Place, db: AsyncSession
) -> None:
    owner = place.world.owner
    source = await create(owner, place.alpha, "Second source", level_rank=0)
    database = await create_database(owner, place.alpha)
    prop = (await add_property(owner, database, "Note", "text"))["id"]
    row = await create_row(owner, database, "From Beta", values={prop: "late"})
    await _record(db, place, "page", row["id"])
    await dependencies.record(
        db,
        uuid.UUID(place.world.acme),
        dependencies.VALUES,
        uuid.UUID(row["id"]),
        [uuid.UUID(source["id"])],
        elements=[dependencies.value_mark(prop, "late")],
    )
    await db.commit()
    editor = await _joins(place)
    raised = await owner.client.put(f"/pages/{source['id']}/level", json={"level_rank": 30})
    assert raised.is_success, raised.text
    assert "late" not in (await get_row(owner, row))["values"].values()
    assert (await editor.client.get(f"/pages/{row['id']}")).status_code == 404


@pytest.mark.parametrize("limit", ["restricted_by", "restricted_to"])
async def test_a_database_opened_again_keeps_the_rows_made_from_other_projects(
    place: Place, db: AsyncSession, limit: str
) -> None:
    owner = place.world.owner
    database = await create_database(owner, place.alpha)
    prop = (await add_property(owner, database, "Owner", "person"))["id"]
    plain = await create_row(owner, database, "Plain")
    row = await create_row(owner, database, "From Beta")
    url = f"/databases/{database['id']}"
    chosen = [prop] if limit == "restricted_by" else [str(owner.id)]
    assert (await owner.client.patch(url, json={limit: chosen})).is_success
    await _record(db, place, "page", row["id"])
    editor = await _joins(place)
    assert (await owner.client.patch(url, json={limit: None})).is_success
    assert (await editor.client.get(f"/pages/{plain['id']}")).status_code == 200
    assert (await editor.client.get(f"/pages/{row['id']}")).status_code == 404
    assert (await owner.client.get(f"/pages/{row['id']}")).status_code == 200


async def test_a_kept_row_is_not_copied(place: Place, db: AsyncSession) -> None:
    """A copy would be read like its database: refused as for a page kept for some people."""
    owner = place.world.owner
    database = await create_database(owner, place.alpha)
    row = await create_row(owner, database, "From Beta")
    plain = await create_row(owner, database, "Plain")
    await _record(db, place, "page", row["id"])
    editor = await _joins(place)
    refused = await owner.client.post(f"/database-rows/{row['id']}/duplicate")
    assert (refused.status_code, refused.json()["code"]) == (409, "page.private_copy")
    assert (await owner.client.post(f"/database-rows/{plain['id']}/duplicate")).is_success
    async with connect(await mcp_token(place.api, owner, scopes=["read", "write"])) as client:
        answer = await call(client, "duplicate_row", row_id=row["id"])
        assert (answer.is_error, answer.error["code"]) == (True, "page.private_copy")
    saved = await owner.client.post(f"/database-rows/{row['id']}/template", json={"name": "Kept"})
    assert saved.status_code == 409, saved.text
    # A copy of the whole database leaves it out.
    copied = await owner.client.post(
        f"/pages/{database['id']}/duplicate", json={"include_subpages": True}
    )
    assert copied.is_success, copied.text
    async with SessionLocal() as session:
        titles = list(await session.scalars(select(Page.title).where(Page.kind == PageKind.ROW)))
    assert titles.count("From Beta") == 1
    assert titles.count("Plain") == 4
    shown = await editor.client.get(f"/projects/{place.alpha}/pages")
    assert "From Beta" not in shown.text


async def test_a_rule_does_not_copy_a_kept_row(place: Place, db: AsyncSession) -> None:
    owner = place.world.owner
    database = await create_database(owner, place.alpha)
    stage = (await add_property(owner, database, "Stage", "text"))["id"]
    rows = [
        await create_row(owner, database, title, values={stage: "open"})
        for title in ("From Beta", "Plain")
    ]
    await _record(db, place, "page", rows[0]["id"])
    await _joins(place)
    await rule_for(
        place.world,
        database,
        "Copy",
        {"type": "property_changed", "property": stage, "from_value": "open", "to": "done"},
        {"type": "duplicate_row"},
        actor=owner,
    )
    for row in rows:
        await update_row(owner, row, {stage: "done"})
    await run_due()
    async with SessionLocal() as session:
        titles = list(await session.scalars(select(Page.title).where(Page.kind == PageKind.ROW)))
    assert sorted(titles) == ["From Beta", "Plain", "Plain"]


async def test_a_whole_database_is_kept_with_its_rows(place: Place, db: AsyncSession) -> None:
    owner = place.world.owner
    database = await create_database(owner, place.alpha)
    row = await create_row(owner, database, "Row")
    await _record(db, place, "page", database["id"])
    editor = await _joins(place)
    # A row added later is read as its database is.
    later = await create_row(owner, database, "Later")
    for page_id in (database["id"], row["id"], later["id"]):
        assert (await editor.client.get(f"/pages/{page_id}")).status_code == 404
        assert (await place.world.viewer.client.get(f"/pages/{page_id}")).status_code == 200


async def test_a_kept_page_leaves_their_readers_to_what_is_in_it(
    place: Place, db: AsyncSession
) -> None:
    """A row limited to its people, or a page kept for fewer, is not opened to the readers of
    the page around it, and who does not read that page does not read the row either."""
    world, owner, viewer = place.world, place.world.owner, place.world.viewer
    made = await create(owner, place.alpha, "Made from Beta", level_rank=0)
    inner = await create(owner, place.alpha, "Inner", parent_id=made["id"], level_rank=0)
    database = await create_database(owner, place.alpha, parent_id=made["id"])
    prop = (await add_property(owner, database, "Owner", "person"))["id"]
    rows = {
        name: await create_row(owner, database, name, values={prop: people})
        for name, people in {
            "nobody": [],
            "viewer": [str(viewer.id)],
            "editor": [str(world.editor.id)],
        }.items()
    }
    limited = await owner.client.patch(
        f"/databases/{database['id']}", json={"restricted_by": [prop]}
    )
    assert limited.is_success, limited.text
    fewer = await create(owner, place.alpha, "Fewer", parent_id=made["id"], level_rank=0)
    async with SessionLocal() as session:
        page = await session.get_one(Page, uuid.UUID(fewer["id"]))
        only = await audiences.create_audience(
            session, page.workspace_id, [owner.id], row_id=page.id
        )
        page.audience_id = only.id
        await session.commit()
    await _record(db, place, "page", made["id"])
    editor = await _joins(place)

    async def reads(actor: Actor) -> list[str]:
        ids = {"made": made, "inner": inner, "fewer": fewer, "database": database, **rows}
        return [
            name
            for name, page in ids.items()
            if (await actor.client.get(f"/pages/{page['id']}")).status_code == 200
        ]

    assert await reads(editor) == []
    assert await reads(viewer) == ["made", "inner", "database", "viewer"]
    assert len(await reads(owner)) == 7
    # The rows follow the people of the page too.
    await place.limit(viewer, place.alpha)
    assert await reads(viewer) == []
    await place.limit(viewer, place.alpha, place.beta)
    assert await reads(viewer) == ["made", "inner", "database", "viewer"]


async def _limit_people(owner: Actor, database: dict, *people: Actor) -> None:
    changed = await owner.client.patch(
        f"/databases/{database['id']}",
        json={"restricted_to": [str(one.id) for one in people] or None},
    )
    assert changed.is_success, changed.text


@pytest.mark.parametrize("kept_before", [True, False])
async def test_who_loses_a_kept_page_loses_what_is_given_to_them_in_it(
    place: Place, db: AsyncSession, kept_before: bool
) -> None:
    """A database kept for chosen people, its rows, and another page kept for some: they are
    read again by the same people once these read the page."""
    world, owner, viewer = place.world, place.world.owner, place.world.viewer
    gamma = (await place.api.create_project(owner, world.acme, "Gamma", default_level_rank=0))["id"]
    source = await note(db, owner, gamma, "Other", "Another source", level_rank=0)
    made = await create(owner, place.alpha, "Made from Beta", level_rank=0)
    between = await create(owner, place.alpha, "Between", parent_id=made["id"], level_rank=0)
    deeper = await create(owner, place.alpha, "Gamma", parent_id=between["id"], level_rank=0)
    database = await create_database(owner, place.alpha, parent_id=between["id"])
    row = await create_row(owner, database, "Row")
    await _limit_people(owner, database, viewer)
    await _record(db, place, "page", made["id"])
    await dependencies.record(
        db, uuid.UUID(world.acme), "page", uuid.UUID(deeper["id"]), [source.id]
    )
    await db.commit()
    all_of_it = [made, between, deeper, database, row]

    async def reads(actor: Actor) -> list[bool]:
        return [
            (await actor.client.get(f"/pages/{page['id']}")).status_code == 200
            for page in all_of_it
        ]

    if kept_before:
        editor = await _joins(place)
        assert await reads(editor) == [False] * 5
        assert await reads(viewer) == [True] * 5
    await place.limit(viewer, place.alpha, gamma)
    assert await reads(viewer) == [False] * 5
    assert await reads(owner) == [True] * 5
    await place.limit(viewer, place.alpha, place.beta, gamma)
    assert await reads(viewer) == [True] * 5
    # One source less: the page made from it goes, and nothing around it.
    await place.limit(viewer, place.alpha, place.beta)
    assert await reads(viewer) == [True, True, False, True, True]


async def test_a_database_opened_in_a_kept_page_is_read_by_who_reads_the_page(
    place: Place, db: AsyncSession
) -> None:
    world, owner, viewer = place.world, place.world.owner, place.world.viewer
    made = await create(owner, place.alpha, "Made from Beta", level_rank=0)
    database = await create_database(owner, place.alpha, parent_id=made["id"])
    row = await create_row(owner, database, "Row")
    await _limit_people(owner, database, world.admin)
    await _record(db, place, "page", made["id"])
    editor = await _joins(place)
    assert (await viewer.client.get(f"/pages/{row['id']}")).status_code == 404
    await _limit_people(owner, database)
    for page in (database, row):
        assert (await viewer.client.get(f"/pages/{page['id']}")).status_code == 200
        assert (await editor.client.get(f"/pages/{page['id']}")).status_code == 404


async def test_a_kept_database_that_a_property_limits_follows_the_people(
    place: Place, db: AsyncSession
) -> None:
    owner, viewer = place.world.owner, place.world.viewer
    database = await create_database(owner, place.alpha)
    prop = (await add_property(owner, database, "Owner", "person"))["id"]
    row = await create_row(owner, database, "Row", values={prop: [str(viewer.id)]})
    await _record(db, place, "page", database["id"])
    await _joins(place)
    limited = await owner.client.patch(
        f"/databases/{database['id']}", json={"restricted_by": [prop]}
    )
    assert limited.is_success, limited.text
    for projects, status in (((place.alpha,), 404), ((place.alpha, place.beta), 200)):
        await place.limit(viewer, *projects)
        for page in (database, row):
            assert (await viewer.client.get(f"/pages/{page['id']}")).status_code == status


async def test_two_databases_in_a_kept_page_are_opened_at_once(
    place: Place, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, owner = place.world, place.world.owner
    made = await create(owner, place.alpha, "Made from Beta", level_rank=0)
    databases = []
    for title in ("One", "Two"):
        database = await create_database(owner, place.alpha, title, parent_id=made["id"])
        prop = (await add_property(owner, database, "Owner", "person"))["id"]
        await create_row(owner, database, "Row", values={prop: [str(world.viewer.id)]})
        limited = await owner.client.patch(
            f"/databases/{database['id']}", json={"restricted_by": [prop]}
        )
        assert limited.is_success, limited.text
        databases.append(database)
    await _record(db, place, "page", made["id"])
    await _joins(place)
    # Both have written their rows before either looks at the others.
    both, check = asyncio.Barrier(2), row_access._check_opened

    async def together(*args) -> None:
        with contextlib.suppress(TimeoutError, asyncio.BrokenBarrierError):
            await asyncio.wait_for(both.wait(), 1)
        await check(*args)

    monkeypatch.setattr(row_access, "_check_opened", together)
    done = await asyncio.gather(
        *(
            actor.client.patch(f"/databases/{database['id']}", json={"restricted_by": None})
            for actor, database in zip((owner, world.admin), databases, strict=True)
        ),
        return_exceptions=True,
    )
    assert [getattr(response, "status_code", response) for response in done] == [200, 200]


async def test_two_changes_of_people_at_once_keep_the_readers_right(
    place: Place, db: AsyncSession
) -> None:
    """One takes a project from a person while another adds somebody: neither undoes the other."""
    world, owner, viewer = place.world, place.world.owner, place.world.viewer
    made = await create(owner, place.alpha, "Made from Beta", level_rank=0)
    await _record(db, place, "page", made["id"])
    await place.limit(viewer, place.alpha, place.beta)
    editor = await _joins(place)
    url, acme = f"/pages/{made['id']}", uuid.UUID(world.acme)
    assert (await viewer.client.get(url)).status_code == 200
    async with SessionLocal() as session:
        await access.take_from_projects(session, acme, viewer.id, [uuid.UUID(place.beta)])
        await access.announce(session, acme, [viewer.id])
        adding = asyncio.create_task(place.add(editor, place.beta))
        await wait_until_blocked(adding)
        await session.commit()
    await adding
    assert (await viewer.client.get(url)).status_code == 404
    assert (await editor.client.get(url)).status_code == 200


async def test_a_change_of_many_people_is_one_pass(
    place: Place, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from syna.pages import new_readers

    passes = 0
    written = new_readers._written

    async def counted(*args):
        nonlocal passes
        passes += 1
        return await written(*args)

    monkeypatch.setattr(new_readers, "_written", counted)
    people = [place.world.editor, place.world.viewer]
    async with SessionLocal() as session:
        await new_readers.recheck(session, uuid.UUID(place.world.acme), [p.id for p in people])
        await session.commit()
    # Nobody of them is limited: nothing is looked for, nothing is taken away.
    assert passes == 0
    assert await place.written()
    for person in people:
        await place.limit(person, place.world.general)
    passes = 0
    async with SessionLocal() as session:
        await new_readers.recheck(session, uuid.UUID(place.world.acme), [p.id for p in people])
        await session.commit()
    assert passes == 1
    assert await place.written()
