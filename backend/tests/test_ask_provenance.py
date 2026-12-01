"""Agent mode of Ask Syna: what a turn read, where its writes may go, what a model may get."""

import dataclasses
import uuid

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import provenance
from syna.ask.provenance import InConversation, Place, Provenance, Source, SourceKind
from syna.audiences import preview as audiences
from syna.audiences.preview import project_readers
from syna.auth.principal import SESSION_COOKIE, principal_from_session_token
from syna.connections import service as connections
from syna.connections.models import Connection
from syna.db import SessionLocal
from syna.mcp import authorization, tools
from syna.mcp.invoke import invoke
from syna.memory import access as memory_access
from syna.memory.access import ReferenceState
from syna.memory.models import MemoryItem
from syna.messaging.models import Conversation
from syna.pages.models import Page
from syna.permissions import UNLIMITED_CLEARANCE, Role
from syna.workspaces.models import Project, ProjectVisibility

from .ask_support import FakeChat, install_models
from .conftest import Actor, Api, World
from .messaging import create_channel, open_direct
from .search_support import imported, note
from .test_guests import invite_guest
from .test_pages import create as create_page
from .test_permissions import add_to_project


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeChat:
    return install_models(monkeypatch)


def ws(world: World, name: str = "acme") -> uuid.UUID:
    return uuid.UUID(getattr(world, name))


async def item(
    db: AsyncSession, actor: Actor, project_id: str, level_rank: int, title: str = "Note"
) -> MemoryItem:
    created = await note(db, actor, project_id, title, "text", level_rank=level_rank)
    return await db.get_one(MemoryItem, created.id)


async def page(
    db: AsyncSession, actor: Actor, project_id: str, level_rank: int, title: str = "Page"
) -> Page:
    created = await create_page(actor, project_id, title, level_rank=level_rank)
    return await db.get_one(Page, uuid.UUID(created["id"]))


async def conversation(db: AsyncSession, created: dict) -> Conversation:
    return await db.get_one(Conversation, uuid.UUID(created["id"]))


def read(*rows) -> Provenance:
    turn = Provenance()
    turn.add(*rows)
    return turn


async def set_settings(world: World, workspace: str = "acme", **settings) -> None:
    response = await world.owner.client.patch(
        f"/workspaces/{getattr(world, workspace)}/settings", json=settings
    )
    assert response.status_code == 200, response.text


# --- What a turn read -------------------------------------------------------------


def test_the_floor_is_the_highest_level_read_in_each_workspace() -> None:
    acme, other = uuid.uuid4(), uuid.uuid4()
    project = uuid.uuid4()
    turn = Provenance()
    first = Source(SourceKind.ITEM, uuid.uuid4(), acme, project, 0, None)
    turn.note(first)
    turn.note(Source(SourceKind.PAGE, uuid.uuid4(), acme, project, 20, None))
    turn.note(Source(SourceKind.WHITEBOARD, uuid.uuid4(), other, project, 10, None))
    # A direct conversation has no level.
    turn.note(Source(SourceKind.CONVERSATION, uuid.uuid4(), other, None, None, uuid.uuid4()))

    assert provenance.level_floor(turn) == {acme: 20, other: 10}
    assert provenance.level_floor(Provenance()) == {}

    # Read again at a lower level, a row keeps the highest level it was read at.
    turn.note(Source(SourceKind.ITEM, first.id, acme, project, 30, None))
    turn.note(Source(SourceKind.ITEM, first.id, acme, project, 0, None))
    assert turn.sources[first.key].level_rank == 30
    assert Provenance.load(turn.dump()).sources == turn.sources


# --- Where a write may go -----------------------------------------------------------


async def test_a_target_below_the_level_read_is_refused(db: AsyncSession, world: World) -> None:
    turn = read(await item(db, world.owner, world.general, 20))
    general = uuid.UUID(world.general)

    refusal = await provenance.check_target(
        db, world.owner.principal, turn, Place(ws(world), general, 10)
    )

    assert refusal is not None
    assert (refusal.reason, refusal.level_floor) == ("level", 20)
    assert (
        await provenance.check_target(
            db, world.owner.principal, turn, Place(ws(world), general, 20)
        )
        is None
    )


