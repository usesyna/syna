"""Adversarial access tests: what the people outside a conversation can reach of it.

Nothing: no endpoint, list, search, notification or file. That holds for the
owner and the admins of the workspace and for the instance admin, for members
who were suspended or removed, and for access tokens within their limits.
"""

import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.audiences import service as audiences
from syna.config import get_settings
from syna.messaging import tasks
from syna.messaging.models import Conversation

from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, history, mention, open_direct, post
from .test_two_step import enrol


@pytest.fixture
async def peer(api: Api, world: World) -> Actor:
    """A second editor of Acme with the same clearance as the editor."""
    return await api.join(world.owner, world.acme, "peer@example.com", clearance_rank=10)


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "storage_dir", tmp_path / "blobs")


async def reachable(client: AsyncClient, conversation: dict) -> list[int]:
    """Status of everything someone could try on a conversation."""
    cid = conversation["id"]
    requests = [
        client.get(f"/conversations/{cid}"),
        client.get(f"/conversations/{cid}/members"),
        client.get(f"/conversations/{cid}/messages"),
        client.get(f"/conversations/{cid}/pins"),
        client.get(f"/conversations/{cid}/audience-preview"),
        client.get(f"/conversations/{cid}/attachments/{uuid.uuid4()}/content"),
        client.post(f"/conversations/{cid}/join"),
        client.post(f"/conversations/{cid}/leave"),
        client.post(f"/conversations/{cid}/messages", json={"body": "let me in"}),
        client.post(f"/conversations/{cid}/attachments", files={"file": ("a.txt", b"a")}),
        client.post(f"/conversations/{cid}/read", json={}),
        client.post(f"/conversations/{cid}/unread", json={"message_id": str(uuid.uuid4())}),
        client.post(f"/conversations/{cid}/typing", json={}),
        client.patch(f"/conversations/{cid}", json={"topic": "mine now"}),
        client.patch(f"/conversations/{cid}/preferences", json={"muted": True}),
        client.post(f"/conversations/{cid}/archive"),
        client.put(f"/conversations/{cid}/members/{uuid.uuid4()}", json={}),
    ]
    return [(await request).status_code for request in requests]


async def assert_hidden(
    client: AsyncClient, workspace_id: str, conversation: dict, word: str
) -> None:
    """The conversation does not exist for this client, and neither does what was said
    in it (``word`` appears in its messages)."""
    assert set(await reachable(client, conversation)) == {404}
    for path, params in (
        (f"/workspaces/{workspace_id}/conversations", {"include_archived": True}),
        (f"/workspaces/{workspace_id}/channels", {}),
        (f"/workspaces/{workspace_id}/messages/search", {"q": word}),
        (f"/workspaces/{workspace_id}/saved-messages", {}),
        ("/messaging/notifications", {}),
    ):
        response = await client.get(path, params=params)
        assert response.status_code in (200, 404)
        assert conversation["id"] not in response.text
        assert word not in response.text


async def assert_message_hidden(client: AsyncClient, message: dict) -> None:
    url = f"/messages/{message['id']}"
    requests = [
        client.get(url),
        client.patch(url, json={"body": "x"}),
        client.delete(url),
        client.get(f"{url}/revisions"),
        client.get(f"{url}/thread"),
        client.put(f"{url}/reactions/👍"),
        client.put(f"{url}/pin"),
        client.put(f"{url}/saved"),
        client.put(f"{url}/follow"),
    ]
    assert {(await request).status_code for request in requests} == {404}


async def mirror_now(*conversations: dict) -> None:
    """Run the job that writes the conversations into the memory."""
    for conversation in conversations:
        await tasks.sync_memory.func(conversation_id=conversation["id"])


