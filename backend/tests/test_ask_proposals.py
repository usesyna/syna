"""Writes the assistant proposes in agent mode: nothing is written until the person
confirms, and everything is checked again when they do (``syna.ask.proposals``)."""

import asyncio
import dataclasses
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import insert, select, true, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from syna.ask import proposals
from syna.ask.models import AskConversation, AskProposal
from syna.ask.provenance import Provenance, SourceKind, readable_rows
from syna.audit.models import AuditEvent
from syna.auth import service as auth_service
from syna.auth.principal import SESSION_COOKIE, Principal, principal_from_session_token
from syna.db import SessionLocal
from syna.instance import users as instance_users
from syna.mcp import content
from syna.memory import service as memory
from syna.memory.models import MemoryItem
from syna.messaging.expunge import expunge
from syna.messaging.models import Conversation, ConversationMember, Message, NotifyLevel
from syna.pages.models import Page, PageRevision, PageRevisionAgent
from syna.permissions import UNLIMITED_CLEARANCE, ProjectAccess, Role, WorkspaceAccess
from syna.whiteboards.models import Whiteboard
from syna.workspaces import service as workspaces
from syna.workspaces.models import Project, ProjectVisibility

from .conftest import PASSWORD, Actor, Api, World, wait_until_blocked
from .database_support import add_property, create_database, create_row, get_row, update_row
from .messaging import create_channel, open_direct, post
from .test_messaging_memory import items, mirror_now
from .test_pages import create as create_page
from .test_pages import write as write_page
from .test_permissions import add_to_project

type Read = list[tuple[type, uuid.UUID]]


async def _principal(actor: Actor, workspace_id: str) -> Principal:
    """The actor's browser session, narrowed to the conversation's workspace."""
    async with SessionLocal() as session:
        principal = await principal_from_session_token(
            session, actor.client.cookies[SESSION_COOKIE]
        )
    assert principal is not None
    return dataclasses.replace(principal, workspace_id=uuid.UUID(workspace_id))


async def _conversation(db: AsyncSession, actor: Actor, workspace_id: str) -> AskConversation:
    conversation = AskConversation(
        user_id=actor.id, title="Agent", workspace_id=uuid.UUID(workspace_id)
    )
    db.add(conversation)
    await db.commit()
    return conversation


async def _propose(
    actor: Actor,
    conversation: AskConversation,
    tool: str,
    arguments: dict,
    read: Read | None = None,
    *,
    turn_id: uuid.UUID | None = None,
) -> proposals.Proposed:
    principal = await _principal(actor, str(conversation.workspace_id))
    async with SessionLocal() as session:
        turn = Provenance()
        for cls, row_id in read or []:
            turn.add(await session.get_one(cls, row_id))
        proposed = await proposals.propose(
            session, principal, conversation, turn_id or uuid.uuid4(), tool, arguments, turn
        )
        await session.commit()
    return proposed


def _url(conversation: AskConversation, proposal_id: uuid.UUID, action: str = "apply") -> str:
    return f"/ask/conversations/{conversation.id}/proposals/{proposal_id}/{action}"


async def _apply(actor: Actor, conversation: AskConversation, proposal_id: uuid.UUID, **edits):
    body = {"edits": edits} if edits else None
    return await actor.client.post(_url(conversation, proposal_id), json=body)


async def _stored(db: AsyncSession, proposal_id: uuid.UUID) -> AskProposal:
    return await db.get_one(AskProposal, proposal_id, populate_existing=True)


async def _page_ids(db: AsyncSession, title: str) -> list[uuid.UUID]:
    return list(await db.scalars(select(Page.id).where(Page.title == title)))


async def _note(db: AsyncSession, actor: Actor, project_id: str, level_rank: int) -> MemoryItem:

    item = await memory.create_note(
        db,
        actor.principal,
        project_id=uuid.UUID(project_id),
        title="Source",
        body="What the turn read.",
        level_rank=level_rank,
    )
    await db.commit()
    return item


@pytest.fixture
async def conversation(db: AsyncSession, world: World) -> AskConversation:
    return await _conversation(db, world.editor, world.acme)


# --- Proposing and applying ------------------------------------------------------------