async def test_a_project_with_a_wider_audience_is_refused(db: AsyncSession, world: World) -> None:
    secret = await page(db, world.owner, world.secret, 10)
    turn = read(secret)

    refusal = await provenance.check_target(
        db, world.owner.principal, turn, Place(ws(world), uuid.UUID(world.general), 10)
    )

    assert refusal == provenance.Refusal("project", frozenset({(SourceKind.PAGE, secret.id)}))
    # Content of the open project may go into the private one, and the private one's into itself.
    turn.add(await item(db, world.owner, world.general, 0))
    assert (
        await provenance.check_target(
            db, world.owner.principal, turn, Place(ws(world), uuid.UUID(world.secret), 10)
        )
        is None
    )


async def test_another_workspace_is_refused(db: AsyncSession, world: World) -> None:
    turn = read(await item(db, world.owner, world.other_general, 0))

    refusal = await provenance.check_target(
        db, world.owner.principal, turn, Place(ws(world), uuid.UUID(world.general), 30)
    )

    assert refusal is not None
    assert refusal.reason == "workspace"


async def test_private_audience_content_never_goes_into_a_public_target(
    db: AsyncSession, world: World
) -> None:
    private = await create_channel(world.owner, world.general, "board", is_private=True)
    direct = await open_direct(world.owner, world.acme, world.editor)
    target = Place(ws(world), uuid.UUID(world.general), 30)

    for row in (await conversation(db, private), await conversation(db, direct)):
        refusal = await provenance.check_target(db, world.owner.principal, read(row), target)
        assert refusal is not None
        assert refusal.reason == "private_audience"

    # A memory item restricted to the channel's audience too.
    channel_row = await conversation(db, private)
    mirrored = await imported(
        db, world.general, "Board minutes", level_rank=10, audience_id=channel_row.audience_id
    )
    refusal = await provenance.check_target(
        db, world.owner.principal, read(await db.get_one(MemoryItem, mirrored.id)), target
    )
    assert refusal is not None
    assert refusal.reason == "private_audience"


async def test_a_target_the_person_cannot_reach_is_refused(db: AsyncSession, world: World) -> None:
    turn = read(await item(db, world.editor, world.general, 0))

    for target in (
        Place(ws(world), uuid.UUID(world.secret), 10),
        Place(ws(world), uuid.UUID(world.general), 20),
        Place(ws(world, "other"), uuid.UUID(world.general), 10),
    ):
        refusal = await provenance.check_target(db, world.editor.principal, turn, target)
        assert refusal == provenance.Refusal("target")


async def test_a_trashed_memory_item_is_refused_as_changed(db: AsyncSession, world: World) -> None:
    read_item = await item(db, world.editor, world.general, 0)
    turn = read(read_item)
    response = await world.editor.client.delete(f"/memory/items/{read_item.id}")
    assert response.status_code == 204, response.text

    refusal = await provenance.check_target(
        db, world.editor.principal, turn, Place(ws(world), uuid.UUID(world.general), 10)
    )

    assert refusal is not None
    assert refusal.reason == "changed"


async def test_a_channel_takes_only_what_all_its_readers_read(
    api: Api, db: AsyncSession, world: World
) -> None:
    channel = await create_channel(world.owner, world.general, "general", level_rank=10)
    target = InConversation(uuid.UUID(channel["id"]))
    general = await item(db, world.owner, world.general, 10)

    assert await provenance.check_target(db, world.owner.principal, read(general), target) is None
    # The channel's own messages, and its own content, may be answered there.
    own = read(await conversation(db, channel), general)
    assert await provenance.check_target(db, world.owner.principal, own, target) is None

    above = await provenance.check_target(
        db, world.owner.principal, read(await item(db, world.owner, world.general, 20)), target
    )
    assert above is not None
    assert above.reason == "level"
    secret = await provenance.check_target(
        db, world.owner.principal, read(await page(db, world.owner, world.secret, 0)), target
    )
    assert secret is not None
    assert secret.reason == "project"

    # A guest reads the channel and nothing of the memory.
    await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    guest = await provenance.check_target(db, world.owner.principal, read(general), target)
    assert guest is not None
    assert guest.reason == "readers"
    assert (
        await provenance.check_target(
            db, world.owner.principal, read(await conversation(db, channel)), target
        )
        is None
    )


