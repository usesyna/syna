"""Messages: references, threads, reactions, edits, deletion, pins, saved messages,
attachments, history pagination and the events other domains receive."""

import asyncio
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.config import get_settings
from syna.db import SessionLocal
from syna.messaging import messages as messages_service
from syna.messaging import tasks
from syna.messaging.conversations import IN_TIMELINE
from syna.messaging.models import Conversation, Message, MessageAttachment, MessageRevision
from syna.realtime.models import RealtimeEvent
from syna.storage import tasks as storage_tasks
from syna.storage.models import Attachment
from syna.workspaces.models import WorkspaceMember

from .conftest import Actor, Api, World, wait_until_blocked
from .messaging import add_member, create_channel, history, join, mention, open_direct, post


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


def _stored_files(root: Path) -> int:
    return len([path for path in root.rglob("*") if path.is_file()])


async def bodies(actor: Actor, conversation: dict, **params) -> list[str | None]:
    return [item["body"] for item in (await history(actor, conversation, **params))["items"]]


async def thread(actor: Actor, message: dict, **params) -> dict:
    response = await actor.client.get(f"/messages/{message['id']}/thread", params=params)
    assert response.status_code == 200, response.text
    return response.json()


# --- Posting ----------------------------------------------------------------


async def test_a_message_keeps_its_references_as_data_without_names(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    other = await create_channel(world.admin, world.general, "Board", level_rank=20)
    from .test_pages import create

    page = (await create(world.editor, world.general, "A page"))["id"]
    memory = uuid.uuid4()
    body = (
        f"**Hi** {mention(peer)} and {mention(peer)}, see [[channel:{other['id']}]], "
        f"[[page:{page}]] and [[memory:{memory}]]. [[everyone]] [[here]] "
        f"{mention(world.outsider)} [[user:not-an-id]] [[unknown:{page}]]"
    )

    message = await post(world.editor, channel, body)

    assert message["body"] == body  # Markdown is stored as written
    assert message["mentions"] == [
        {"type": "user", "id": str(peer.id)},
        {"type": "channel", "id": other["id"]},
        {"type": "page", "id": str(page)},
        {"type": "memory", "id": str(memory)},
        {"type": "everyone", "id": None},
        {"type": "here", "id": None},
    ]  # once each; the person outside the workspace is not a reference
    assert (message["seq"], message["author_id"]) == (1, str(world.editor.id))
    assert "Board" not in str(message)
    # The editor cannot read the channel they referred to: resolving it tells them nothing.
    assert (await world.editor.client.get(f"/conversations/{other['id']}")).status_code == 404


async def test_a_message_needs_text_or_a_file(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    url = f"/conversations/{channel['id']}/messages"

    assert (await world.editor.client.post(url, json={"body": "   "})).status_code == 422
    assert (await world.editor.client.post(url, json={})).status_code == 422
    assert (await world.editor.client.post(url, json={"body": "x" * 40_001})).status_code == 422
    assert (await world.editor.client.post(url, json={"body": " ok "})).json()["body"] == "ok"


async def test_everyone_who_can_read_can_post_viewers_included(world: World, peer: Actor) -> None:
    lobby = await create_channel(world.editor, world.general, "Lobby", level_rank=0)
    internal = await create_channel(world.editor, world.general, "Team")

    posted = await post(world.viewer, lobby, "hello from a viewer")

    assert posted["author_id"] == str(world.viewer.id)
    # Posting in a public channel joins it.
    members = await world.editor.client.get(f"/conversations/{lobby['id']}/members")
    assert [member["user_id"] for member in members.json()] == [
        str(world.editor.id),
        str(world.viewer.id),
    ]
    for actor, conversation in ((world.viewer, internal), (world.outsider, lobby)):
        response = await actor.client.post(
            f"/conversations/{conversation['id']}/messages", json={"body": "x"}
        )
        assert response.status_code == 404
    assert await bodies(world.editor, internal) == []


async def test_an_archived_conversation_keeps_its_history_and_takes_nothing_new(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    message = await post(world.editor, channel, "the last word")
    await world.editor.client.post(f"/conversations/{channel['id']}/archive")

    assert await bodies(peer, channel) == ["the last word"]
    for request in (
        peer.client.post(f"/conversations/{channel['id']}/messages", json={"body": "x"}),
        world.editor.client.patch(f"/messages/{message['id']}", json={"body": "x"}),
        peer.client.put(f"/messages/{message['id']}/reactions/👍"),
        peer.client.put(f"/messages/{message['id']}/pin"),
        peer.client.post(
            f"/conversations/{channel['id']}/attachments", files={"file": ("a.txt", b"a")}
        ),
    ):
        assert (await request).status_code == 409
    # Deleting and saving for later still work.
    assert (await peer.client.put(f"/messages/{message['id']}/saved")).status_code == 204
    assert (await world.editor.client.delete(f"/messages/{message['id']}")).status_code == 204


# --- Threads ----------------------------------------------------------------


async def test_replies_form_a_thread_under_the_first_message(world: World, peer: Actor) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    other = await create_channel(world.editor, world.general, "Other")
    root = await post(world.editor, channel, "shall we ship?")
    first = await post(peer, channel, "yes", thread_root_id=root["id"])
    # Replying to a reply continues the same thread.
    second = await post(world.editor, channel, "ok", thread_root_id=first["id"])
    shared = await post(peer, channel, "shipping today", thread_root_id=root["id"], broadcast=True)
    await post(world.admin, channel, "unrelated")

    assert (first["thread_root_id"], second["thread_root_id"]) == (root["id"], root["id"])
    assert (first["broadcast"], shared["broadcast"]) == (False, True)
    # The timeline shows the thread as its first message, plus replies sent to the channel.
    assert await bodies(world.editor, channel) == ["shall we ship?", "shipping today", "unrelated"]
    opened = await thread(world.admin, first)
    assert opened["root"]["id"] == root["id"]
    assert (opened["root"]["reply_count"], opened["root"]["last_reply_at"]) == (
        3,
        shared["created_at"],
    )
    assert opened["root"]["reply_user_ids"] == [str(peer.id), str(world.editor.id)]
    assert [reply["body"] for reply in opened["replies"]] == ["yes", "ok", "shipping today"]
    assert (opened["following"], (await thread(peer, root))["following"]) == (False, True)
    page = await thread(world.admin, root, before=shared["id"], limit=1)
    assert [reply["body"] for reply in page["replies"]] == ["ok"]
    assert (page["has_older"], page["has_newer"]) == (True, True)

    for conversation, root_id in ((other, root["id"]), (channel, str(uuid.uuid4()))):
        response = await world.editor.client.post(
            f"/conversations/{conversation['id']}/messages",
            json={"body": "x", "thread_root_id": root_id},
        )
        assert response.status_code == 404
    # A message that is not a reply cannot be "also sent to the channel".
    assert (await post(world.editor, channel, "plain", broadcast=True))["broadcast"] is False


# --- Reactions --------------------------------------------------------------


async def test_reactions_are_counted_per_emoji(world: World, peer: Actor) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    message = await post(world.editor, channel, "shipped")
    url = f"/messages/{message['id']}/reactions"

    for actor, emoji in ((peer, "🎉"), (world.editor, "🎉"), (peer, "🎉"), (peer, ":shipit:")):
        assert (await actor.client.put(f"{url}/{emoji}")).status_code == 204
    reacted = (await world.editor.client.get(f"/messages/{message['id']}")).json()
    assert reacted["reactions"] == [
        {
            "emoji": "🎉",
            "count": 2,
            "user_ids": [str(peer.id), str(world.editor.id)],
            "names": [],
            "custom_emoji_id": None,
        },
        {
            "emoji": ":shipit:",
            "count": 1,
            "user_ids": [str(peer.id)],
            "names": [],
            "custom_emoji_id": None,
        },
    ]

    assert (await peer.client.delete(f"{url}/🎉")).status_code == 204
    assert (await peer.client.delete(f"{url}/🎉")).status_code == 204
    assert (await world.editor.client.put(f"{url}/two words")).status_code == 422
    assert (await world.editor.client.put(f"{url}/{'x' * 65}")).status_code == 422
    assert (await world.viewer.client.put(f"{url}/👍")).status_code == 404
    after = (await history(peer, channel))["items"][0]["reactions"]
    assert [(reaction["emoji"], reaction["count"]) for reaction in after] == [
        ("🎉", 1),
        (":shipit:", 1),
    ]


# --- Edits ------------------------------------------------------------------


async def test_an_edit_keeps_the_previous_text_as_history(world: World, peer: Actor) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    message = await post(world.editor, channel, f"ship on monday {mention(peer)}")
    url = f"/messages/{message['id']}"

    assert (await peer.client.patch(url, json={"body": "hijacked"})).status_code == 403
    assert (await world.admin.client.patch(url, json={"body": "moderated"})).status_code == 403
    assert (await world.editor.client.patch(url, json={"body": " "})).status_code == 422
    unchanged = await world.editor.client.patch(url, json={"body": message["body"]})
    assert unchanged.json()["edited_at"] is None
    edited = (await world.editor.client.patch(url, json={"body": "ship on tuesday"})).json()
    again = (await world.editor.client.patch(url, json={"body": "ship on friday"})).json()

    assert (edited["body"], edited["mentions"]) == ("ship on tuesday", [])
    assert again["edited_at"] > edited["edited_at"] > message["created_at"]
    revisions = (await peer.client.get(f"{url}/revisions")).json()
    assert [revision["body"] for revision in revisions] == [message["body"], "ship on tuesday"]
    assert revisions[0]["written_at"] == message["created_at"]
    assert revisions[1]["written_at"] == edited["edited_at"]
    assert await bodies(peer, channel) == ["ship on friday"]


# --- Deletion ---------------------------------------------------------------


async def test_deleting_removes_the_content_and_keeps_a_placeholder_for_a_thread(
    world: World, peer: Actor, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    root = await post(world.editor, channel, "the plan [[everyone]]")
    reply = await post(peer, channel, "a reply", thread_root_id=root["id"])
    lone = await post(world.editor, channel, "typo")
    await world.editor.client.patch(f"/messages/{root['id']}", json={"body": "the secret plan"})
    await peer.client.put(f"/messages/{root['id']}/reactions/👀")
    await peer.client.put(f"/messages/{root['id']}/pin")

    assert (await peer.client.delete(f"/messages/{root['id']}")).status_code == 403
    assert (await world.editor.client.delete(f"/messages/{root['id']}")).status_code == 204
    assert (await world.editor.client.delete(f"/messages/{lone['id']}")).status_code == 204
    assert (await world.editor.client.delete(f"/messages/{lone['id']}")).status_code == 404

    # The message a thread hangs from stays as an empty placeholder; the other one is gone.
    [placeholder] = (await history(peer, channel))["items"]
    assert (placeholder["id"], placeholder["body"], placeholder["reply_count"]) == (
        root["id"],
        None,
        1,
    )
    assert placeholder["deleted_at"] is not None
    assert (placeholder["mentions"], placeholder["reactions"], placeholder["pinned_at"]) == (
        [],
        [],
        None,
    )
    stored = await db.scalar(select(Message).where(Message.id == uuid.UUID(root["id"])))
    assert (stored.body, stored.mentions) == ("", [])
    for path in ("", "/revisions"):
        assert (await peer.client.get(f"/messages/{lone['id']}{path}")).status_code == 404
    assert (await peer.client.get(f"/messages/{root['id']}/revisions")).status_code == 404
    for request in (
        peer.client.patch(f"/messages/{root['id']}", json={"body": "x"}),
        peer.client.put(f"/messages/{root['id']}/reactions/👍"),
        peer.client.put(f"/messages/{root['id']}/pin"),
        peer.client.put(f"/messages/{root['id']}/saved"),
    ):
        assert (await request).status_code == 404
    assert (await peer.client.get(f"/conversations/{channel['id']}/pins")).json() == []
    assert (await thread(peer, root))["replies"][0]["body"] == "a reply"
    await post(world.editor, channel, "still here", thread_root_id=root["id"])

    # Once its last reply is deleted, nothing hangs from the placeholder any more.
    for message in (await thread(peer, root))["replies"]:
        author = peer if message["author_id"] == str(peer.id) else world.editor
        assert (await author.client.delete(f"/messages/{message['id']}")).status_code == 204
    assert (await history(peer, channel))["items"] == []
    assert (await peer.client.get(f"/messages/{root['id']}/thread")).status_code == 404
    assert (await peer.client.get(f"/messages/{reply['id']}")).status_code == 404


async def test_managers_moderate_channels_but_nobody_moderates_a_direct_conversation(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    direct = await open_direct(world.editor, world.acme, peer)
    in_channel = [await post(peer, channel, f"spam {n}") for n in range(2)]
    in_direct = await post(peer, direct, "mine")

    assert (await world.editor.client.delete(f"/messages/{in_channel[0]['id']}")).status_code == 204
    assert (await world.admin.client.delete(f"/messages/{in_channel[1]['id']}")).status_code == 204
    assert (await world.editor.client.delete(f"/messages/{in_direct['id']}")).status_code == 403
    assert (await world.owner.client.delete(f"/messages/{in_direct['id']}")).status_code == 404


# --- Pins, saved messages, followed threads ---------------------------------


async def test_pins_belong_to_the_conversation_and_saved_messages_to_the_person(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    first = await post(world.editor, channel, "launch checklist")
    second = await post(world.editor, channel, "launch date")
    confidential = await post(world.editor, private, "the reorg plan")

    pinned = await peer.client.put(f"/messages/{first['id']}/pin")
    await world.editor.client.put(f"/messages/{second['id']}/pin")
    assert (pinned.json()["pinned_by_id"], pinned.json()["pinned_at"] is not None) == (
        str(peer.id),
        True,
    )
    pins = await world.admin.client.get(f"/conversations/{channel['id']}/pins")
    assert [pin["body"] for pin in pins.json()] == ["launch date", "launch checklist"]
    unpinned = await world.editor.client.delete(f"/messages/{first['id']}/pin")
    assert unpinned.json()["pinned_at"] is None

    async def saved(actor: Actor) -> list[str]:
        response = await actor.client.get(f"/workspaces/{world.acme}/saved-messages")
        return [item["message"]["body"] for item in response.json()]

    for message in (first, confidential, first):
        assert (await peer.client.put(f"/messages/{message['id']}/saved")).status_code == 204
    assert await saved(peer) == ["the reorg plan", "launch checklist"]
    assert await saved(world.editor) == []
    # A saved message goes with the access to its conversation.
    await world.editor.client.delete(f"/conversations/{private['id']}/members/{peer.id}")
    assert await saved(peer) == ["launch checklist"]
    assert (await peer.client.delete(f"/messages/{first['id']}/saved")).status_code == 204
    assert await saved(peer) == []


async def test_following_a_thread_is_a_choice_of_each_person(world: World, peer: Actor) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    root = await post(world.editor, channel, "the plan")

    assert (await thread(peer, root))["following"] is False
    assert (await peer.client.put(f"/messages/{root['id']}/follow")).status_code == 204
    assert (await thread(peer, root))["following"] is True
    assert (await peer.client.delete(f"/messages/{root['id']}/follow")).status_code == 204
    # Replying later does not undo the choice to stop following.
    await post(peer, channel, "a reply", thread_root_id=root["id"])
    assert (await thread(peer, root))["following"] is False
    assert (await thread(world.editor, root))["following"] is True


# --- Every message endpoint goes through the conversation -------------------


async def test_messages_of_a_conversation_someone_cannot_read_do_not_exist_for_them(
    world: World, peer: Actor
) -> None:
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    direct = await open_direct(world.editor, world.acme, peer)
    restricted = await create_channel(world.admin, world.general, "Board", level_rank=20)
    hidden = [
        (await post(world.editor, private, "private"), (world.owner, world.admin, peer)),
        (await post(world.editor, direct, "direct"), (world.owner, world.admin, world.viewer)),
        (await post(world.admin, restricted, "restricted"), (world.editor, world.viewer)),
    ]

    for message, strangers in hidden:
        url = f"/messages/{message['id']}"
        for actor in (*strangers, world.outsider):
            requests = [
                actor.client.get(url),
                actor.client.patch(url, json={"body": "x"}),
                actor.client.delete(url),
                actor.client.get(f"{url}/revisions"),
                actor.client.get(f"{url}/thread"),
                actor.client.put(f"{url}/reactions/👍"),
                actor.client.delete(f"{url}/reactions/👍"),
                actor.client.put(f"{url}/pin"),
                actor.client.put(f"{url}/saved"),
                actor.client.put(f"{url}/follow"),
                actor.client.post(
                    f"/conversations/{message['conversation_id']}/messages",
                    json={"body": "x", "thread_root_id": message["id"]},
                ),
            ]
            assert {(await request).status_code for request in requests} == {404}


# --- Attachments ------------------------------------------------------------


async def upload(
    actor: Actor, conversation: dict, content: bytes = b"figures", name: str = "q3.csv"
):
    return await actor.client.post(
        f"/conversations/{conversation['id']}/attachments",
        files={"file": (name, content, "text/csv")},
    )


async def test_a_file_is_readable_by_exactly_the_people_who_read_its_conversation(
    world: World, peer: Actor, storage_dir: Path
) -> None:
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    direct = await open_direct(world.editor, world.acme, peer)

    for conversation, strangers in (
        (private, (world.owner, world.admin, world.viewer, world.outsider)),
        (direct, (world.owner, world.admin, world.viewer, world.outsider)),
    ):
        uploaded = await upload(world.editor, conversation, name="../../q3.csv")
        assert uploaded.status_code == 201, uploaded.text
        file = uploaded.json()
        assert file == {
            "id": file["id"],
            "file_name": "q3.csv",
            "content_type": "text/csv",
            "size_bytes": 7,
            "transcript": None,
            "transcript_state": None,
        }
        url = f"/conversations/{conversation['id']}/attachments/{file['id']}/content"
        # Until it is posted, the file is only its uploader's.
        assert (await peer.client.get(url)).status_code == 404
        message = await post(world.editor, conversation, "the figures", attachment_ids=[file["id"]])
        assert message["attachments"] == [file]

        download = await peer.client.get(url)
        assert (download.status_code, download.content) == (200, b"figures")
        assert download.headers["content-disposition"].startswith('attachment; filename="q3.csv"')
        assert download.headers["x-content-type-options"] == "nosniff"
        for actor in strangers:
            assert (await actor.client.get(url)).status_code == 404
        # The file is not project content: the attachment endpoints never serve it,
        # not even to its uploader, and another conversation cannot be used as a door.
        elsewhere = await create_channel(world.editor, world.general, f"door-{file['id'][:8]}")
        for actor in (world.editor, peer, world.owner, world.admin):
            assert (await actor.client.get(f"/attachments/{file['id']}")).status_code == 404
            assert (await actor.client.get(f"/attachments/{file['id']}/content")).status_code == 404
            door = f"/conversations/{elsewhere['id']}/attachments/{file['id']}/content"
            assert (await actor.client.get(door)).status_code == 404
        listed = await world.owner.client.get(f"/projects/{world.general}/attachments")
        assert listed.json() == []

    # Losing the conversation is losing its files.
    await world.editor.client.delete(f"/conversations/{private['id']}/members/{peer.id}")
    first_file = (await history(world.editor, private))["items"][0]["attachments"][0]
    gone = await peer.client.get(
        f"/conversations/{private['id']}/attachments/{first_file['id']}/content"
    )
    assert gone.status_code == 404
    assert _stored_files(storage_dir) == 2


async def test_only_the_uploader_posts_a_file_once_in_its_conversation(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    other = await create_channel(world.editor, world.general, "Other")
    await join(peer, channel)
    file = (await upload(world.editor, channel)).json()

    async def attach(actor: Actor, conversation: dict, *ids: str) -> int:
        response = await actor.client.post(
            f"/conversations/{conversation['id']}/messages",
            json={"body": "", "attachment_ids": list(ids)},
        )
        return response.status_code

    assert await attach(peer, channel, file["id"]) == 422  # someone else's upload
    assert await attach(world.editor, other, file["id"]) == 422  # another conversation
    assert await attach(world.editor, channel, str(uuid.uuid4())) == 422
    assert await attach(world.editor, channel, file["id"]) == 201  # a file is enough
    assert await attach(world.editor, channel, file["id"]) == 422  # already posted
    assert (await upload(world.viewer, channel)).status_code == 404
    assert (await upload(world.outsider, channel)).status_code == 404


async def test_an_upload_to_a_conversation_has_the_upload_limit(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "request_max_mb", 1)
    monkeypatch.setattr(get_settings(), "upload_max_mb", 3)
    channel = await create_channel(world.editor, world.general, "Launch")

    accepted = await upload(world.editor, channel, content=b"x" * 2 * 1024 * 1024)
    refused = await upload(world.editor, channel, content=b"x" * 4 * 1024 * 1024)

    assert (accepted.status_code, refused.status_code) == (201, 413)


async def test_files_are_deleted_with_their_message_and_when_never_posted(
    world: World, db: AsyncSession, peer: Actor, storage_dir: Path
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    posted = (await upload(world.editor, channel)).json()
    abandoned = (await upload(world.editor, channel)).json()
    recent = (await upload(world.editor, channel)).json()
    message = await post(world.editor, channel, "the figures", attachment_ids=[posted["id"]])
    url = f"/conversations/{channel['id']}/attachments"

    await world.editor.client.delete(f"/messages/{message['id']}")
    await db.execute(
        update(MessageAttachment)
        .where(MessageAttachment.attachment_id == uuid.UUID(abandoned["id"]))
        .values(created_at=MessageAttachment.created_at - tasks.UNPOSTED_UPLOAD_LIFETIME)
    )
    await db.commit()
    await tasks.purge_unposted_uploads.func()

    # Hidden at once, before the blob store has deleted anything.
    assert (await world.editor.client.get(f"{url}/{posted['id']}/content")).status_code == 404
    assert (await world.editor.client.get(f"{url}/{abandoned['id']}/content")).status_code == 404
    assert (await world.editor.client.get(f"{url}/{recent['id']}/content")).status_code == 200
    assert _stored_files(storage_dir) == 3

    # The one deletion path of the blob store: blob first, then the row.
    await storage_tasks.purge.func()

    remaining = await db.scalars(select(Attachment.id))
    assert [str(attachment_id) for attachment_id in remaining] == [recent["id"]]
    assert _stored_files(storage_dir) == 1


# --- History ----------------------------------------------------------------

MANY = 20_000


@pytest.fixture
async def busy_channel(world: World, db: AsyncSession) -> dict:
    """A channel with many messages; every tenth one is a reply kept in a thread."""
    channel = await create_channel(world.editor, world.general, "Busy")
    root = await post(world.editor, channel, "message 1")
    await db.execute(
        text(
            "INSERT INTO messages (conversation_id, seq, author_id, body, thread_root_id) "
            "SELECT :conversation, n, :author, 'message ' || n, "
            "CASE WHEN n % 10 = 0 THEN CAST(:root AS uuid) END "
            "FROM generate_series(2, :many) AS n"
        ),
        {
            "conversation": channel["id"],
            "author": world.editor.id,
            "root": root["id"],
            "many": MANY,
        },
    )
    await db.execute(
        update(Conversation)
        .where(Conversation.id == uuid.UUID(channel["id"]))
        .values(last_seq=MANY)
    )
    await db.execute(text("ANALYZE messages"))
    await db.commit()
    return {**channel, "first_id": root["id"]}


def seqs(page: dict) -> list[int]:
    return [item["seq"] for item in page["items"]]


async def test_history_is_paged_before_after_and_around_a_message(
    world: World, busy_channel: dict
) -> None:
    timeline = [n for n in range(1, MANY + 1) if n % 10]

    newest = await history(world.editor, busy_channel, limit=50)
    assert seqs(newest) == timeline[-50:]
    assert (newest["has_older"], newest["has_newer"]) == (True, False)

    older = await history(world.editor, busy_channel, before=newest["items"][0]["id"], limit=50)
    assert seqs(older) == timeline[-100:-50]
    assert (older["has_older"], older["has_newer"]) == (True, True)

    newer = await history(world.editor, busy_channel, after=older["items"][-1]["id"], limit=20)
    assert seqs(newer) == timeline[-50:-30]
    assert (newer["has_older"], newer["has_newer"]) == (True, True)

    target = older["items"][10]
    around = await history(world.editor, busy_channel, around=target["id"], limit=21)
    position = timeline.index(target["seq"])
    assert seqs(around) == timeline[position - 10 : position + 11]
    assert (around["has_older"], around["has_newer"]) == (True, True)

    # Walking back page by page finds every message once, in order.
    walked: list[int] = []
    cursor = None
    for _ in range(5):
        params = {"before": cursor} if cursor else {}
        page = await history(world.editor, busy_channel, limit=200, **params)
        walked = seqs(page) + walked
        cursor = page["items"][0]["id"]
    assert walked == timeline[-1000:]

    # The other end of the history, reached directly.
    first_id = (await history(world.editor, busy_channel, around=cursor, limit=1))["items"][0]["id"]
    assert first_id == cursor
    start = await history(world.editor, busy_channel, after=busy_channel["first_id"], limit=5)
    assert seqs(start) == timeline[1:6]
    assert (start["has_older"], start["has_newer"]) == (True, True)
    nothing = await history(world.editor, busy_channel, before=busy_channel["first_id"])
    assert (nothing["items"], nothing["has_older"], nothing["has_newer"]) == ([], False, True)

    url = f"/conversations/{busy_channel['id']}/messages"
    for params in ({"limit": 0}, {"limit": 201}, {"before": cursor, "after": cursor}):
        assert (await world.editor.client.get(url, params=params)).status_code == 422
    unknown = await world.editor.client.get(url, params={"before": str(uuid.uuid4())})
    assert unknown.status_code == 404


async def test_a_page_of_history_reads_an_index_at_any_depth(
    world: World, busy_channel: dict, db: AsyncSession
) -> None:
    conversation_id = uuid.UUID(busy_channel["id"])

    def plan(node: dict) -> list[str]:
        return [
            node["Node Type"],
            *(kind for child in node.get("Plans", []) for kind in plan(child)),
        ]

    for bound in (MANY, MANY // 2, 100):
        page = (
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                IN_TIMELINE,
                messages_service.VISIBLE_IN_HISTORY,
                Message.seq < bound,
            )
            .order_by(Message.seq.desc())
            .limit(51)
        )
        compiled = page.compile(db.bind, compile_kwargs={"literal_binds": True})
        explained = await db.scalar(text(f"EXPLAIN (FORMAT JSON) {compiled}"))
        nodes = plan(explained[0]["Plan"])
        assert "Seq Scan" not in nodes
        assert "Sort" not in nodes
        assert any(node.startswith("Index") for node in nodes)

    oldest = await db.scalar(
        select(Message.id).where(Message.conversation_id == conversation_id, Message.seq == 500)
    )
    started = time.perf_counter()
    for _ in range(10):
        await history(world.editor, busy_channel, around=str(oldest), limit=50)
    assert (time.perf_counter() - started) / 10 < 0.25


async def test_concurrent_posts_replies_joins_and_deletions_all_go_through(
    world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    root = await post(world.editor, channel, "the plan")

    async def chat(actor: Actor) -> None:
        # The first post of everyone but the editor also joins the channel.
        for n in range(5):
            reply = await post(actor, channel, f"reply {n}", thread_root_id=root["id"])
            message = await post(actor, channel, f"message {n} [[everyone]]")
            requests = [
                actor.client.put(f"/messages/{root['id']}/reactions/👍"),
                actor.client.patch(f"/messages/{message['id']}", json={"body": f"edited {n}"}),
                actor.client.post(f"/conversations/{channel['id']}/read", json={}),
                actor.client.put(f"/messages/{root['id']}/pin"),
                actor.client.delete(f"/messages/{reply['id']}"),
            ]
            for response in await asyncio.gather(*requests):
                assert response.status_code in (200, 204), response.text

    await asyncio.gather(*(chat(actor) for actor in (world.owner, world.admin, world.editor, peer)))

    opened = await thread(world.editor, root)
    assert (opened["root"]["reply_count"], opened["replies"]) == (0, [])
    page = await history(world.editor, channel, limit=200)
    assert len(page["items"]) == 21
    assert [item["seq"] for item in page["items"]] == sorted(item["seq"] for item in page["items"])
    # The messages, and one that says each of the three people joined.
    assert page["items"][-1]["seq"] <= 41 + 3
    members = await world.editor.client.get(f"/conversations/{channel['id']}/members")
    assert len(members.json()) == 4


async def test_a_pin_or_an_edit_waiting_for_a_deletion_does_not_bring_its_text_back(
    world: World, db: AsyncSession
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")

    for name in ("pin", "unpin", "edit"):
        message = await post(world.editor, channel, f"the secret {name}")
        url = f"/messages/{message['id']}"
        if name == "unpin":
            assert (await world.editor.client.put(f"{url}/pin")).status_code == 200
        # A deletion holds the message while the request arrives.
        found, access = await messages_service.require_message(
            db, world.editor.principal, uuid.UUID(message["id"])
        )
        await messages_service.delete_message(db, access, found)
        client = world.editor.client
        if name == "edit":
            call = client.patch(url, json={"body": "the new text"})
        else:
            call = (client.put if name == "pin" else client.delete)(f"{url}/pin")
        request = asyncio.create_task(call)
        await wait_until_blocked(request)
        await db.commit()
        response = await request

        assert response.status_code == 404, response.text
        replayable = str(list(await db.scalars(select(RealtimeEvent.payload))))
        assert f"the secret {name}" not in replayable
        assert "the new text" not in replayable
        stored = await db.get_one(Message, uuid.UUID(message["id"]), populate_existing=True)
        assert (stored.body, stored.pinned_at, stored.edited_at) == ("", None, None)
        revisions = await db.scalars(
            select(MessageRevision.body).where(MessageRevision.message_id == stored.id)
        )
        assert list(revisions) == []


# --- Events for other domains -----------------------------------------------


async def test_message_events_tell_other_domains_where_the_content_belongs(
    api: Api, world: World, peer: Actor
) -> None:
    received: list[events.Event] = []

    async def on_message(session: AsyncSession, event: events.Event) -> None:
        received.append(event)

    public = await create_channel(world.editor, world.general, "Launch", exclude_from_memory=True)
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    direct = await open_direct(world.editor, world.acme, peer)
    actions = {"message.create", "message.update", "message.delete"}
    events.subscribe(on_message, actions=actions)
    try:
        first = await post(world.editor, public, "hello")
        await world.editor.client.patch(f"/messages/{first['id']}", json={"body": "hello again"})
        await world.editor.client.delete(f"/messages/{first['id']}")
        second = await post(peer, private, "between members")
        third = await post(
            peer, direct, "reply", thread_root_id=(await post(peer, direct, "between us"))["id"]
        )
    finally:
        events.unsubscribe(on_message)

    assert [(event.action, event.target_id) for event in received] == [
        ("message.create", first["id"]),
        ("message.update", first["id"]),
        ("message.delete", first["id"]),
        ("message.create", second["id"]),
        ("message.create", third["thread_root_id"]),
        ("message.create", third["id"]),
    ]
    assert all(event.workspace_id == uuid.UUID(world.acme) for event in received)
    assert received[0].metadata == {
        "conversation_id": public["id"],
        "kind": "channel",
        "project_id": world.general,
        "level_rank": 10,
        "is_private": False,
        "participant_ids": None,
        "exclude_from_memory": True,
        "seq": 1,
        "author_id": str(world.editor.id),
        "thread_root_id": None,
    }
    people = sorted([str(world.editor.id), str(peer.id)])
    in_private, in_direct = received[3].metadata, received[5].metadata
    assert (in_private["project_id"], in_private["level_rank"]) == (world.general, 10)
    assert (in_private["is_private"], in_private["participant_ids"]) == (True, people)
    assert (in_direct["kind"], in_direct["project_id"], in_direct["level_rank"]) == (
        "direct",
        None,
        None,
    )
    assert (in_direct["participant_ids"], in_direct["exclude_from_memory"]) == (people, False)
    assert in_direct["thread_root_id"] == third["thread_root_id"]
    # Messages are not audit material: the log of the workspace has none of them.
    logged = await api.audit(world.owner, world.acme)
    assert not [event for event in logged if event["action"].startswith("message.")]
    assert "hello" not in str(logged)


async def test_a_post_asked_while_its_author_is_removed_waits_and_posts_nothing(
    world: World,
) -> None:
    """A public channel: removing a member locks no channel. The post takes its author's
    membership first, as a scheduled send and an agent's write do, so it waits for the
    removal, then reads its access again and finds none."""
    channel = await create_channel(world.editor, world.general, "launch")
    async with SessionLocal() as holder:
        # As removing a member does: the membership is locked first, and goes.
        await holder.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == uuid.UUID(world.acme),
                WorkspaceMember.user_id == world.editor.id,
            )
        )
        posting = asyncio.create_task(
            world.editor.client.post(
                f"/conversations/{channel['id']}/messages", json={"body": "hello"}
            )
        )
        await wait_until_blocked(posting)
        assert not posting.done()
        await holder.commit()
    refused = await posting

    assert refused.status_code == 404, refused.text
    assert (await history(world.admin, channel))["items"] == []