async def test_a_page_is_created_only_when_the_person_confirms(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    source = await create_page(world.editor, world.general, "Source", level_rank=10)
    proposed = await _propose(
        world.editor,
        conversation,
        "create_page",
        {"project_id": world.general, "title": "Summary", "markdown": "# Summary\n\nDone."},
        [(Page, uuid.UUID(source["id"]))],
    )

    assert "NOT applied" in proposed.text
    assert str(proposed.proposal.id) in proposed.text
    assert await _page_ids(db, "Summary") == []
    preview = proposed.proposal.preview
    assert preview["action"] == "create"
    assert preview["project"]["id"] == world.general
    assert preview["level"]["rank"] == 10
    assert preview["readers"]["total"] >= 1

    listed = await world.editor.client.get(f"/ask/conversations/{conversation.id}/proposals")
    assert listed.status_code == 200, listed.text
    [shown] = listed.json()
    assert (shown["status"], shown["restricted"]) == ("pending", False)
    assert shown["arguments"]["markdown"] == "# Summary\n\nDone."
    assert shown["editable"] == ["project", "level", "title"]
    assert "reader_ids" not in shown["preview"]

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 200, response.text
    applied = response.json()
    assert applied["status"] == "applied"
    [page_id] = await _page_ids(db, "Summary")
    assert applied["result"]["page"]["id"] == str(page_id)
    assert applied["result"]["page"]["version"] >= 1
    assert "title" not in applied["result"]["page"]
    page = await db.get_one(Page, page_id)
    assert page.level_rank == 10
    agents = set(
        await db.scalars(
            select(PageRevision.agent).where(
                PageRevision.page_id == page_id, PageRevision.label.is_not(None)
            )
        )
    )
    assert agents == {PageRevisionAgent.ASSISTANT}
    [entry] = await db.scalars(select(AuditEvent).where(AuditEvent.action == "assistant.write"))
    assert entry.details["proposal_id"] == str(proposed.proposal.id)
    assert entry.details["conversation_id"] == str(conversation.id)
    assert entry.details["tool"] == "create_page"
    assert entry.actor_user_id == world.editor.id

    again = await _apply(world.editor, conversation, proposed.proposal.id)
    assert again.status_code == 409
    assert again.json()["code"] == "ask.proposal_not_pending"


async def test_the_preview_counts_readers_from_owner_to_viewer(
    world: World, conversation: AskConversation
) -> None:
    proposed = await _propose(
        world.editor,
        conversation,
        "create_page",
        {"project_id": world.general, "title": "Summary", "level_rank": 10},
    )

    readers = proposed.proposal.preview["readers"]
    assert [entry["role"] for entry in readers["by_role"]] == ["owner", "admin", "editor"]


async def test_the_level_is_raised_to_the_highest_level_read(
    db: AsyncSession, world: World
) -> None:
    conversation = await _conversation(db, world.admin, world.acme)
    secret = await _note(db, world.admin, world.general, 20)
    proposed = await _propose(
        world.admin,
        conversation,
        "create_page",
        {"project_id": world.general, "title": "Digest", "level_rank": 0},
        [(MemoryItem, secret.id)],
    )

    assert proposed.proposal.level_floor == 20
    assert proposed.proposal.arguments["level_rank"] == 20
    assert proposed.proposal.preview["level"]["rank"] == 20

    response = await _apply(world.admin, conversation, proposed.proposal.id)
    assert response.status_code == 200, response.text
    [page_id] = await _page_ids(db, "Digest")
    assert (await db.get_one(Page, page_id)).level_rank == 20


async def test_a_page_is_changed_from_the_version_shown(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    page = await create_page(world.editor, world.general, "Plan", level_rank=10)
    await write_page(world.editor, page, "First draft")
    proposed = await _propose(
        world.editor,
        conversation,
        "update_page",
        {"id": page["id"], "markdown": "Second draft", "mode": "replace"},
        [(Page, uuid.UUID(page["id"]))],
    )
    preview = proposed.proposal.preview
    assert preview["action"] == "update"
    assert preview["current_markdown"] == "First draft"
    assert preview["target"] == {"kind": "page", "id": page["id"], "title": "Plan"}
    assert proposed.proposal.arguments["base_version"] == preview["base_version"]

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 200, response.text
    content = (await world.editor.client.get(f"/pages/{page['id']}/content")).json()
    assert content["text"].strip() == "Second draft"


async def test_a_page_changed_since_the_preview_makes_the_proposal_stale(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    page = await create_page(world.editor, world.general, "Plan", level_rank=10)
    await write_page(world.editor, page, "First draft")
    proposed = await _propose(
        world.editor,
        conversation,
        "update_page",
        {"id": page["id"], "markdown": "Second draft", "mode": "replace"},
        [(Page, uuid.UUID(page["id"]))],
    )
    await write_page(world.admin, page, "Someone else's draft")

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 409
    assert response.json()["code"] == "ask.proposal_outdated"
    assert response.json()["params"]["reason"] == "version"
    assert (await _stored(db, proposed.proposal.id)).status == "stale"
    content = (await world.editor.client.get(f"/pages/{page['id']}/content")).json()
    assert content["text"].strip() == "Someone else's draft"


async def test_favourite_proposal_keeps_the_level_of_its_inputs(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    source = await _note(db, world.editor, world.general, 10)
    with pytest.raises(proposals.ProposalRefused) as refused:
        await _propose(
            world.editor,
            conversation,
            "add_favourite",
            {"workspace_id": world.acme, "kind": "project", "target_id": world.general},
            [(MemoryItem, source.id)],
        )
    assert refused.value.params["reason"] == "level"


async def test_favourite_proposal_relies_only_on_inputs_of_the_pins_own_project(
    db: AsyncSession, api: Api, world: World, conversation: AskConversation
) -> None:
    """The pin is read by the person's scoped tokens, which may not reach another project."""
    ops = await api.create_project(world.owner, world.acme, "Ops")
    await add_to_project(world.owner, ops["id"], world.editor)
    elsewhere = await _note(db, world.editor, ops["id"], 0)
    here = await _note(db, world.editor, world.general, 0)
    arguments = {"workspace_id": world.acme, "kind": "project", "target_id": world.general}
    with pytest.raises(proposals.ProposalRefused) as refused:
        await _propose(
            world.editor, conversation, "add_favourite", arguments, [(MemoryItem, elsewhere.id)]
        )
    assert refused.value.params["reason"] == "project"
    await _propose(world.editor, conversation, "add_favourite", arguments, [(MemoryItem, here.id)])


async def test_public_conversation_inputs_cannot_select_a_page_pin(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    message = await post(world.editor, channel, "Pin the launch plan")
    await mirror_now(channel)
    mirror = (await items(db, channel))["day"]
    fact = await memory.create_fact(
        db, world.editor.principal, body="Launch plan", evidence_ids=[mirror.id]
    )
    await db.commit()
    page = await create_page(world.editor, world.general, "Launch plan", level_rank=0)
    principal = await _principal(world.editor, world.acme)
    for kind, source_id in [
        (SourceKind.CONVERSATION, uuid.UUID(channel["id"])),
        (SourceKind.MESSAGE, uuid.UUID(message["id"])),
        (SourceKind.ITEM, mirror.id),
        (SourceKind.ITEM, fact.id),
    ]:
        [row] = await readable_rows(db, principal, {kind: [source_id]})
        read = Provenance()
        read.add(row)
        with pytest.raises(proposals.ProposalRefused) as refused:
            await proposals.propose(
                db,
                principal,
                conversation,
                uuid.uuid4(),
                "add_favourite",
                {"workspace_id": world.acme, "kind": "page", "target_id": page["id"]},
                read,
            )
        assert refused.value.params["reason"] == "readers"


async def test_two_people_confirming_favourites_at_once_both_succeed(
    db: AsyncSession, world: World
) -> None:
    first = await _conversation(db, world.editor, world.acme)
    second = await _conversation(db, world.admin, world.acme)
    arguments = {"workspace_id": world.acme, "kind": "project", "target_id": world.general}
    for _ in range(5):
        one = await _propose(world.editor, first, "add_favourite", arguments)
        two = await _propose(world.admin, second, "add_favourite", arguments)
        results = await asyncio.gather(
            _apply(world.editor, first, one.proposal.id),
            _apply(world.admin, second, two.proposal.id),
        )
        assert [r.status_code for r in results] == [200, 200], [r.text for r in results]
        for actor in (world.editor, world.admin):
            await actor.client.delete(
                f"/workspaces/{world.acme}/favourites/project/{world.general}"
            )


async def test_rows_are_added_to_a_database(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    database = await create_database(world.editor, world.general, "Tasks")
    proposed = await _propose(
        world.editor,
        conversation,
        "create_rows",
        {"database_id": database["id"], "rows": [{"title": "Call Ada"}, {"title": "Ship"}]},
    )
    preview = proposed.proposal.preview
    assert preview["target"]["kind"] == "database"
    assert preview["title"] == "Tasks"
    assert await _page_ids(db, "Call Ada") == []

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 200, response.text
    assert len(response.json()["result"]["rows"]) == 2
    [row_id] = await _page_ids(db, "Call Ada")
    created = response.json()["result"]["rows"]
    link = content.row_link(uuid.UUID(database["id"]), row_id)
    assert {
        "id": str(row_id),
        "uri": f"syna://page/{row_id}",
        "link": link,
        "version": 0,
    } in created


async def test_a_row_edited_since_the_preview_makes_the_proposal_stale(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    database = await create_database(world.editor, world.general, "Tasks")
    points = await add_property(world.editor, database, "Points", "number")
    row = await create_row(world.editor, database, "Ship", values={points["id"]: 1})
    proposed = await _propose(
        world.editor,
        conversation,
        "update_row",
        {"row_id": row["id"], "values": {"Points": 2}},
    )
    assert proposed.proposal.arguments["base_version"] == 0
    await update_row(world.editor, row, {points["id"]: 5})

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 409
    assert (await _stored(db, proposed.proposal.id)).status == "stale"
    assert (await get_row(world.editor, row))["values"][points["id"]] == 5


async def test_a_null_status_takes_the_default_when_rows_come_from_a_proposal(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    database = await create_database(world.editor, world.general, "Pipeline")
    status = await add_property(
        world.editor, database, "Stage", "status", options=[{"name": "Open"}, {"name": "Closed"}]
    )
    proposed = await _propose(
        world.editor,
        conversation,
        "create_rows",
        {"database_id": database["id"], "rows": [{"title": "Empty", "values": {"Stage": None}}]},
    )

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 200, response.text
    [created] = response.json()["result"]["rows"]
    row = await get_row(world.editor, created)
    assert row["values"][status["id"]] is not None


async def test_a_page_goes_to_the_trash_with_what_is_under_it(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    page = await create_page(world.editor, world.general, "Old", level_rank=10)
    await create_page(world.editor, world.general, "Older", parent_id=page["id"])
    proposed = await _propose(world.editor, conversation, "trash_page", {"id": page["id"]})
    preview = proposed.proposal.preview
    assert preview["action"] == "trash"
    assert preview["trashed"] == {"rows": []}
    assert (await db.get_one(Page, uuid.UUID(page["id"]))).trashed_at is None

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 200, response.text
    trashed = await db.scalars(
        select(Page.trashed_at)
        .where(Page.title.in_(["Old", "Older"]))
        .execution_options(populate_existing=True)
    )
    assert all(at is not None for at in trashed)
    # In the trash, the person still reads it: the proposal is shown.
    [shown] = (
        await world.editor.client.get(f"/ask/conversations/{conversation.id}/proposals")
    ).json()
    assert (shown["status"], shown["restricted"]) == ("applied", False)


async def test_a_trash_preview_counts_nothing_that_may_later_be_out_of_reach(
    world: World, conversation: AskConversation
) -> None:
    page = await create_page(world.editor, world.general, "Old", level_rank=10)
    child = await create_page(world.editor, world.general, "Older", parent_id=page["id"])
    await _propose(world.editor, conversation, "trash_page", {"id": page["id"]})
    raised = await world.owner.client.put(f"/pages/{child['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text

    [shown] = (
        await world.editor.client.get(f"/ask/conversations/{conversation.id}/proposals")
    ).json()

    assert (shown["status"], shown["restricted"]) == ("pending", False)
    assert shown["preview"]["trashed"] == {"rows": []}


async def test_a_trash_proposal_keeps_hidden_branches(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    page = await create_page(world.editor, world.general, "Old", level_rank=10)
    child = await create_page(
        world.admin, world.general, "Hidden", parent_id=page["id"], level_rank=20
    )
    proposed = await _propose(world.editor, conversation, "trash_page", {"id": page["id"]})
    assert child["id"] not in str(proposed.proposal.preview)
    response = await _apply(world.editor, conversation, proposed.proposal.id)
    assert response.status_code == 200
    remaining = await db.get_one(Page, uuid.UUID(child["id"]))
    assert remaining.trashed_at is None
    assert remaining.parent_id is None


async def test_an_applied_trash_keeps_no_count_of_what_went_with_it(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    page = await create_page(world.editor, world.general, "Old", level_rank=10)
    await create_page(world.editor, world.general, "Older", parent_id=page["id"])
    proposed = await _propose(world.editor, conversation, "trash_page", {"id": page["id"]})

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 200, response.text
    assert "trashed_pages" not in response.json()["result"]
    assert "trashed_pages" not in (await _stored(db, proposed.proposal.id)).result


async def test_rows_and_whiteboards_go_to_the_trash(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    database = await create_database(world.editor, world.general, "Tasks")
    row = await create_row(world.editor, database, "Stale task")
    board = (
        await world.editor.client.post(
            f"/projects/{world.general}/whiteboards", json={"title": "Sketch"}
        )
    ).json()
    rows = await _propose(
        world.editor,
        conversation,
        "trash_rows",
        {"database_id": database["id"], "row_ids": [row["id"]]},
    )
    sketch = await _propose(
        world.editor, conversation, "trash_whiteboard", {"whiteboard_id": board["id"]}
    )
    assert rows.proposal.preview["trashed"]["rows"] == [{"id": row["id"], "name": "Stale task"}]
    assert sketch.proposal.preview["target"]["kind"] == "whiteboard"

    for proposed in (rows, sketch):
        response = await _apply(world.editor, conversation, proposed.proposal.id)
        assert response.status_code == 200, response.text

    assert (await db.get_one(Page, uuid.UUID(row["id"]))).trashed_at is not None
    trashed = await db.scalar(
        select(Whiteboard.trashed_at).where(Whiteboard.id == uuid.UUID(board["id"]))
    )
    assert trashed is not None


async def test_a_message_is_posted_in_a_channel(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    proposed = await _propose(
        world.editor,
        conversation,
        "post_message",
        {"conversation_id": channel["id"], "text": "Launch moved to Friday."},
    )
    preview = proposed.proposal.preview
    assert preview["action"] == "post"
    assert preview["target"] == {"kind": "conversation", "id": channel["id"], "title": "launch"}
    assert preview["readers"]["total"] >= 1

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 200, response.text
    bodies = await db.scalars(
        select(Message.body).where(Message.conversation_id == uuid.UUID(channel["id"]))
    )
    assert "Launch moved to Friday." in list(bodies)


@pytest.mark.parametrize("by", ["person", "retention"])
async def test_a_proposal_keeps_no_text_of_a_deleted_message(
    db: AsyncSession, world: World, conversation: AskConversation, by: str
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    read = await post(world.editor, channel, "It slips to Friday.")
    posted = (
        await _propose(
            world.editor,
            conversation,
            "post_message",
            {"conversation_id": channel["id"], "text": "Launch moved to Friday."},
        )
    ).proposal.id
    assert (await _apply(world.editor, conversation, posted)).is_success
    told = await db.scalar(select(Message.id).where(Message.body == "Launch moved to Friday."))
    principal = await _principal(world.editor, world.acme)
    async with SessionLocal() as session:
        turn = Provenance()
        turn.add(
            *await readable_rows(session, principal, {SourceKind.MESSAGE: [uuid.UUID(read["id"])]})
        )
        assert len(turn.sources) == 1
        waiting = await proposals.propose(
            session,
            principal,
            conversation,
            uuid.uuid4(),
            "create_page",
            {"project_id": world.general, "title": "Friday", "markdown": "It slips to Friday."},
            turn,
        )
        await session.commit()
    waiting = waiting.proposal.id
    for message_id in (read["id"], str(told)):
        if by == "person":
            gone = await world.editor.client.delete(f"/messages/{message_id}")
            assert gone.is_success, gone.text
            continue
        async with SessionLocal() as session:
            place = await session.get(Conversation, uuid.UUID(channel["id"]), with_for_update=True)
            await expunge(session, place, [uuid.UUID(message_id)], droppable=true())
            await session.commit()
    for proposal_id, state in ((posted, "applied"), (waiting, "stale")):
        stored = await _stored(db, proposal_id)
        assert (stored.status, stored.arguments, stored.preview) == (state, {}, {})
    listed = await world.editor.client.get(f"/ask/conversations/{conversation.id}/proposals")
    assert listed.status_code == 200, listed.text
    assert {entry["restricted"] for entry in listed.json()} == {True}
    refused = await _apply(world.editor, conversation, waiting)
    assert (refused.status_code, refused.json()["code"]) == (409, "ask.proposal_not_pending")


async def test_the_preview_names_the_evidence_of_a_fact_and_the_thread_of_a_reply(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    evidence = await _note(db, world.editor, world.general, 10)
    fact = await _propose(
        world.editor,
        conversation,
        "add_fact",
        {"text": "The launch is on Friday.", "evidence_ids": [str(evidence.id)]},
    )
    channel = await create_channel(world.editor, world.general, "launch")
    root = await post(world.owner, channel, "When is the launch?")
    reply = await _propose(
        world.editor,
        conversation,
        "post_message",
        {"conversation_id": channel["id"], "text": "Friday.", "thread_root_id": root["id"]},
    )

    assert fact.proposal.preview["evidence"] == [{"id": str(evidence.id), "name": "Source"}]
    thread = reply.proposal.preview["thread"]
    assert (thread["id"], thread["author"]) == (root["id"], "Olivia Owner")
    with pytest.raises(proposals.ProposalRefused):
        await _propose(
            world.editor,
            conversation,
            "post_message",
            {"conversation_id": channel["id"], "text": "x", "thread_root_id": str(uuid.uuid4())},
        )


async def test_a_reply_to_a_reply_names_the_thread_it_goes_in(
    world: World, conversation: AskConversation
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    root = await post(world.owner, channel, "When is the launch?")
    reply = await post(world.admin, channel, "Not decided.", thread_root_id=root["id"])

    proposed = await _propose(
        world.editor,
        conversation,
        "post_message",
        {"conversation_id": channel["id"], "text": "Friday.", "thread_root_id": reply["id"]},
    )

    thread = proposed.proposal.preview["thread"]
    assert (thread["id"], thread["author"]) == (root["id"], "Olivia Owner")


async def test_a_reply_goes_in_a_thread_whose_first_message_was_deleted(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    """Posting accepts a thread whose first message was deleted while it has replies: so does
    proposing, naming no author."""
    channel = await create_channel(world.editor, world.general, "launch")
    root = await post(world.owner, channel, "When is the launch?")
    await post(world.admin, channel, "Not decided.", thread_root_id=root["id"])
    await db.execute(
        update(Message)
        .where(Message.id == uuid.UUID(root["id"]))
        .values(deleted_at=datetime.now(UTC), body="")
    )
    await db.commit()

    proposed = await _propose(
        world.editor,
        conversation,
        "post_message",
        {"conversation_id": channel["id"], "text": "Friday.", "thread_root_id": root["id"]},
    )

    thread = proposed.proposal.preview["thread"]
    assert (thread["id"], thread["author"]) == (root["id"], None)
    response = await _apply(world.editor, conversation, proposed.proposal.id)
    assert response.status_code == 200, response.text


async def test_a_change_up_to_the_write_stops_it(
    db: AsyncSession,
    world: World,
    conversation: AskConversation,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The inputs are checked once more inside the write's own call: a change between the
    confirmation's checks and the write is seen there."""
    source = await create_page(world.owner, world.general, "Source", level_rank=10)
    proposed = await _propose(
        world.editor,
        conversation,
        "create_page",
        {"project_id": world.general, "title": "Summary"},
        [(Page, uuid.UUID(source["id"]))],
    )
    checked = proposals._sources_changed
    calls = []

    def raised_after_first_check(stored, rechecked) -> bool:
        calls.append(True)
        return checked(stored, rechecked) if len(calls) > 1 else False

    monkeypatch.setattr(proposals, "_sources_changed", raised_after_first_check)
    await db.execute(update(Page).where(Page.id == uuid.UUID(source["id"])).values(level_rank=20))
    await db.commit()

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert len(calls) == 2
    assert response.status_code == 409
    assert response.json()["code"] == "ask.proposal_outdated"
    assert (await _stored(db, proposed.proposal.id)).status == "stale"
    assert await _page_ids(db, "Summary") == []
    assert (
        list(await db.scalars(select(AuditEvent).where(AuditEvent.action == "assistant.write")))
        == []
    )


async def _changed_before_the_write(monkeypatch: pytest.MonkeyPatch, *statements) -> None:
    """Run ``statements`` after the confirmation's checks, right before the write's call."""
    from syna.mcp import invoke as mcp_invoke

    original = mcp_invoke.invoke

    async def changed_first(*args, **kwargs):
        async with SessionLocal() as session:
            for statement in statements:
                await session.execute(statement)
            await session.commit()
        return await original(*args, **kwargs)

    monkeypatch.setattr(mcp_invoke, "invoke", changed_first)


async def test_a_target_lowered_up_to_the_write_takes_nothing(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The target is resolved again inside the write's call: rows would take the level of a
    database lowered meanwhile, below what they were derived from."""
    conversation = await _conversation(db, world.admin, world.acme)
    source = await create_page(world.admin, world.general, "Source", level_rank=20)
    database = await create_database(world.admin, world.general, "Plans", level_rank=20)
    proposed = await _propose(
        world.admin,
        conversation,
        "create_rows",
        {"database_id": database["id"], "rows": [{"title": "Derived"}]},
        [(Page, uuid.UUID(source["id"]))],
    )
    await _changed_before_the_write(
        monkeypatch,
        update(Page).where(Page.id == uuid.UUID(database["id"])).values(level_rank=0),
    )

    response = await _apply(world.admin, conversation, proposed.proposal.id)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "ask.proposal_outdated"
    assert (await _stored(db, proposed.proposal.id)).status == "stale"
    assert await _page_ids(db, "Derived") == []


async def test_more_readers_up_to_the_write_stop_it(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Who reads the target is read again inside the write's call: a private project opened
    to the workspace after the confirmation's checks gets nothing."""
    conversation = await _conversation(db, world.admin, world.acme)
    proposed = await _propose(
        world.admin,
        conversation,
        "create_page",
        {"project_id": world.secret, "title": "Board notes", "level_rank": 10},
    )
    await _changed_before_the_write(
        monkeypatch,
        update(Project)
        .where(Project.id == uuid.UUID(world.secret))
        .values(visibility=ProjectVisibility.WORKSPACE),
    )

    response = await _apply(world.admin, conversation, proposed.proposal.id)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "ask.proposal_outdated"
    assert await _page_ids(db, "Board notes") == []


def _changed_in_the_write(monkeypatch: pytest.MonkeyPatch, tool: str, *statements) -> None:
    """Run ``statements`` inside the write's call, once its own checks passed and before the
    tool stores anything."""
    from syna.mcp import tools

    spec = tools.TOOLS[tool]

    async def changed_first(call, args):
        async with SessionLocal() as session:
            for statement in statements:
                await session.execute(statement)
            await session.commit()
        return await spec.handler(call, args)

    monkeypatch.setitem(tools.TOOLS, tool, dataclasses.replace(spec, handler=changed_first))


async def test_someone_joining_a_group_inside_the_write_gets_nothing(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Who reads a conversation is read again when the message is stored."""
    conversation = await _conversation(db, world.editor, world.acme)
    group = await open_direct(world.editor, world.acme, world.owner, world.admin)
    proposed = await _propose(
        world.editor,
        conversation,
        "post_message",
        {"conversation_id": group["id"], "text": "The launch moved to Friday."},
    )
    _changed_in_the_write(
        monkeypatch,
        "post_message",
        insert(ConversationMember).values(
            workspace_id=uuid.UUID(world.acme),
            conversation_id=uuid.UUID(group["id"]),
            user_id=world.viewer.id,
            notify=NotifyLevel.ALL,
        ),
    )

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "ask.proposal_outdated"
    bodies = await db.scalars(
        select(Message.body).where(Message.conversation_id == uuid.UUID(group["id"]))
    )
    assert "The launch moved to Friday." not in list(bodies)


async def test_a_source_project_made_private_inside_the_write_stops_it(
    db: AsyncSession, api: Api, world: World
) -> None:
    """A write waits for a pending visibility change and checks where its inputs may go."""
    ops = await api.create_project(world.owner, world.acme, "Ops")
    await add_to_project(world.owner, ops["id"], world.editor)
    source = await create_page(world.owner, ops["id"], "Runbook", level_rank=10)
    conversation = await _conversation(db, world.editor, world.acme)
    proposed = await _propose(
        world.editor,
        conversation,
        "create_page",
        {"project_id": world.general, "title": "Summary", "level_rank": 10},
        [(Page, uuid.UUID(source["id"]))],
    )
    async with SessionLocal() as changing:
        await changing.execute(
            update(Project)
            .where(Project.id == uuid.UUID(ops["id"]))
            .values(visibility=ProjectVisibility.PRIVATE)
        )
        applying = asyncio.create_task(_apply(world.editor, conversation, proposed.proposal.id))
        await wait_until_blocked(applying)
        assert not applying.done()
        await changing.commit()
    response = await applying

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "ask.proposal_outdated"
    assert await _page_ids(db, "Summary") == []


async def test_a_message_derived_from_a_project_keeps_it_from_turning_private_until_posted(
    db: AsyncSession, api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The visibility of a source's project is checked when the message is stored, and stays
    as it was until it is: a change of it waits for the post."""
    from syna.mcp import tools

    ops = await api.create_project(world.owner, world.acme, "Ops")
    await add_to_project(world.owner, ops["id"], world.editor)
    source = await create_page(world.owner, ops["id"], "Runbook", level_rank=10)
    direct = await open_direct(world.editor, world.acme, world.owner)
    conversation = await _conversation(db, world.editor, world.acme)
    proposed = await _propose(
        world.editor,
        conversation,
        "post_message",
        {"conversation_id": direct["id"], "text": "The runbook changed."},
        [(Page, uuid.UUID(source["id"]))],
    )
    spec = tools.TOOLS["post_message"]
    probed: list[str] = []

    async def probe_first(call, args):
        async with SessionLocal() as session:
            try:
                await session.execute(
                    select(Project.id)
                    .where(Project.id == uuid.UUID(ops["id"]))
                    .with_for_update(nowait=True)
                )
                probed.append("free")
            except OperationalError:
                probed.append("locked")
            await session.rollback()
        return await spec.handler(call, args)

    monkeypatch.setitem(tools.TOOLS, "post_message", dataclasses.replace(spec, handler=probe_first))

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 200, response.text
    assert probed == ["locked"]


async def test_a_project_member_added_as_the_write_is_stored_waits_for_it_or_stops_it(
    db: AsyncSession, world: World
) -> None:
    """Who reads the target stays as the write compared it until the write commits: a project
    membership added in the same instant either waits for the write or is seen by it. Here
    it is added first and held open: the write waits for it, then sees one more reader and
    stores nothing."""
    conversation = await _conversation(db, world.admin, world.acme)
    proposed = await _propose(
        world.admin,
        conversation,
        "create_page",
        {"project_id": world.secret, "title": "Board notes", "level_rank": 10},
    )
    manager = ProjectAccess(
        world.owner.id,
        uuid.UUID(world.acme),
        uuid.UUID(world.secret),
        Role.OWNER,
        UNLIMITED_CLEARANCE,
    )
    async with SessionLocal() as adding:
        await workspaces.add_project_member(adding, manager, world.editor.id, None)
        applying = asyncio.create_task(_apply(world.admin, conversation, proposed.proposal.id))
        await wait_until_blocked(applying)
        assert not applying.done()
        await adding.commit()
    response = await applying

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "ask.proposal_outdated"
    assert (await _stored(db, proposed.proposal.id)).status == "stale"
    assert await _page_ids(db, "Board notes") == []


async def test_a_clearance_raised_as_the_write_is_stored_waits_for_it_or_stops_it(
    db: AsyncSession, world: World
) -> None:
    """A clearance raised in the same instant as the write, held open: the write waits for
    it, then sees the reader it adds and stores nothing."""
    conversation = await _conversation(db, world.editor, world.acme)
    proposed = await _propose(
        world.editor,
        conversation,
        "create_page",
        {"project_id": world.general, "title": "Launch plan", "level_rank": 10},
    )
    owner = WorkspaceAccess(world.owner.id, uuid.UUID(world.acme), Role.OWNER, UNLIMITED_CLEARANCE)
    async with SessionLocal() as raising:
        await workspaces.update_member(
            raising, owner, world.viewer.id, role=None, clearance_rank=10, status=None
        )
        applying = asyncio.create_task(_apply(world.editor, conversation, proposed.proposal.id))
        await wait_until_blocked(applying)
        assert not applying.done()
        await raising.commit()
    response = await applying

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "ask.proposal_outdated"
    assert await _page_ids(db, "Launch plan") == []


async def test_a_member_added_after_the_write_took_its_locks_waits_for_it(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other way round: the write holds who reads the target, and a project membership
    added meanwhile waits until the write is stored, with the readers it confirmed."""
    from syna.mcp import tools

    conversation = await _conversation(db, world.admin, world.acme)
    proposed = await _propose(
        world.admin,
        conversation,
        "create_page",
        {"project_id": world.secret, "title": "Board notes", "level_rank": 10},
    )
    manager = ProjectAccess(
        world.owner.id,
        uuid.UUID(world.acme),
        uuid.UUID(world.secret),
        Role.OWNER,
        UNLIMITED_CLEARANCE,
    )
    spec = tools.TOOLS["create_page"]
    adding: list[asyncio.Task] = []

    async def add_then_write(call, args):
        async def add() -> None:
            async with SessionLocal() as session:
                await workspaces.add_project_member(session, manager, world.editor.id, None)
                await session.commit()

        adding.append(asyncio.create_task(add()))
        await wait_until_blocked(adding[0])
        assert not adding[0].done()
        return await spec.handler(call, args)

    monkeypatch.setitem(
        tools.TOOLS, "create_page", dataclasses.replace(spec, handler=add_then_write)
    )

    response = await _apply(world.admin, conversation, proposed.proposal.id)
    await adding[0]

    assert response.status_code == 200, response.text
    assert len(await _page_ids(db, "Board notes")) == 1


async def test_signing_in_does_not_wait_for_a_write_that_holds_who_reads(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write holds the memberships of the workspace, not the accounts of its people: the
    password of another member is checked, and their account locked, without waiting for it."""
    from syna.mcp import tools

    conversation = await _conversation(db, world.admin, world.acme)
    proposed = await _propose(
        world.admin,
        conversation,
        "create_page",
        {"project_id": world.general, "title": "Board notes", "level_rank": 10},
    )
    spec = tools.TOOLS["create_page"]
    signed_in: list[uuid.UUID | None] = []

    async def sign_in_then_write(call, args):
        async with SessionLocal() as session:
            user = await asyncio.wait_for(
                auth_service.check_password(session, world.editor.email, PASSWORD), timeout=5
            )
            signed_in.append(None if user is None else user.id)
            await session.rollback()
        return await spec.handler(call, args)

    monkeypatch.setitem(
        tools.TOOLS, "create_page", dataclasses.replace(spec, handler=sign_in_then_write)
    )

    response = await _apply(world.admin, conversation, proposed.proposal.id)

    assert response.status_code == 200, response.text
    assert signed_in == [world.editor.id]


async def test_an_account_reactivated_as_the_write_is_stored_waits_for_it(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A member whose account is off is not a reader; reactivated while the write holds who
    reads the target, they wait until it is stored with the readers it confirmed."""
    from syna.mcp import tools

    await instance_users.update_user(db, world.editor.id, is_active=False, is_instance_admin=None)
    await db.commit()
    conversation = await _conversation(db, world.admin, world.acme)
    proposed = await _propose(
        world.admin,
        conversation,
        "create_page",
        {"project_id": world.general, "title": "Board notes", "level_rank": 10},
    )
    spec = tools.TOOLS["create_page"]
    reactivating: list[asyncio.Task] = []

    async def reactivate_then_write(call, args):
        async def reactivate() -> None:
            async with SessionLocal() as session:
                await instance_users.update_user(
                    session, world.editor.id, is_active=True, is_instance_admin=None
                )
                await session.commit()

        reactivating.append(asyncio.create_task(reactivate()))
        await wait_until_blocked(reactivating[0])
        assert not reactivating[0].done()
        return await spec.handler(call, args)

    monkeypatch.setitem(
        tools.TOOLS, "create_page", dataclasses.replace(spec, handler=reactivate_then_write)
    )

    response = await _apply(world.admin, conversation, proposed.proposal.id)
    await reactivating[0]

    assert response.status_code == 200, response.text
    assert len(await _page_ids(db, "Board notes")) == 1


# --- What the person may change -----------------------------------------------------------


async def test_the_person_may_raise_the_level_and_rename(db: AsyncSession, world: World) -> None:
    conversation = await _conversation(db, world.admin, world.acme)
    source = await _note(db, world.admin, world.general, 10)
    proposed = await _propose(
        world.admin,
        conversation,
        "create_page",
        {"project_id": world.general, "title": "Digest"},
        [(MemoryItem, source.id)],
    )

    response = await _apply(
        world.admin, conversation, proposed.proposal.id, level_rank=20, title="Weekly digest"
    )

    assert response.status_code == 200, response.text
    [page_id] = await _page_ids(db, "Weekly digest")
    assert (await db.get_one(Page, page_id)).level_rank == 20


async def test_a_fact_is_derived_from_its_evidence_too(db: AsyncSession, world: World) -> None:
    conversation = await _conversation(db, world.admin, world.acme)
    evidence = await _note(db, world.admin, world.general, 20)
    proposed = await _propose(
        world.admin, conversation, "add_fact", {"text": "It holds.", "evidence_ids": [evidence.id]}
    )

    stored = Provenance.load(proposed.proposal.provenance)
    assert ("memory_item", evidence.id) in {(kind.value, id) for kind, id in stored.sources}
    assert proposed.proposal.level_floor == 20

    await db.execute(update(MemoryItem).where(MemoryItem.id == evidence.id).values(level_rank=30))
    await db.commit()
    response = await _apply(world.admin, conversation, proposed.proposal.id)
    assert response.status_code == 409
    assert response.json()["code"] == "ask.proposal_outdated"


async def test_the_level_cannot_go_below_the_floor(db: AsyncSession, world: World) -> None:
    conversation = await _conversation(db, world.admin, world.acme)
    source = await _note(db, world.admin, world.general, 10)
    proposed = await _propose(
        world.admin,
        conversation,
        "create_page",
        {"project_id": world.general, "title": "Digest"},
        [(MemoryItem, source.id)],
    )

    response = await _apply(world.admin, conversation, proposed.proposal.id, level_rank=0)

    assert response.status_code == 422
    assert response.json()["code"] == "ask.proposal_level_below_floor"
    assert response.json()["params"]["level_floor"] == 10
    assert (await _stored(db, proposed.proposal.id)).status == "pending"
    assert await _page_ids(db, "Digest") == []


async def test_a_field_the_tool_does_not_take_cannot_be_changed(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    page = await create_page(world.editor, world.general, "Old", level_rank=10)
    proposed = await _propose(world.editor, conversation, "trash_page", {"id": page["id"]})

    response = await _apply(world.editor, conversation, proposed.proposal.id, level_rank=20)

    assert response.status_code == 422
    assert response.json()["code"] == "ask.proposal_edit_invalid"


async def test_a_wider_project_shows_the_new_preview_before_it_is_written(
    db: AsyncSession, world: World
) -> None:
    conversation = await _conversation(db, world.owner, world.acme)
    source = await _note(db, world.owner, world.general, 10)
    proposed = await _propose(
        world.owner,
        conversation,
        "create_page",
        {"project_id": world.secret, "title": "Digest"},
        [(MemoryItem, source.id)],
    )
    shown_total = proposed.proposal.preview["readers"]["total"]

    response = await _apply(
        world.owner, conversation, proposed.proposal.id, project_id=world.general
    )

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "ask.proposal_stale"
    assert body["params"]["preview"]["project"]["id"] == world.general
    assert body["params"]["preview"]["readers"]["total"] > shown_total
    assert "reader_ids" not in body["params"]["preview"]
    assert await _page_ids(db, "Digest") == []
    assert (await _stored(db, proposed.proposal.id)).status == "pending"

    confirmed = await _apply(
        world.owner, conversation, proposed.proposal.id, project_id=world.general
    )

    assert confirmed.status_code == 200, confirmed.text
    [page_id] = await _page_ids(db, "Digest")
    assert (await db.get_one(Page, page_id)).project_id == uuid.UUID(world.general)


# --- Checked again ----------------------------------------------------------------------------


async def test_nothing_is_written_when_an_input_is_no_longer_readable(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    source = await create_page(world.owner, world.general, "Source", level_rank=10)
    proposed = await _propose(
        world.editor,
        conversation,
        "create_page",
        {"project_id": world.general, "title": "Summary"},
        [(Page, uuid.UUID(source["id"]))],
    )
    # Raised above the editor's clearance.
    await db.execute(update(Page).where(Page.id == uuid.UUID(source["id"])).values(level_rank=20))
    await db.commit()

    listed = (
        await world.editor.client.get(f"/ask/conversations/{conversation.id}/proposals")
    ).json()
    [shown] = listed
    assert shown["restricted"] is True
    assert (shown["arguments"], shown["preview"], shown["result"]) == (None, None, None)

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 409
    assert response.json()["code"] == "ask.proposal_outdated"
    assert response.json()["params"]["reason"] == "sources"
    assert (await _stored(db, proposed.proposal.id)).status == "stale"
    assert await _page_ids(db, "Summary") == []


async def test_a_target_below_what_was_read_cannot_be_proposed(
    db: AsyncSession, world: World
) -> None:
    conversation = await _conversation(db, world.admin, world.acme)
    secret = await _note(db, world.admin, world.general, 20)
    page = await create_page(world.admin, world.general, "Public", level_rank=0)

    with pytest.raises(proposals.ProposalRefused) as refused:
        await _propose(
            world.admin,
            conversation,
            "update_page",
            {"id": page["id"], "markdown": "Secret things", "mode": "append"},
            [(MemoryItem, secret.id)],
        )

    assert refused.value.code == "ask.target_refused"
    assert refused.value.params["reason"] == "level"


@pytest.mark.parametrize(
    "tool", ["move_page", "restore_page", "delete_message", "create_database", "purge_page", "ask"]
)
async def test_writes_outside_the_proposable_set_are_refused(
    world: World, conversation: AskConversation, tool: str
) -> None:
    with pytest.raises(proposals.ProposalRefused) as refused:
        await _propose(world.editor, conversation, tool, {"id": str(uuid.uuid4())})

    assert refused.value.code == "tool.not_proposable"


async def test_invalid_arguments_are_refused(world: World, conversation: AskConversation) -> None:
    with pytest.raises(proposals.ProposalRefused) as refused:
        await _propose(world.editor, conversation, "create_page", {"title": "No project"})

    assert refused.value.code == "request.invalid"


# --- Who may confirm ------------------------------------------------------------------------


async def test_a_token_cannot_confirm(
    api: Api, world: World, conversation: AskConversation
) -> None:
    proposed = await _propose(
        world.editor, conversation, "create_note", {"project_id": world.general, "text": "x"}
    )
    client, _ = await api.token(world.editor)

    for action in ("apply", "discard"):
        response = await client.post(_url(conversation, proposed.proposal.id, action))
        assert response.status_code == 403
        assert response.json()["code"] == "auth.session_required"
    listed = await client.get(f"/ask/conversations/{conversation.id}/proposals")
    assert listed.status_code == 403


async def test_another_person_cannot_confirm(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    proposed = await _propose(
        world.editor, conversation, "create_note", {"project_id": world.general, "text": "x"}
    )

    response = await _apply(world.admin, conversation, proposed.proposal.id)

    assert response.status_code == 404
    assert (await _stored(db, proposed.proposal.id)).status == "pending"
    listed = await world.admin.client.get(f"/ask/conversations/{conversation.id}/proposals")
    assert listed.status_code == 404


# --- Expiry and discarding --------------------------------------------------------------------


async def test_an_expired_proposal_cannot_be_applied(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    proposed = await _propose(
        world.editor, conversation, "create_note", {"project_id": world.general, "text": "x"}
    )
    await db.execute(
        update(AskProposal)
        .where(AskProposal.id == proposed.proposal.id)
        .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db.commit()

    [shown] = (
        await world.editor.client.get(f"/ask/conversations/{conversation.id}/proposals")
    ).json()
    assert shown["status"] == "expired"
    assert shown["editable"] == []

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 409
    assert response.json()["code"] == "ask.proposal_expired"
    assert (await _stored(db, proposed.proposal.id)).status == "expired"


async def test_a_discarded_proposal_is_never_applied(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    proposed = await _propose(
        world.editor, conversation, "create_note", {"project_id": world.general, "text": "x"}
    )

    discarded = await world.editor.client.post(_url(conversation, proposed.proposal.id, "discard"))

    assert discarded.status_code == 200, discarded.text
    assert discarded.json()["status"] == "discarded"
    response = await _apply(world.editor, conversation, proposed.proposal.id)
    assert response.status_code == 409
    assert response.json()["code"] == "ask.proposal_not_pending"
    assert response.json()["params"]["status"] == "discarded"


async def test_discarding_shows_only_the_status_once_the_target_is_out_of_reach(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    page = await create_page(world.editor, world.general, "Plan", level_rank=10)
    await write_page(world.editor, page, "Hire two engineers")
    proposed = await _propose(
        world.editor,
        conversation,
        "update_page",
        {"id": page["id"], "markdown": "Hire three engineers", "mode": "replace"},
        [(Page, uuid.UUID(page["id"]))],
    )
    raised = await world.owner.client.put(f"/pages/{page['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text

    response = await world.editor.client.post(_url(conversation, proposed.proposal.id, "discard"))

    assert response.status_code == 200, response.text
    shown = response.json()
    assert (shown["status"], shown["restricted"]) == ("discarded", True)
    assert (shown["arguments"], shown["preview"], shown["result"]) == (None, None, None)
    assert "engineers" not in response.text


async def test_a_stopped_turn_discards_what_it_proposed(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    stopped, other = uuid.uuid4(), uuid.uuid4()
    first = await _propose(
        world.editor,
        conversation,
        "create_note",
        {"project_id": world.general, "text": "x"},
        turn_id=stopped,
    )
    kept = await _propose(
        world.editor,
        conversation,
        "create_note",
        {"project_id": world.general, "text": "y"},
        turn_id=other,
    )

    discarded = await proposals.discard_pending_of_turn(db, world.editor.id, stopped)
    await db.commit()

    assert discarded == [first.proposal.id]
    assert (await _stored(db, first.proposal.id)).status == "discarded"
    assert (await _stored(db, kept.proposal.id)).status == "pending"


async def test_a_row_renamed_through_its_page_since_the_preview_makes_a_rename_stale(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    database = await create_database(world.editor, world.general, "Tasks")
    row = await create_row(world.editor, database, "Ship")
    proposed = await _propose(
        world.editor, conversation, "update_row", {"row_id": row["id"], "title": "Ship it"}
    )
    renamed = await world.editor.client.patch(f"/pages/{row['id']}", json={"title": "Launch"})
    assert renamed.status_code == 200, renamed.text

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 409
    assert (await _stored(db, proposed.proposal.id)).status == "stale"
    assert (await world.editor.client.get(f"/pages/{row['id']}")).json()["title"] == "Launch"


async def test_a_saved_row_update_keeps_no_row_its_two_way_relation_changed(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    projects = await create_database(world.editor, world.general, "Projects")
    tasks = await create_database(world.editor, world.general, "Tasks")
    relation = await add_property(
        world.editor,
        tasks,
        "Project",
        "relation",
        database_id=projects["id"],
        two_way=True,
        related_property_name="Tasks",
    )
    alpha = await create_row(world.editor, projects, "Alpha")
    task = await create_row(world.editor, tasks, "Design", values={relation["id"]: [alpha["id"]]})
    proposed = await _propose(
        world.editor, conversation, "update_row", {"row_id": task["id"], "values": {"Project": []}}
    )

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 200, response.text
    assert alpha["id"] not in str(response.json()["result"])
    # The removed project goes out of the person's reach; the edited row stays readable.
    await db.execute(update(Page).where(Page.id == uuid.UUID(alpha["id"])).values(level_rank=20))
    await db.commit()
    [shown] = (
        await world.editor.client.get(f"/ask/conversations/{conversation.id}/proposals")
    ).json()
    assert (shown["status"], shown["restricted"]) == ("applied", False)
    assert alpha["id"] not in str(shown["result"])
    assert alpha["id"] not in str((await _stored(db, proposed.proposal.id)).result)


async def test_an_explicit_base_version_is_kept_when_the_row_changed_before_the_proposal(
    db: AsyncSession, world: World, conversation: AskConversation
) -> None:
    database = await create_database(world.editor, world.general, "Tasks")
    points = await add_property(world.editor, database, "Points", "number")
    row = await create_row(world.editor, database, "Ship", values={points["id"]: 1})
    await update_row(world.editor, row, {points["id"]: 5})
    proposed = await _propose(
        world.editor,
        conversation,
        "update_row",
        {"row_id": row["id"], "values": {"Points": 2}, "base_version": 0},
    )
    assert proposed.proposal.arguments["base_version"] == 0

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 409
    assert (await get_row(world.editor, row))["values"][points["id"]] == 5


async def test_a_row_renamed_and_raised_while_it_is_proposed_is_shown_as_it_was_read(
    db: AsyncSession, world: World, conversation: AskConversation, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = await create_database(world.editor, world.general, "Tasks", level_rank=0)
    row = await create_row(world.editor, database, "Ship", level_rank=0)
    resolve = proposals._resolve

    async def changed_after_resolving(*args, **kwargs):
        resolved = await resolve(*args, **kwargs)
        await update_row(world.editor, row, {}, title="Launch")
        raised = await world.owner.client.put(f"/pages/{row['id']}/level", json={"level_rank": 30})
        assert raised.status_code == 200, raised.text
        return resolved

    monkeypatch.setattr(proposals, "_resolve", changed_after_resolving)
    proposed = await _propose(
        world.editor, conversation, "update_row", {"row_id": row["id"], "values": {}}
    )

    # The title, the level and the version are those of one read, none of them a later one.
    assert proposed.proposal.preview["target"]["title"] == "Ship"
    assert proposed.proposal.arguments["base_version"] == 0
    [source] = proposed.read.sources.values()
    assert source.level_rank == 0

    response = await _apply(world.editor, conversation, proposed.proposal.id)

    assert response.status_code == 409
    assert (await _stored(db, proposed.proposal.id)).status == "stale"