async def said_with_a_file(actor: Actor, conversation: dict, body: str) -> tuple[dict, str]:
    """Post a message with a file; returns the message and the URL of the file."""
    uploaded = await actor.client.post(
        f"/conversations/{conversation['id']}/attachments",
        files={"file": ("plan.txt", b"the plan", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    file_id = uploaded.json()["id"]
    message = await post(actor, conversation, body, attachment_ids=[file_id])
    return message, f"/conversations/{conversation['id']}/attachments/{file_id}/content"


# --- Private audiences ------------------------------------------------------


async def test_a_private_channel_exists_only_for_its_members_admins_included(
    api: Api, world: World, peer: Actor
) -> None:
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    assert (await add_member(world.editor, private, peer)).status_code == 200
    # Mentioning people outside the channel tells them nothing.
    everyone = " ".join(mention(actor) for actor in (world.owner, world.admin, world.viewer))
    message, file_url = await said_with_a_file(
        world.editor, private, f"confidential reorg {everyone}"
    )

    # The owner of the workspace is also the instance admin; the admin manages every project.
    for actor in (world.owner, world.admin, world.viewer, world.outsider):
        await assert_hidden(actor.client, world.acme, private, "confidential")
        await assert_message_hidden(actor.client, message)
        assert (await actor.client.get(file_url)).status_code == 404
    for actor in (world.owner, world.admin):
        assert (await add_member(actor, private, actor)).status_code == 404

    assert (await peer.client.get(file_url)).content == b"the plan"
    assert [item["body"] for item in (await history(peer, private))["items"]] == [message["body"]]
    # Its name is content of its members: the audit log records the channel without it.
    events = await api.audit(world.owner, world.acme)
    assert "Reorg" not in str(events)
    assert "confidential" not in str(events)
    [created] = [event for event in events if event["action"] == "conversation.create"]
    assert (created["target_id"], created["metadata"]["is_private"]) == (private["id"], True)


async def test_direct_conversations_are_closed_to_everyone_else_admins_included(
    api: Api, world: World, peer: Actor
) -> None:
    direct = await open_direct(world.editor, world.acme, peer)
    group = await open_direct(world.editor, world.acme, peer, world.viewer)
    said, file_url = await said_with_a_file(
        world.editor, direct, f"between-us {mention(world.owner)} {mention(world.admin)}"
    )
    in_group = await post(peer, group, "between-us three")

    for actor in (world.owner, world.admin, world.outsider):
        for conversation in (direct, group):
            await assert_hidden(actor.client, world.acme, conversation, "between-us")
        for message in (said, in_group):
            await assert_message_hidden(actor.client, message)
        assert (await actor.client.get(file_url)).status_code == 404
    await assert_hidden(world.viewer.client, world.acme, direct, "between-us {")
    assert (await world.viewer.client.get(file_url)).status_code == 404
    # A viewer takes part like anyone else in the conversations they are in.
    assert (await post(world.viewer, group, "me too"))["author_id"] == str(world.viewer.id)
    assert (await peer.client.get(file_url)).status_code == 200
    assert "between-us" not in str(await api.audit(world.owner, world.acme))


async def test_the_audit_log_does_not_show_who_talks_to_whom(
    api: Api, world: World, peer: Actor, db: AsyncSession
) -> None:
    before = len(await api.audit(world.owner, world.acme))
    direct = await open_direct(world.editor, world.acme, peer)
    group = await open_direct(world.editor, world.acme, peer, world.viewer)
    said, _ = await said_with_a_file(world.editor, direct, "between-us")
    await world.editor.client.patch(f"/messages/{said['id']}", json={"body": "between-us again"})
    await post(peer, group, "between-us three")
    # The participants change: one leaves the workspace, comes back and is written to again.
    gone = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{peer.id}")
    assert gone.status_code == 204, gone.text
    await api.add(world.owner, world.acme, peer)
    assert (await open_direct(world.editor, world.acme, peer))["id"] == direct["id"]
    await mirror_now(direct, group)

    conversations = (
        await db.scalars(
            select(Conversation).where(
                Conversation.id.in_([uuid.UUID(direct["id"]), uuid.UUID(group["id"])])
            )
        )
    ).all()
    members = await audiences.list_audience_members(db, conversations[0].audience_id)
    assert world.editor.id in members
    events = await api.audit(world.owner, world.acme)
    logged = events[: len(events) - before]
    # Only that someone left the workspace and came back.
    assert {event["target_type"] for event in logged} <= {"user", "invite"}
    private = [direct["id"], group["id"], *(str(row.audience_id) for row in conversations)]
    assert not [word for word in (*private, "between-us") if word in str(logged)]


async def test_the_audit_log_of_a_private_channel_has_ids_and_no_content(
    api: Api, world: World, peer: Actor
) -> None:
    private = await create_channel(
        world.editor,
        world.general,
        "Reorg",
        is_private=True,
        topic="Who leaves",
        description="The list of names",
    )
    await add_member(world.editor, private, peer)
    renamed = await world.editor.client.patch(
        f"/conversations/{private['id']}", json={"name": "Layoffs", "topic": "Who stays"}
    )
    assert renamed.status_code == 200, renamed.text
    said, _ = await said_with_a_file(world.editor, private, "confidential figures")
    await world.editor.client.patch(f"/messages/{said['id']}", json={"body": "confidential sums"})
    assert (await world.editor.client.delete(f"/messages/{said['id']}")).status_code == 204
    assert (await peer.client.post(f"/conversations/{private['id']}/leave")).status_code == 204
    await mirror_now(private)

    logged = await api.audit(world.owner, world.acme)
    written = str(logged)
    for content in ("Reorg", "Layoffs", "Who", "names", "confidential", "plan.txt"):
        assert content not in written, content
    # What happened to it is recorded with ids and the person who did it.
    about = {
        event["action"]: event
        for event in logged
        if event["target_type"] in ("conversation", "audience")
    }
    assert set(about) == {
        "conversation.create",
        "conversation.update",
        "conversation_member.add",
        "conversation_member.remove",
        "audience.create",
        "audience.change_members",
    }
    assert about["conversation.update"]["metadata"]["fields"] == ["name", "topic"]
    assert about["conversation_member.remove"]["metadata"]["user_id"] == str(peer.id)
    changes = [
        event["metadata"] for event in logged if event["action"] == "audience.change_members"
    ]
    assert {"added": [], "removed": [str(peer.id)]} in changes
    assert {event["actor"]["user_id"] for event in about.values()} == {
        str(world.editor.id),
        str(peer.id),
    }


async def test_a_channel_is_closed_below_its_level_and_outside_its_project(
    world: World, peer: Actor
) -> None:
    restricted = await create_channel(world.admin, world.general, "Board", level_rank=20)
    in_secret = await create_channel(world.owner, world.secret, "Deal")
    figures = await post(world.admin, restricted, f"restricted-figures {mention(peer)}")
    deal = await post(world.owner, in_secret, f"secret-deal {mention(peer)}")

    for actor in (world.editor, peer, world.viewer, world.outsider):
        await assert_hidden(actor.client, world.acme, restricted, "restricted-figures")
        await assert_hidden(actor.client, world.acme, in_secret, "secret-deal")
        await assert_message_hidden(actor.client, figures)
        await assert_message_hidden(actor.client, deal)

    # Access comes from the project and the clearance, and only from them.
    await world.owner.client.post(
        f"/projects/{world.secret}/members", json={"user_id": str(peer.id), "role": None}
    )
    assert (await peer.client.get(f"/messages/{deal['id']}")).status_code == 200
    await assert_hidden(peer.client, world.acme, restricted, "restricted-figures")
    await world.owner.client.patch(
        f"/workspaces/{world.acme}/members/{peer.id}", json={"clearance_rank": 20}
    )
    assert (await peer.client.get(f"/messages/{figures['id']}")).status_code == 200
    await assert_hidden(world.editor.client, world.acme, in_secret, "secret-deal")


# --- Revocation -------------------------------------------------------------


async def test_a_suspended_member_reaches_nothing_until_reactivated(
    world: World, peer: Actor
) -> None:
    public = await create_channel(world.editor, world.general, "Launch")
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    direct = await open_direct(world.editor, world.acme, peer)
    messages = [
        await post(world.editor, conversation, f"suspended-test {mention(peer)}")
        for conversation in (public, private, direct)
    ]
    await peer.client.put(f"/messages/{messages[0]['id']}/saved")

    async def suspend(suspended: bool) -> None:
        response = await world.owner.client.patch(
            f"/workspaces/{world.acme}/members/{peer.id}",
            json={"status": "suspended" if suspended else "active"},
        )
        assert response.status_code == 200

    await suspend(True)
    for conversation, message in zip((public, private, direct), messages, strict=True):
        await assert_hidden(peer.client, world.acme, conversation, "suspended-test")
        await assert_message_hidden(peer.client, message)
    assert (await peer.client.get(f"/workspaces/{world.acme}/presence")).status_code == 404

    await suspend(False)
    notifications = (await peer.client.get("/messaging/notifications")).json()
    assert len(notifications["items"]) == 3
    assert (await peer.client.get(f"/messages/{messages[2]['id']}")).status_code == 200


async def test_a_removed_member_does_not_regain_private_channels_when_they_return(
    api: Api, world: World, peer: Actor
) -> None:
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    await add_member(world.editor, private, peer)
    direct = await open_direct(world.editor, world.acme, peer)
    await post(world.editor, private, "removed-test in the channel")
    said = await post(peer, direct, "removed-test see you")

    await world.owner.client.delete(f"/workspaces/{world.acme}/members/{peer.id}")
    for conversation in (private, direct):
        await assert_hidden(peer.client, world.acme, conversation, "removed-test")
    await assert_message_hidden(peer.client, said)
    # The conversation is still between the same two people for the one who stayed.
    kept = (await world.editor.client.get(f"/conversations/{direct['id']}")).json()
    assert set(kept["participant_ids"]) == {str(world.editor.id), str(peer.id)}

    await api.add(world.owner, world.acme, peer)
    await assert_hidden(peer.client, world.acme, private, "removed-test")
    await assert_hidden(peer.client, world.acme, direct, "removed-test")
    back = await open_direct(world.editor, world.acme, peer)
    assert back["id"] == direct["id"]
    assert [item["body"] for item in (await history(peer, direct))["items"]] == [said["body"]]
    await assert_hidden(peer.client, world.acme, private, "removed-test in")


# --- Access tokens ----------------------------------------------------------


async def test_a_token_without_the_conversations_option_stays_out_of_private_audiences(
    api: Api, world: World, peer: Actor
) -> None:
    public = await create_channel(world.editor, world.general, "Launch")
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    direct = await open_direct(world.editor, world.acme, peer)
    in_public = await post(peer, public, f"token-test public {mention(world.editor)}")
    in_private = await post(world.editor, private, "token-test private")
    in_direct = await post(peer, direct, f"token-test direct {mention(world.editor)}")
    plain, _ = await api.token(world.editor)
    conversational, _ = await api.token(world.editor, include_conversations=True)

    for conversation, message in ((private, in_private), (direct, in_direct)):
        await assert_hidden(plain, world.acme, conversation, "token-test private")
        await assert_hidden(plain, world.acme, conversation, "token-test direct")
        await assert_message_hidden(plain, message)
        assert (await conversational.get(f"/messages/{message['id']}")).status_code == 200
    # A public channel is ordinary content of its project: any token of the person reads it.
    assert (await plain.get(f"/messages/{in_public['id']}")).status_code == 200
    posted = await plain.post(f"/conversations/{public['id']}/messages", json={"body": "by token"})
    assert posted.status_code == 201
    found = await plain.get(f"/workspaces/{world.acme}/messages/search", params={"q": "token-test"})
    assert [item["id"] for item in found.json()["items"]] == [in_public["id"]]
    listed = (await plain.get("/messaging/notifications")).json()
    assert [item["message_id"] for item in listed["items"]] == [in_public["id"]]
    assert listed["unread_count"] == 1
    everything = (await conversational.get("/messaging/notifications")).json()
    assert everything["unread_count"] == 2


async def test_token_limits_apply_to_messages_search_and_notifications(
    api: Api, world: World, peer: Actor
) -> None:
    internal = await create_channel(world.owner, world.general, "Launch")
    lobby = await create_channel(world.owner, world.general, "Lobby", level_rank=0)
    direct = await open_direct(world.owner, world.acme, peer)
    messages = {
        name: await post(peer, conversation, f"limit-test {name} {mention(world.owner)}")
        for name, conversation in (("internal", internal), ("lobby", lobby), ("direct", direct))
    }

    async def found(**limits) -> tuple[set[str], set[str]]:
        """What a token of the owner finds by search and in its notifications."""
        client, _ = await api.token(world.owner, include_conversations=True, **limits)
        search = await client.get(
            f"/workspaces/{world.acme}/messages/search", params={"q": "limit-test"}
        )
        listed = await client.get("/messaging/notifications")
        names = {message["id"]: name for name, message in messages.items()}
        return (
            {names[item["id"]] for item in search.json()["items"]} if search.is_success else set(),
            {names[item["message_id"]] for item in listed.json()["items"]},
        )

    everything = {"internal", "lobby", "direct"}
    assert await found() == (everything, everything)
    assert await found(max_level_rank=0) == ({"lobby"}, {"lobby"})
    assert await found(project_ids=[world.general]) == (
        {"internal", "lobby"},
        {"internal", "lobby"},
    )
    assert await found(project_ids=[world.secret]) == (set(), set())
    assert await found(workspace_id=world.other) == (set(), set())
    capped, _ = await api.token(world.owner, include_conversations=True, max_level_rank=0)
    await assert_hidden(capped, world.acme, internal, "limit-test internal")
    await assert_hidden(capped, world.acme, direct, "limit-test direct")
    await assert_message_hidden(capped, messages["direct"])


async def test_a_read_only_token_reads_conversations_and_changes_nothing(
    api: Api, world: World, peer: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    direct = await open_direct(world.editor, world.acme, peer)
    message = await post(world.editor, direct, "hello")
    client, _ = await api.token(world.editor, read_only=True, include_conversations=True)

    assert (await client.get(f"/workspaces/{world.acme}/conversations")).status_code == 200
    writes = [
        client.post(f"/conversations/{direct['id']}/messages", json={"body": "x"}),
        client.post(f"/conversations/{direct['id']}/attachments", files={"file": ("a", b"a")}),
        client.post(f"/conversations/{direct['id']}/read", json={}),
        client.post(f"/conversations/{direct['id']}/typing", json={}),
        client.post(f"/conversations/{channel['id']}/leave"),
        client.patch(f"/conversations/{channel['id']}", json={"topic": "x"}),
        client.patch(f"/messages/{message['id']}", json={"body": "x"}),
        client.put(f"/messages/{message['id']}/reactions/👍"),
        client.put(f"/messages/{message['id']}/saved"),
        client.delete(f"/messages/{message['id']}"),
        client.put("/messaging/status", json={"text": "x"}),
        client.post("/messaging/notifications/read", json={}),
    ]
    assert {(await request).status_code for request in writes} == {403}
    read = await client.get(f"/conversations/{direct['id']}/messages")
    assert [item["body"] for item in read.json()["items"]] == ["hello"]


async def test_a_workspace_requiring_two_step_closes_every_messaging_route_to_other_sessions(
    world: World, peer: Actor
) -> None:
    """Conversations, messages, lists and search: all of the workspace, none without it."""
    channel = await create_channel(world.editor, world.general, "Launch")
    direct = await open_direct(world.editor, world.acme, peer)
    said = await post(world.editor, channel, "the falcon flies")
    told = await post(peer, direct, "the falcon between the two of us")
    await enrol(world.owner)
    required = await world.owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"require_two_step": True}
    )
    assert required.status_code == 200, required.text
    editor = world.editor.client

    for conversation in (channel, direct):
        assert set(await reachable(editor, conversation)) <= {403, 404}
    for message in (said, told):
        url = f"/messages/{message['id']}"
        requests = [
            editor.get(url),
            editor.patch(url, json={"body": "x"}),
            editor.delete(url),
            editor.get(f"{url}/revisions"),
            editor.get(f"{url}/thread"),
            editor.put(f"{url}/reactions/👍"),
            editor.put(f"{url}/pin"),
            editor.put(f"{url}/saved"),
            editor.put(f"{url}/follow"),
        ]
        assert {(await request).status_code for request in requests} <= {403, 404}
    for path, params in (
        (f"/workspaces/{world.acme}/conversations", {"include_archived": True}),
        (f"/workspaces/{world.acme}/channels", {}),
        (f"/workspaces/{world.acme}/messages/search", {"q": "falcon"}),
        (f"/workspaces/{world.acme}/saved-messages", {}),
    ):
        response = await editor.get(path, params=params)
        assert (response.status_code, response.json()["code"]) == (
            403,
            "workspace.two_step_required",
        ), path
    notifications = await editor.get("/messaging/notifications")
    assert "falcon" not in notifications.text
    assert channel["id"] not in notifications.text
    created = [
        await editor.post(f"/projects/{world.general}/channels", json={"name": "mine"}),
        await editor.post(
            f"/workspaces/{world.acme}/direct-conversations", json={"user_ids": [str(peer.id)]}
        ),
    ]
    assert {response.status_code for response in created} <= {403, 404}

    # With two-step verification on, the same session reads and writes again.
    await enrol(world.editor)
    assert [item["body"] for item in (await history(world.editor, channel))["items"]] == [
        "the falcon flies"
    ]
    assert (await editor.post(f"/conversations/{channel['id']}/read", json={})).status_code < 300


async def test_refusals_carry_stable_codes(world: World, peer: Actor) -> None:
    channel = await create_channel(world.editor, world.general, "Launch")
    private = await create_channel(world.editor, world.general, "Reorg", is_private=True)
    message = await post(world.editor, channel, "first")
    messages = f"/conversations/{channel['id']}/messages"
    stranger = {"user_ids": [str(uuid.uuid4())]}

    refusals = [
        await world.owner.client.get(f"/conversations/{private['id']}"),
        await peer.client.post(f"/projects/{world.general}/channels", json={"name": "launch"}),
        await peer.client.patch(f"/conversations/{channel['id']}", json={"topic": "Mine"}),
        await peer.client.patch(f"/messages/{message['id']}", json={"body": "edited"}),
        await peer.client.get(f"/messages/{uuid.uuid4()}"),
        await peer.client.post(messages, json={"body": "  "}),
        await peer.client.get(f"{messages}?before={message['id']}&after={message['id']}"),
        await peer.client.post(f"/workspaces/{world.acme}/direct-conversations", json=stranger),
    ]

    assert [(response.status_code, response.json()["code"]) for response in refusals] == [
        (404, "conversation.not_found"),
        (409, "conversation.name_taken"),
        (403, "conversation.manager_required"),
        (403, "message.not_author"),
        (404, "message.not_found"),
        (422, "message.empty"),
        (422, "messaging.one_anchor"),
        (404, "conversation.participant_not_found"),
    ]