async def test_a_direct_conversation_takes_its_own_content_and_what_every_participant_reads(
    db: AsyncSession, world: World
) -> None:
    direct = await open_direct(world.owner, world.acme, world.editor)
    target = InConversation(uuid.UUID(direct["id"]))
    private = await create_channel(world.owner, world.general, "board", is_private=True)

    assert (
        await provenance.check_target(
            db, world.owner.principal, read(await conversation(db, direct)), target
        )
        is None
    )
    shared = read(
        await page(db, world.owner, world.general, 10),
        await item(db, world.owner, world.general, 10),
    )
    assert await provenance.check_target(db, world.owner.principal, shared, target) is None

    # The editor (clearance 10) does not read Restricted content: the owner may not say it there.
    for above in (
        await page(db, world.owner, world.general, 20),
        await item(db, world.owner, world.general, 20),
    ):
        refusal = await provenance.check_target(db, world.owner.principal, read(above), target)
        assert refusal is not None
        assert refusal.reason == "readers"
    refusal = await provenance.check_target(
        db, world.owner.principal, read(await conversation(db, private)), target
    )
    assert refusal is not None
    assert refusal.reason == "private_audience"
    # Nobody posts where they do not read.
    assert await provenance.check_target(
        db, world.viewer.principal, shared, target
    ) == provenance.Refusal("target")


# --- Read again ---------------------------------------------------------------------


async def test_recheck_withholds_what_the_person_can_no_longer_read(
    db: AsyncSession, world: World
) -> None:
    await add_to_project(world.owner, world.secret, world.editor)
    secret = await page(db, world.owner, world.secret, 0)
    public = await page(db, world.owner, world.general, 0)
    internal = await item(db, world.owner, world.general, 10)
    trashed = await item(db, world.editor, world.general, 0)
    turn = read(secret, public, internal, trashed)
    assert not (await provenance.recheck(db, world.editor.principal, turn)).changed

    await world.owner.client.delete(f"/projects/{world.secret}/members/{world.editor.id}")
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{world.editor.id}", json={"clearance_rank": 0}
    )
    await world.editor.client.delete(f"/memory/items/{trashed.id}")
    rechecked = await provenance.recheck(db, world.editor.principal, turn)

    assert rechecked.unreadable == {
        (SourceKind.PAGE, secret.id),
        (SourceKind.ITEM, internal.id),
        (SourceKind.ITEM, trashed.id),
    }
    assert rechecked.moved == frozenset()
    assert set(rechecked.current.sources) == {(SourceKind.PAGE, public.id)}


async def test_recheck_tells_what_moved(db: AsyncSession, world: World) -> None:
    public = await page(db, world.owner, world.general, 0)
    channel = await create_channel(world.owner, world.general, "general", level_rank=0)
    turn = read(public, await conversation(db, channel))

    raised = await world.owner.client.put(f"/pages/{public.id}/level", json={"level_rank": 10})
    assert raised.status_code == 200, raised.text
    rechecked = await provenance.recheck(db, world.editor.principal, turn)

    assert rechecked.unreadable == frozenset()
    assert rechecked.moved == {(SourceKind.PAGE, public.id)}
    assert rechecked.current.sources[(SourceKind.PAGE, public.id)].level_rank == 10
    assert provenance.level_floor(rechecked.current) == {ws(world): 10}


# --- External processing --------------------------------------------------------------


