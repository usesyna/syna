"""Conversations in the memory: what is written is found by search, by exactly the
people who can read the conversation, and follows edits, deletions and settings."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences import service as audiences
from syna.config import get_settings
from syna.memory import service as memory
from syna.memory.models import FactOrigin, MemoryItem
from syna.messaging import mirror, tasks
from syna.messaging.models import Conversation, Message
from syna.search.models import EmbeddingState, IndexedItem

from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, join, mention, open_direct, post
from .migration_support import run_migration
from .search_support import install_embeddings, run_jobs, search


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


async def mirror_now(*conversations: dict) -> None:
    """Run the job that new messages enqueue for a few seconds later."""
    for conversation in conversations:
        await tasks.sync_memory.func(conversation_id=conversation["id"])


async def found(client, q: str = "falcon") -> list[str]:
    """Where the word is found: the names of the conversations, without the date."""
    page = await search(client, q)
    assert {hit["source_type"] for hit in page["hits"]} <= {"messaging"}
    return sorted(hit["title"].split(":")[0] for hit in page["hits"])


async def items(db: AsyncSession, conversation: dict) -> dict[str, MemoryItem]:
    """The memory items of a conversation by the part of their external id before the id."""
    rows = await db.scalars(
        select(MemoryItem)
        .where(MemoryItem.connection_id == uuid.UUID(conversation["id"]))
        .order_by(MemoryItem.external_id)
        .execution_options(populate_existing=True)
    )
    return {row.external_id.split(":")[0]: row for row in rows}


@pytest.fixture
async def spaces(world: World, peer: Actor) -> dict[str, dict]:
    """A public channel, a private one and a direct conversation of the editor and the
    peer, each with a message about a falcon, mirrored."""
    public = await create_channel(world.editor, world.general, "Launch", level_rank=0)
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    direct = await open_direct(world.editor, world.acme, peer)
    await post(world.editor, public, "the falcon flies in public")
    await post(world.editor, private, "the falcon is kept private")
    await post(peer, direct, "the falcon between the two of us")
    await mirror_now(public, private, direct)
    return {"public": public, "private": private, "direct": direct}


# --- Who finds what ---------------------------------------------------------


async def test_a_conversation_is_found_by_exactly_the_people_who_read_it(
    world: World, peer: Actor, spaces: dict[str, dict]
) -> None:
    everything = ["#Launch", "#Reorg", "Direct conversation"]

    assert await found(world.editor.client) == everything
    assert await found(peer.client) == everything
    # A role opens nothing private: not the admin's, not the owner's (also instance admin).
    assert await found(world.admin.client) == ["#Launch"]
    assert await found(world.owner.client) == ["#Launch"]
    assert await found(world.viewer.client) == ["#Launch"]
    assert await found(world.outsider.client) == []


async def test_rebuilding_a_transcript_strips_page_references_from_memory_and_search(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .test_pages import create

    install_embeddings(monkeypatch)
    author, reader = world.editor, world.owner
    draft = await create(author, world.general, "Nightjar", private=True)
    channel = await create_channel(author, world.general, "Launch")
    await post(
        author,
        channel,
        f"the falcon waits [Nightjar][draft] [Plover](/pages/{draft['id']}) "
        f"<{get_settings().public_base_url}/pages/{draft['id']}> [[page:{draft['id']}]]"
        f' and [the site][site].\n\n[draft]: /pages/{draft["id"]} "hidden title"'
        "\n[site]: https://example.org",
    )
    with monkeypatch.context() as legacy:
        legacy.setattr(mirror, "without_pages", lambda body: body)
        await mirror_now(channel)
    await run_jobs()
    assert await found(reader.client, "nightjar") == ["#Launch"]
    old = (await items(db, channel))["day"]

    await run_migration("4da178fc5270")

    assert not await db.scalar(select(IndexedItem.id).where(IndexedItem.item_id == old.id))
    assert await found(reader.client, "nightjar") == []
    assert await db.scalar(
        text("SELECT id FROM procrastinate_jobs WHERE queueing_lock = :lock AND status = 'todo'"),
        {"lock": f"messaging-memory-now:{channel['id']}"},
    )
    await run_jobs()
    rebuilt = (await items(db, channel))["day"]
    assert "the falcon waits" in rebuilt.body
    assert "[the site][site]" in rebuilt.body
    assert "[site]: https://example.org" in rebuilt.body
    for secret in ("Nightjar", "Plover", "[draft]", "hidden title", draft["id"]):
        assert secret not in rebuilt.body
    assert await found(reader.client, "nightjar") == []
    assert await found(reader.client, "falcon") == ["#Launch"]


async def test_legacy_transcript_withdrawal_purges_its_verified_fact(world, db, monkeypatch):
    from .test_pages import create

    author, reader = world.editor, world.owner
    draft = await create(author, world.general, "Nightjar", private=True)
    channel = await create_channel(author, world.general, "Launch")
    await post(author, channel, f"The date is in [Nightjar](/pages/{draft['id']}).")
    with monkeypatch.context() as legacy:
        legacy.setattr(mirror, "without_pages", lambda body: body)
        await mirror_now(channel)
    old = (await items(db, channel))["day"]
    fact = await memory.create_fact(
        db, author.principal, body="Nightjar holds the date.", evidence_ids=[old.id]
    )
    await memory.set_verified(db, author.principal, fact.id, True)
    await db.commit()
    path = f"/memory/items/{fact.id}"
    response = await reader.client.get(path)
    assert response.status_code == 200, response.text
    assert response.json()["verified"]
    assert "Nightjar" in response.json()["body"]

    await run_migration("4da178fc5270")

    assert (await reader.client.get(path)).status_code == 404
    assert not await db.scalar(select(MemoryItem.id).where(MemoryItem.id == fact.id))


async def test_legacy_transcript_withdrawal_preserves_a_dependent_live_block(
    world, db, monkeypatch
):
    from syna.automations.models import AutomationPageBlock
    from syna.pages.models import Page

    from .automation_support import install_model, only_defaults, run_due
    from .test_automations_living import INSTRUCTION, add_block, content
    from .test_pages import create, write

    install_model(monkeypatch)
    await only_defaults(world.acme)
    author, reader = world.owner, world.editor
    draft = await create(author, world.general, "Nightjar", private=True)
    channel = await create_channel(author, world.general, "Launch")
    await post(author, channel, f"{INSTRUCTION}: see [Nightjar](/pages/{draft['id']}).")
    with monkeypatch.context() as legacy:
        legacy.setattr(mirror, "without_pages", lambda body: body)
        await mirror_now(channel)
    old = (await items(db, channel))["day"]
    page = await create(author, world.general, "Status")
    await write(author, page, "Independent status")
    rule = await add_block(author, page)
    await run_due()
    assert "Everything is on track." in (await content(reader, page))["text"]
    inputs = await db.scalar(
        select(AutomationPageBlock.input_ids).where(
            AutomationPageBlock.rule_id == uuid.UUID(rule["id"])
        )
    )
    assert old.id in inputs
    state_query = select(Page.state).where(Page.id == uuid.UUID(page["id"]))
    state = await db.scalar(state_query)

    await run_migration("4da178fc5270")

    assert await db.scalar(state_query) == state
    assert (await reader.client.get(f"/pages/{page['id']}/content")).status_code == 404


async def test_someone_removed_stops_finding_it_at_once(
    world: World, peer: Actor, spaces: dict[str, dict]
) -> None:
    private = spaces["private"]

    removed = await world.editor.client.delete(f"/conversations/{private['id']}/members/{peer.id}")

    assert removed.status_code == 204, removed.text
    assert await found(peer.client) == ["#Launch", "Direct conversation"]
    # Back in, they find it again: the audience is the members, at every moment.
    await add_member(world.editor, private, peer)
    assert await found(peer.client) == ["#Launch", "#Reorg", "Direct conversation"]

    # Leaving the workspace leaves everything.
    gone = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{peer.id}")
    assert gone.status_code == 204, gone.text
    assert await found(peer.client) == []
    assert await found(world.editor.client) == ["#Launch", "#Reorg", "Direct conversation"]


async def test_the_audience_of_a_private_conversation_is_its_members(
    world: World, peer: Actor, spaces: dict[str, dict], db: AsyncSession
) -> None:
    private, public = spaces["private"], spaces["public"]

    async def audience(conversation: dict) -> set[uuid.UUID] | None:
        row = await db.get_one(Conversation, uuid.UUID(conversation["id"]), populate_existing=True)
        if row.audience_id is None:
            return None
        return await audiences.list_audience_members(db, row.audience_id)

    assert await audience(private) == {world.editor.id, peer.id}
    assert await audience(spaces["direct"]) == {world.editor.id, peer.id}
    assert await audience(public) is None
    assert (await items(db, private))["day"].audience_id is not None
    assert (await items(db, public))["day"].audience_id is None

    await add_member(world.editor, private, world.admin)
    assert await audience(private) == {world.editor.id, peer.id, world.admin.id}
    assert (await peer.client.post(f"/conversations/{private['id']}/leave")).status_code == 204
    assert await audience(private) == {world.editor.id, world.admin.id}


async def test_tokens_find_conversations_only_with_their_option(
    api: Api, world: World, spaces: dict[str, dict]
) -> None:
    plain, _ = await api.token(world.editor)
    allowed, _ = await api.token(world.editor, include_conversations=True)

    # Without it not even what a public channel contributes to the memory.
    assert await found(plain) == []
    assert await found(allowed) == ["#Launch", "#Reorg", "Direct conversation"]
    # As in the messaging API: a token limited by project or by level keeps the private
    # channels within its limits and never reaches direct conversations.
    for limits in ({"project_ids": [world.general]}, {"max_level_rank": 10}):
        limited, _ = await api.token(world.editor, include_conversations=True, **limits)
        assert await found(limited) == ["#Launch", "#Reorg"], limits
        conversations = await limited.get(f"/workspaces/{world.acme}/conversations")
        assert conversations.status_code == 200, conversations.text
        assert {item["kind"] for item in conversations.json()} == {"channel"}, limits


# --- What is written --------------------------------------------------------


async def test_a_thread_is_one_item_and_the_rest_of_a_day_another(
    world: World, peer: Actor, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    await join(peer, channel)
    question = await post(world.editor, channel, f"Which date, {mention(peer)}?")
    await post(peer, channel, "Friday", thread_root_id=question["id"])
    aside = await post(peer, channel, "Lunch is here [[everyone]]")

    await mirror_now(channel)

    found_items = await items(db, channel)
    assert set(found_items) == {"thread", "day"}
    thread, day = found_items["thread"], found_items["day"]
    assert thread.external_id == f"thread:{question['id']}"
    assert (thread.item_type, thread.source_type) == ("thread", "messaging")
    assert thread.title.startswith("#Launch: thread of ")
    assert "**Editor** " in thread.body
    assert "Which date, @Peer?" in thread.body
    assert thread.body.index("Which date") < thread.body.index("Friday")
    assert thread.author_name == "Editor"
    # The link back to the conversation and the message.
    for item, message in ((thread, question), (day, aside)):
        shown = await world.editor.client.get(f"/memory/items/{item.id}")
        assert shown.json()["metadata"] == {
            "conversation_id": channel["id"],
            "message_id": message["id"],
        }
    assert "Lunch is here @everyone" in day.body
    assert "Which date" not in day.body
    assert (thread.project_id, thread.level_rank) == (
        uuid.UUID(world.general),
        channel["level_rank"],
    )


async def test_only_people_the_message_mentioned_in_its_workspace_are_named(
    world: World, peer: Actor, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    stranger, nobody = world.outsider.id, uuid.uuid4()
    await post(
        world.editor,
        channel,
        f"for {mention(peer)}, [[user:{stranger}]] and [[user:{nobody}]] [[channel:{nobody}]]",
    )

    await mirror_now(channel)

    body = (await items(db, channel))["day"].body
    assert f"for @Peer, @someone and @someone [[channel:{nobody}]]" in body
    assert "Outsider" not in body


async def test_a_mirrored_item_follows_its_conversation_only(
    world: World, db: AsyncSession
) -> None:
    channel = await create_channel(world.owner, world.general, "Board", level_rank=20)
    await post(world.owner, channel, "the falcon budget")
    await mirror_now(channel)
    item = (await items(db, channel))["day"]
    url = f"/memory/items/{item.id}/level"

    # An admin of the project cleared for the channel cannot lower or raise its mirror.
    for actor, payload in (
        (world.admin, {"level_rank": 0, "lowering": True}),
        (world.owner, {"level_rank": 30}),
    ):
        refused = await actor.client.put(url, json=payload)
        assert refused.status_code == 422, refused.text
        preview = await actor.client.get(f"{url}-change", params={"level_rank": 0})
        assert preview.status_code == 422, preview.text
    assert (await items(db, channel))["day"].level_rank == 20

    # An item that drifted before is put back where the conversation is at the next write.
    for drifted in ({"level_rank": 0}, {"level_rank": 30}, {"project_id": uuid.UUID(world.secret)}):
        await db.execute(update(MemoryItem).where(MemoryItem.id == item.id).values(**drifted))
        await db.commit()
        await post(world.owner, channel, f"more about the falcon {drifted}")
        await mirror_now(channel)
        current = (await items(db, channel))["day"]
        assert (current.project_id, current.level_rank) == (uuid.UUID(world.general), 20)
        item = current
    assert await found(world.viewer.client) == []
    assert await found(world.admin.client) == ["#Board"]


async def test_a_migration_raises_mirrors_lowered_before(world: World, db: AsyncSession) -> None:
    channel = await create_channel(world.owner, world.general, "Board", level_rank=20)
    await post(world.owner, channel, "the falcon budget")
    await mirror_now(channel)
    item = (await items(db, channel))["day"]
    await db.execute(update(MemoryItem).where(MemoryItem.id == item.id).values(level_rank=0))
    await db.commit()
    assert await found(world.viewer.client) == ["#Board"]

    await run_migration("57804b7f5f53")

    assert (await items(db, channel))["day"].level_rank == 20
    assert await found(world.viewer.client) == []


async def test_edits_and_deletions_reach_the_memory_promptly(
    world: World, peer: Actor, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch", level_rank=0)
    first = await post(world.editor, channel, "the falcon lands on Friday")
    reply = await post(world.editor, channel, "bring the heron", thread_root_id=first["id"])
    secret = await post(world.editor, channel, "the password is osprey")
    await mirror_now(channel)
    assert await found(world.viewer.client, "osprey") == ["#Launch"]

    # Jobs that are due now are enough: no waiting for more messages.
    edited = await world.editor.client.patch(
        f"/messages/{first['id']}", json={"body": "the kestrel lands on Monday"}
    )
    deleted = await world.editor.client.delete(f"/messages/{secret['id']}")
    assert (edited.status_code, deleted.status_code) == (200, 204)
    await run_jobs()

    assert await found(world.viewer.client, "osprey") == []
    assert await found(world.viewer.client, "falcon") == []
    assert await found(world.viewer.client, "kestrel") == ["#Launch"]
    assert set(await items(db, channel)) == {"thread"}

    # Without its last reply a thread is a message of its day again.
    assert (await world.editor.client.delete(f"/messages/{reply['id']}")).status_code == 204
    await run_jobs()
    remaining = await items(db, channel)
    assert set(remaining) == {"day"}
    assert "kestrel" in remaining["day"].body
    assert "heron" not in remaining["day"].body


async def test_editing_or_deleting_a_message_refreshes_clients_without_revoking(
    world: World, db: AsyncSession
) -> None:
    from syna.realtime.models import RealtimeEvent

    channel = await create_channel(world.editor, world.general, "Launch", level_rank=0)
    first = await post(world.editor, channel, "the falcon lands on Friday")
    second = await post(world.editor, channel, "the heron lands on Monday")
    await mirror_now(channel)
    assert set(await items(db, channel)) == {"day"}

    async def resets_after(action) -> list[dict]:
        seq = await db.scalar(select(func.coalesce(func.max(RealtimeEvent.seq), 0)))
        response = await action()
        assert response.status_code in (200, 204), response.text
        return list(
            await db.scalars(
                select(RealtimeEvent.payload)
                .where(RealtimeEvent.type == "access.changed", RealtimeEvent.seq > seq)
                .order_by(RealtimeEvent.seq)
            )
        )

    content_only = {"workspace_id": world.acme, "project_scope_changed": False, "revoked": False}
    edited = await resets_after(
        lambda: world.editor.client.patch(f"/messages/{first['id']}", json={"body": "the kestrel"})
    )
    assert edited == [content_only]
    await mirror_now(channel)
    deleted = await resets_after(lambda: world.editor.client.delete(f"/messages/{second['id']}"))
    assert deleted == [content_only]


async def test_deleted_or_excluded_text_leaves_the_memory_without_waiting_for_a_job(
    world: World, peer: Actor, spaces: dict[str, dict], db: AsyncSession
) -> None:
    public, direct = spaces["public"], spaces["direct"]
    thread_root = await post(world.editor, public, "the osprey question")
    answer = await post(world.editor, public, "the osprey answer", thread_root_id=thread_root["id"])
    await mirror_now(public)
    thread = (await items(db, public))["thread"]
    fact = await memory.create_fact(
        db,
        world.editor.principal,
        body="Birds are discussed",
        evidence_ids=[thread.id],
        origin=FactOrigin.AUTO,
    )
    await db.commit()
    assert await found(world.viewer.client, "osprey") == ["#Launch"]

    # No worker runs in this test: everything below happens in the request.
    deleted = await world.editor.client.delete(f"/messages/{answer['id']}")
    assert deleted.status_code == 204
    assert await found(world.viewer.client, "osprey") == []
    for item_id in (thread.id, fact.id):
        response = await world.editor.client.get(f"/memory/items/{item_id}")
        assert response.status_code == 404, response.text

    excluded = await world.editor.client.patch(
        f"/conversations/{public['id']}", json={"exclude_from_memory": True}
    )
    assert excluded.status_code == 200, excluded.text
    assert await found(world.viewer.client) == []
    assert await items(db, public) == {}

    off = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"index_direct_messages": False}
    )
    assert off.status_code == 200, off.text
    assert await items(db, direct) == {}
    assert await found(peer.client) == ["#Reorg"]


async def test_the_audit_log_keeps_what_happens_to_a_mirror_with_its_conversation(
    api: Api, world: World, peer: Actor, spaces: dict[str, dict], db: AsyncSession
) -> None:
    private = spaces["private"]
    said = await post(world.editor, private, "the osprey is private too")
    await mirror_now(private)
    item = (await items(db, private))["day"]
    await memory.create_fact(
        db, world.editor.principal, body="Birds are kept close", evidence_ids=[item.id]
    )
    await db.commit()

    deleted = await world.editor.client.delete(f"/messages/{said['id']}")
    raised = await world.editor.client.patch(
        f"/conversations/{spaces['public']['id']}", json={"level_rank": 10}
    )
    assert (deleted.status_code, raised.status_code) == (204, 200)

    logged = await api.audit(world.owner, world.acme)
    about_items = [event for event in logged if event["target_type"] == "memory_item"]
    # The mirrors follow their conversations, whose own events say what changed; a fact in
    # the audience of a private conversation is listed only to its members.
    assert [e for e in about_items if e["metadata"]["source_type"] == "messaging"] == []
    assert str(item.audience_id) not in str(about_items)


# --- Settings ---------------------------------------------------------------


async def test_an_excluded_conversation_is_not_in_the_memory(
    world: World, db: AsyncSession
) -> None:
    excluded = await create_channel(
        world.editor, world.general, "Offsite", level_rank=0, exclude_from_memory=True
    )
    channel = await create_channel(world.editor, world.general, "Launch", level_rank=0)
    await post(world.editor, excluded, "the falcon stays out")
    await post(world.editor, channel, "the falcon is in")
    await mirror_now(excluded, channel)
    assert await found(world.viewer.client) == ["#Launch"]

    # Switching it on removes what was indexed; off writes it again.
    url = f"/conversations/{channel['id']}"
    assert (
        await world.editor.client.patch(url, json={"exclude_from_memory": True})
    ).status_code == 200
    await run_jobs()
    assert await found(world.viewer.client) == []
    assert await items(db, channel) == {}

    assert (
        await world.editor.client.patch(url, json={"exclude_from_memory": False})
    ).status_code == 200
    await run_jobs()
    assert await found(world.viewer.client) == ["#Launch"]


async def test_a_workspace_can_keep_direct_conversations_out_of_the_memory(
    api: Api, world: World, peer: Actor, spaces: dict[str, dict], db: AsyncSession
) -> None:
    url = f"/workspaces/{world.acme}/settings"

    off = await world.owner.client.patch(url, json={"index_direct_messages": False})
    assert (off.status_code, off.json()["index_direct_messages"]) == (200, False)
    await run_jobs()

    assert await found(peer.client) == ["#Launch", "#Reorg"]
    assert await items(db, spaces["direct"]) == {}
    # What is written meanwhile stays out too.
    await post(peer, spaces["direct"], "another falcon")
    await mirror_now(spaces["direct"])
    assert await items(db, spaces["direct"]) == {}

    assert (
        await world.owner.client.patch(url, json={"index_direct_messages": True})
    ).status_code == 200
    await run_jobs()
    assert await found(peer.client) == ["#Launch", "#Reorg", "Direct conversation"]
    assert "another falcon" in (await items(db, spaces["direct"]))["day"].body


async def test_direct_conversations_are_kept_at_the_default_level_of_their_project(
    world: World, peer: Actor, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    embedder = install_embeddings(monkeypatch)
    project = f"/projects/{world.general}"
    settings = f"/workspaces/{world.acme}/settings"
    assert (await world.owner.client.patch(project, json={"default_level_rank": 0})).is_success
    direct = await open_direct(world.editor, world.acme, peer)
    await post(peer, direct, "the falcon between the two of us")
    await mirror_now(direct)
    assert (await items(db, direct))["day"].level_rank == 0

    # What was stored at another level is written again at the level of now.
    assert (await world.owner.client.patch(project, json={"default_level_rank": 10})).is_success
    await mirror.request_rebuild(db, [uuid.UUID(direct["id"])])
    await db.commit()
    await run_jobs()
    item = (await items(db, direct))["day"]
    assert (item.project_id, item.level_rank) == (uuid.UUID(world.general), 10)
    assert embedder.sent("the falcon between the two of us")

    # Like any internal content: a ceiling below its level keeps it from the provider.
    ceiling = await world.owner.client.patch(settings, json={"external_processing_max_rank": 0})
    assert ceiling.status_code == 200, ceiling.text
    await post(peer, direct, "the osprey stays here")
    await mirror_now(direct)
    await run_jobs()
    assert not embedder.sent("osprey")
    indexed = await db.scalar(
        select(IndexedItem)
        .where(IndexedItem.item_id == item.id)
        .execution_options(populate_existing=True)
    )
    assert indexed.embedding_state is EmbeddingState.ABOVE_CEILING
    # Its participants still find it by its words.
    assert await found(peer.client, "osprey") == ["Direct conversation"]
    assert await found(world.admin.client, "osprey") == []


async def test_raising_the_level_or_making_it_private_hides_at_once(
    world: World, peer: Actor, spaces: dict[str, dict], db: AsyncSession
) -> None:
    public = spaces["public"]
    url = f"/conversations/{public['id']}"

    raised = await world.admin.client.patch(url, json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    # No job has run.
    assert await found(world.viewer.client) == []
    assert await found(peer.client) == ["#Reorg", "Direct conversation"]
    assert await found(world.admin.client) == ["#Launch"]

    # Lowering it writes the items again, through the job.
    lowered = await world.admin.client.patch(url, json={"level_rank": 0, "confirm_widening": True})
    assert lowered.status_code == 200, lowered.text
    assert await found(world.viewer.client) == []
    await run_jobs()
    assert await found(world.viewer.client) == ["#Launch"]

    closed = await world.editor.client.patch(url, json={"is_private": True})
    assert closed.status_code == 200, closed.text
    assert await found(world.viewer.client) == []
    assert await found(world.editor.client) == ["#Launch", "#Reorg", "Direct conversation"]
    # What is written from now on is restricted like the rest.
    await post(world.editor, public, "a second falcon")
    await mirror_now(public)
    assert await found(world.viewer.client) == []

    opened = await world.editor.client.patch(
        url, json={"is_private": False, "confirm_widening": True}
    )
    assert opened.status_code == 200, opened.text
    assert await found(world.viewer.client) == ["#Launch"]


# --- The job ----------------------------------------------------------------


async def test_messages_are_marked_and_a_lost_job_is_enqueued_again(
    world: World, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    message = await post(world.editor, channel, "the falcon waits")

    async def jobs_waiting() -> list[tuple[str, bool]]:
        rows = await db.execute(
            text(
                "SELECT queueing_lock, scheduled_at > now() FROM procrastinate_jobs "
                "WHERE task_name = :task AND status = 'todo' ORDER BY id"
            ),
            {"task": mirror.SYNC_TASK},
        )
        return [tuple(row) for row in rows.all()]

    # A new message waits a moment for the ones that follow it.
    assert await jobs_waiting() == [(f"messaging-memory:{channel['id']}", True)]
    await post(world.editor, channel, "and waits")
    assert len(await jobs_waiting()) == 1

    # The job is lost: the mark is still there and the sweeper sees it once it is old.
    await db.execute(text("DELETE FROM procrastinate_jobs"))
    await db.commit()
    assert await tasks.sweep_memory_sync.func() is None
    assert await jobs_waiting() == []
    await db.execute(
        update(Message)
        .where(Message.id == uuid.UUID(message["id"]))
        .values(memory_sync_requested_at=func.now() - timedelta(minutes=10))
    )
    await db.commit()
    await tasks.sweep_memory_sync.func()
    assert [key for key, _ in await jobs_waiting()] == [f"messaging-memory-now:{channel['id']}"]

    await run_jobs()
    marked = await db.scalar(
        select(func.count()).where(Message.memory_sync_requested_at.is_not(None))
    )
    assert marked == 0
    assert set(await items(db, channel)) == {"day"}


async def test_bot_scheduled_and_guest_text_follows_the_rules_of_the_mirror(
    api: Api, world: World, db: AsyncSession
) -> None:
    from syna.messaging.models import ScheduledMessage

    from .bot_support import add_bot, bot_post, bot_token, install_bot
    from .test_guests import invite_guest
    from .test_scheduled_messages import run_due, schedule

    channel = await create_channel(world.editor, world.general, "Launch", level_rank=0)
    bot = await install_bot(world.admin, world.acme)
    client, _ = await bot_token(api, world.admin, bot)
    await add_bot(world.editor, channel, bot)
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    said = await bot_post(client, channel, "the kestrel build is green")
    await post(
        world.editor,
        channel,
        f"thanks [[user:{bot['user_id']}]] and {mention(guest)} for the kestrel",
    )
    waiting = await schedule(world.editor, channel, "the kestrel launch is tomorrow")
    await mirror_now(channel)
    body = (await items(db, channel))["day"].body
    # A bot is never a mention: it reads as anyone not mentioned; a guest is named.
    assert "thanks @someone and @Gina Guest for the kestrel" in body
    assert "(bot)" in body
    # Not mirrored before it is posted, then as any message of its author.
    assert "launch is tomorrow" not in body
    await run_due(db, waiting["id"])
    assert await db.scalar(
        select(ScheduledMessage.message_id).where(ScheduledMessage.id == uuid.UUID(waiting["id"]))
    )
    await db.commit()
    await mirror_now(channel)
    assert "launch is tomorrow" in (await items(db, channel))["day"].body

    # An edit of the bot takes the earlier text out of the memory in the request.
    edited = await client.patch(f"/messages/{said['id']}", json={"body": "the build is red"})
    assert edited.status_code == 200, edited.text
    assert "is green" not in str([row.body for row in (await items(db, channel)).values()])
    deleted = await client.delete(f"/messages/{said['id']}")
    assert deleted.status_code == 204, deleted.text
    assert "is red" not in str([row.body for row in (await items(db, channel)).values()])


async def test_direct_thread_waits_for_its_original_project(
    world: World, peer: Actor, db: AsyncSession
) -> None:
    direct = await open_direct(world.editor, world.acme, peer)
    root = await post(world.editor, direct, "Launch plan")
    await post(peer, direct, "Friday", thread_root_id=root["id"])
    await mirror_now(direct)
    original = (await items(db, direct))["thread"]
    original_id, original_body = original.id, original.body
    path = f"/trash/project/{world.general}"
    assert (await world.owner.client.post(path, json={"name": "General"})).is_success
    reply = await post(peer, direct, "Saturday", thread_root_id=root["id"])
    await mirror_now(direct)
    stored = (await items(db, direct))["thread"]
    assert (stored.id, stored.body) == (original_id, original_body)
    assert await db.scalar(
        select(Message.memory_sync_requested_at).where(Message.id == uuid.UUID(reply["id"]))
    )
    # A different conversation can start in the replacement while it is default.
    other = await open_direct(world.owner, world.acme, peer)
    other_root = await post(world.owner, other, "Review")
    await post(peer, other, "Monday", thread_root_id=other_root["id"])
    await mirror_now(other)
    replacement_item = (await items(db, other))["thread"]
    replacement_id, replacement_project = replacement_item.id, replacement_item.project_id
    assert str(replacement_project) != world.general
    assert (await world.owner.client.post(f"{path}/restore")).is_success
    await mirror_now(direct)
    restored = (await items(db, direct))["thread"]
    assert restored.id == original_id
    assert str(restored.project_id) == world.general
    assert "Saturday" in restored.body
    await mirror.request_rebuild(db, [uuid.UUID(other["id"])])
    await db.commit()
    await post(peer, other, "Tuesday", thread_root_id=other_root["id"])
    await mirror_now(other)
    updated = (await items(db, other))["thread"]
    assert (updated.id, updated.project_id) == (replacement_id, replacement_project)
    assert "Tuesday" in updated.body