async def test_the_ceiling_leaves_out_what_is_above_it(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    low = await item(db, world.owner, world.general, 0)
    internal = await page(db, world.owner, world.general, 10)
    high = await item(db, world.owner, world.general, 20)
    turn = read(low, internal, high)
    await set_settings(world, external_processing_max_rank=10)

    ceiling = await provenance.within_ceiling(db, turn, ws(world))

    assert ceiling.sendable == {
        (SourceKind.ITEM, low.id): 0,
        (SourceKind.PAGE, internal.id): 10,
    }
    assert ceiling.left_out == {(SourceKind.ITEM, high.id)}
    assert ceiling.level_rank == 10


async def test_a_direct_conversation_is_classified_as_the_memory_classifies_it(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    direct = await conversation(db, await open_direct(world.owner, world.acme, world.editor))
    key = (SourceKind.CONVERSATION, direct.id)
    turn = read(direct)

    # The default level of the default project: Internal.
    assert (await provenance.within_ceiling(db, turn, ws(world))).sendable == {key: 10}
    await set_settings(world, external_processing_max_rank=0)
    assert (await provenance.within_ceiling(db, turn, ws(world))).left_out == {key}
    # Not held by the memory: never sent, whatever the ceiling.
    await set_settings(world, external_processing_max_rank=None, index_direct_messages=False)
    assert (await provenance.within_ceiling(db, turn, ws(world))).left_out == {key}


async def test_rows_of_another_workspace_need_the_same_instance_model(
    db: AsyncSession, world: World, fake: FakeChat
) -> None:
    mine = await item(db, world.owner, world.general, 0)
    elsewhere = await item(db, world.owner, world.other_general, 10)
    turn = read(mine, elsewhere)

    ceiling = await provenance.within_ceiling(db, turn, ws(world))
    assert set(ceiling.sendable) == {(SourceKind.ITEM, mine.id), (SourceKind.ITEM, elsewhere.id)}
    # Within its own ceiling and within the answering one.
    await set_settings(world, external_processing_max_rank=0)
    ceiling = await provenance.within_ceiling(db, turn, ws(world))
    assert ceiling.left_out == {(SourceKind.ITEM, elsewhere.id)}
    await set_settings(world, external_processing_max_rank=None)

    response = await world.owner.client.put(
        f"/workspaces/{world.other}/models/chat",
        json={"provider": "anthropic", "model": "own-model", "api_key": "sk-other"},
    )
    assert response.status_code == 200, response.text
    ceiling = await provenance.within_ceiling(db, turn, ws(world))
    assert ceiling.sendable == {(SourceKind.ITEM, mine.id): 0}
    assert ceiling.left_out == {(SourceKind.ITEM, elsewhere.id)}


# --- Who will read it ---------------------------------------------------------------


async def test_audience_preview_counts_by_role_and_clearance(
    db: AsyncSession, world: World
) -> None:
    general = Place(ws(world), uuid.UUID(world.general), 10)

    internal = await provenance.audience_preview(db, general)
    assert internal.total == 3
    assert internal.by_role == {"owner": 1, "admin": 1, "editor": 1}
    assert internal.by_clearance == [
        (10, "Internal", 1),
        (20, "Restricted", 1),
        (None, "Unlimited", 1),
    ]
    public = await provenance.audience_preview(db, general, 0)
    assert (public.total, public.by_role["viewer"]) == (4, 1)
    secret = await provenance.audience_preview(db, Place(ws(world), uuid.UUID(world.secret), 10))
    assert secret.by_role == {"owner": 1, "admin": 1}

    direct = await open_direct(world.owner, world.acme, world.editor)
    people = await provenance.audience_preview(db, InConversation(uuid.UUID(direct["id"])))
    assert (people.total, people.by_role) == (2, {"owner": 1, "editor": 1})
    assert people.by_clearance == [(10, "Internal", 1), (None, "Unlimited", 1)]


async def test_the_connection_preview_is_unchanged(db: AsyncSession, world: World) -> None:
    connection = Connection(
        workspace_id=ws(world),
        project_id=uuid.UUID(world.general),
        level_rank=10,
        owner_id=world.editor.id,
        audience_id=None,
    )

    shared = await connections.preview_audience(db, connection)
    private = await connections.preview_audience(db, connection, level_rank=0, private=True)

    assert shared == connections.AudiencePreview(
        workspace_id=ws(world),
        rule_id=None,
        project_id=uuid.UUID(world.general),
        level_rank=10,
        private=False,
        total=3,
        by_role={"owner": 1, "admin": 1, "editor": 1},
        by_clearance=[(10, "Internal", 1), (20, "Restricted", 1), (None, "Unlimited", 1)],
        top_level_rank=30,
        top_level_name="Confidential",
        restricted_total=1,
        sentence=(
            "3 people will be able to read what this connection imports (1 owner, 1 admin, "
            "1 editor). Items the source marks as restricted are kept at Confidential: "
            "1 person can read those."
        ),
    )
    assert (private.total, private.by_role, private.restricted_total) == (1, {"editor": 1}, 0)
    assert private.sentence == (
        "Only the owner of this connection will be able to read what it imports."
    )
    counted = await project_readers(db, ws(world), uuid.UUID(world.general), 10)
    assert (counted.total, counted.by_role, counted.by_clearance) == (
        shared.total,
        shared.by_role,
        shared.by_clearance,
    )


async def test_roles_are_listed_from_owner_to_viewer_whatever_order_they_come_in(
    db: AsyncSession, world: World
) -> None:
    rows = [
        (Role.VIEWER, 0),
        (Role.EDITOR, 10),
        (Role.ADMIN, 20),
        (Role.OWNER, UNLIMITED_CLEARANCE),
    ]

    for order in (rows, rows[::-1], [rows[1], rows[3], rows[0], rows[2]]):
        counted = await audiences._counted(db, ws(world), order, None)
        assert list(counted.by_role) == ["owner", "admin", "editor", "viewer"]


async def test_a_turn_holding_more_rows_than_a_statement_takes_is_read_again(
    db: AsyncSession, world: World
) -> None:
    """A turn may hold every row of the databases it counted: read again in batches."""
    principal = world.editor.principal
    many = [uuid.uuid4() for _ in range(70_000)]
    held = Provenance()
    for row_id in many:
        held.note(Source(SourceKind.PAGE, row_id, ws(world), uuid.UUID(world.general), 0, None))

    rechecked = await provenance.recheck(db, principal, held)
    references = await memory_access.resolve_references(db, principal, many)

    assert len(rechecked.unreadable) == len(many)
    assert {reference.state for reference in references.values()} == {ReferenceState.RESTRICTED}
    loaded = {(Page, (row_id,)): {"level_rank": 0} for row_id in many}
    assert await db.run_sync(authorization._current_sync, loaded) == {}


def test_what_a_turn_read_never_counts_as_more_widely_readable() -> None:
    """Read again elsewhere, opened or lowered, a source keeps where it was first read."""
    workspace, project, audience = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    first = Source(SourceKind.CONVERSATION, uuid.uuid4(), workspace, project, 20, audience, True)
    turn = Provenance()
    turn.note(first)
    turn.note(Source(SourceKind.CONVERSATION, first.id, workspace, uuid.uuid4(), 0, None))

    [kept] = turn.sources.values()
    assert (kept.project_id, kept.level_rank, kept.audience_id) == (project, 20, audience)
    assert kept.project_private
    assert Provenance.load(turn.dump()).sources == turn.sources
    assert next(iter(Provenance.load(turn.dump()).sources.values())).project_private


async def test_privacy_is_recorded_for_every_project_a_turn_reads(
    db: AsyncSession, api: Api, world: World
) -> None:
    """The private projects a turn's reads are marked with are those of every workspace of
    the person, not only the conversation's: a row read in a private project of another
    workspace is read while private too."""
    vault = await api.create_project(world.owner, world.other, "Vault", visibility="private")
    await add_to_project(world.owner, vault["id"], world.editor)
    plan = await create_page(world.owner, vault["id"], "Plan", level_rank=0)
    async with SessionLocal() as session:
        principal = await principal_from_session_token(
            session, world.editor.client.cookies[SESSION_COOKIE]
        )
    assert principal is not None
    narrowed = dataclasses.replace(principal, workspace_id=ws(world))
    actor = tools.AssistantActor(uuid.uuid4())

    unnarrowed = await invoke(principal, actor, "get_page", {"id": plan["id"]})
    in_acme = await invoke(narrowed, actor, "list_workspaces", {})

    assert unnarrowed.error is None, unnarrowed.error and unnarrowed.error.message
    expected = {uuid.UUID(vault["id"]), uuid.UUID(world.secret)}
    assert expected <= unnarrowed.private_projects
    assert expected <= in_acme.private_projects
    assert expected <= await provenance.private_projects(db, world.editor.id)
    read = Provenance()
    read.add(await db.get_one(Page, uuid.UUID(plan["id"])))
    [source] = provenance.marked(read, unnarrowed.private_projects).sources.values()
    assert source.project_private


async def test_a_project_made_private_while_a_call_reads_it_is_recorded_private(
    db: AsyncSession, api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The private projects are read before the call and again after it: a project made
    private between the first read and the call's own read counts as private."""
    ops = await api.create_project(world.owner, world.acme, "Ops")
    await add_to_project(world.owner, ops["id"], world.editor)
    runbook = await create_page(world.owner, ops["id"], "Runbook", level_rank=0)
    spec = tools.TOOLS["get_page"]

    async def made_private_first(call, args):
        async with SessionLocal() as session:
            await session.execute(
                update(Project)
                .where(Project.id == uuid.UUID(ops["id"]))
                .values(visibility=ProjectVisibility.PRIVATE)
            )
            await session.commit()
        return await spec.handler(call, args)

    monkeypatch.setitem(
        tools.TOOLS, "get_page", dataclasses.replace(spec, handler=made_private_first)
    )
    async with SessionLocal() as session:
        principal = await principal_from_session_token(
            session, world.editor.client.cookies[SESSION_COOKIE]
        )
    assert principal is not None
    narrowed = dataclasses.replace(principal, workspace_id=ws(world))

    invocation = await invoke(
        narrowed, tools.AssistantActor(uuid.uuid4()), "get_page", {"id": runbook["id"]}
    )

    assert invocation.error is None, invocation.error and invocation.error.message
    assert uuid.UUID(ops["id"]) in invocation.private_projects
    read = Provenance()
    read.add(await db.get_one(Page, uuid.UUID(runbook["id"]), populate_existing=True))
    [source] = provenance.marked(read, invocation.private_projects).sources.values()
    assert source.project_private
