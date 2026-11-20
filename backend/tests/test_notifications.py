"""The notification centre: what is created, for whom, and what a reader still sees of it."""

import uuid
from datetime import UTC, datetime, timedelta

from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, join, mention, open_direct, post


async def centre(actor: Actor, **params) -> dict:
    response = await actor.client.get("/notifications", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def kinds(actor: Actor, **params) -> list[str]:
    return [item["kind"] for item in (await centre(actor, **params))["items"]]


async def total(actor: Actor) -> int:
    response = await actor.client.get("/notifications/counts")
    assert response.status_code == 200, response.text
    return response.json()["total"]


def text(value: str) -> list[dict]:
    return [{"type": "text", "text": value, "marks": []}]


def comment_mention(user: Actor) -> dict:
    return {"type": "userMention", "attrs": {"userId": str(user.id)}}


async def page(actor: Actor, project_id: str, title: str = "Plan") -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/pages", json={"title": title, "level_rank": 0}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def open_thread(actor: Actor, page_id: str, body: list[dict]) -> dict:
    response = await actor.client.post(
        "/comment-threads", json={"target_type": "page", "target_id": page_id, "body": body}
    )
    assert response.status_code == 201, response.text
    return response.json()["thread"]


# --- Messages ---------------------------------------------------------------------


async def test_a_mention_reads_with_the_place_and_the_text_rendered_now(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "launch", level_rank=0)
    await join(world.viewer, channel)
    message = await post(world.editor, channel, f"{mention(world.viewer)} ready for Friday?")
    listed = await centre(world.viewer)
    assert listed["unread_count"] == 1
    item = listed["items"][0]
    assert item["kind"] == "mention"
    assert item["place"] == "#launch"
    assert item["excerpt"] == "@Viewer ready for Friday?"
    assert item["source"] == {"type": "conversation", "id": channel["id"]}
    assert item["target"] == {"type": "message", "id": message["id"]}
    slug = (await world.viewer.client.get(f"/workspaces/{world.acme}")).json()["slug"]
    assert item["path"] == f"/w/{slug}/c/{channel['id']}?message={message['id']}"
    # A reply opens in its thread.
    reply = await post(
        world.editor, channel, f"{mention(world.viewer)} and", thread_root_id=message["id"]
    )
    [replied, _] = (await centre(world.viewer))["items"]
    assert replied["path"] == f"/w/{slug}/c/{channel['id']}/t/{message['id']}?message={reply['id']}"
    await world.viewer.client.post("/notifications/read", json={"target_id": reply["id"]})
    counts = (await world.viewer.client.get("/notifications/counts")).json()
    assert counts == {"total": 1, "workspaces": [{"workspace_id": world.acme, "unread": 1}]}
    # The author is never notified of their own message.
    assert await total(world.editor) == 0


async def test_leaving_a_private_channel_takes_its_notifications_out_of_list_and_count(
    world: World,
) -> None:
    channel = await create_channel(world.editor, world.general, "inner", is_private=True)
    assert (await add_member(world.editor, channel, world.admin)).status_code == 200
    await post(world.editor, channel, f"{mention(world.admin)} a secret plan")
    assert await kinds(world.admin) == ["mention", "conversation_added"]
    left = await world.admin.client.post(f"/conversations/{channel['id']}/leave")
    assert left.status_code == 204
    assert await centre(world.admin) == {"items": [], "has_more": False, "unread_count": 0}
    assert await total(world.admin) == 0


async def test_a_level_raise_hides_the_notification_and_its_text(world: World) -> None:
    channel = await create_channel(world.admin, world.general, "ops")
    await join(world.editor, channel)
    await post(world.admin, channel, f"{mention(world.editor)} numbers attached")
    assert await total(world.editor) == 1
    raised = await world.admin.client.patch(
        f"/conversations/{channel['id']}", json={"level_rank": 20}
    )
    assert raised.status_code == 200
    assert (await centre(world.editor))["items"] == []
    assert await total(world.editor) == 0


async def test_being_added_is_read_by_opening_the_conversation(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "welcome", level_rank=0)
    assert (await add_member(world.editor, channel, world.viewer)).status_code == 200
    item = (await centre(world.viewer))["items"][0]
    assert (item["kind"], item["actor_id"], item["place"]) == (
        "conversation_added",
        str(world.editor.id),
        "#welcome",
    )
    await world.viewer.client.post(f"/conversations/{channel['id']}/read", json={})
    assert await total(world.viewer) == 0
    # Joining by oneself notifies nobody.
    other = await create_channel(world.editor, world.general, "self-serve")
    await join(world.admin, other)
    assert await total(world.admin) == 0


async def test_muting_until_a_time_silences_until_then(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "noisy", level_rank=0)
    await join(world.viewer, channel)
    url = f"/conversations/{channel['id']}/preferences"
    later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    response = await world.viewer.client.patch(url, json={"muted_until": later})
    assert response.json()["membership"]["muted_until"] is not None
    await post(world.editor, channel, f"{mention(world.viewer)} one")
    assert await total(world.viewer) == 0
    earlier = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    await world.viewer.client.patch(url, json={"muted_until": earlier})
    await post(world.editor, channel, f"{mention(world.viewer)} two")
    assert await total(world.viewer) == 1


async def test_deactivated_accounts_are_not_notified(world: World) -> None:
    channel = await create_channel(world.editor, world.general, "all-hands", level_rank=0)
    await join(world.viewer, channel)
    deactivated = await world.owner.client.patch(
        f"/instance/users/{world.viewer.id}", json={"is_active": False}
    )
    assert deactivated.status_code == 200, deactivated.text
    await post(world.editor, channel, f"{mention(world.viewer)} hello")
    from syna.db import SessionLocal
    from syna.notifications.models import Notification

    async with SessionLocal() as session:
        from sqlalchemy import select

        rows = await session.scalars(
            select(Notification).where(Notification.user_id == world.viewer.id)
        )
        assert rows.all() == []


# --- Comments --------------------------------------------------------------------------


async def test_comment_mentions_replies_and_resolutions(world: World) -> None:
    plan = await page(world.editor, world.general, "Roadmap")
    thread = await open_thread(
        world.admin, plan["id"], [comment_mention(world.viewer), *text(" can you check?")]
    )
    # The creator of the page hears of the thread; the person mentioned of the mention.
    assert await kinds(world.editor) == ["comment_thread_opened"]
    viewer = (await centre(world.viewer))["items"][0]
    assert (viewer["kind"], viewer["place"], viewer["excerpt"]) == (
        "comment_mention",
        "Roadmap",
        "@ can you check?",
    )
    slug = (await world.viewer.client.get(f"/workspaces/{world.acme}")).json()["slug"]
    project = (await world.viewer.client.get(f"/projects/{world.general}")).json()["slug"]
    assert viewer["path"] == f"/w/{slug}/p/{project}/pages/{plan['id']}?thread={thread['id']}"
    reply = await world.viewer.client.post(
        f"/comment-threads/{thread['id']}/comments", json={"body": text("Done")}
    )
    assert reply.status_code == 201
    assert await kinds(world.admin) == ["comment_reply"]
    resolved = await world.admin.client.post(f"/comment-threads/{thread['id']}/resolve")
    assert resolved.status_code in (200, 204)
    assert (await kinds(world.editor))[0] == "comment_thread_resolved"
    assert (await kinds(world.viewer))[0] == "comment_thread_resolved"
    # Marking a thread read reads everything about it.
    marked = await world.editor.client.post("/notifications/read", json={"thread_id": thread["id"]})
    assert marked.json() == {"updated": 2}


async def test_a_trashed_page_takes_its_comment_notifications_away(world: World) -> None:
    plan = await page(world.editor, world.general, "Budget")
    await open_thread(world.admin, plan["id"], [comment_mention(world.viewer), *text(" see")])
    assert await total(world.viewer) == 1
    trashed = await world.editor.client.delete(f"/pages/{plan['id']}")
    assert trashed.status_code in (200, 204), trashed.text
    assert await total(world.viewer) == 0
    assert (await centre(world.viewer))["items"] == []


async def test_a_deleted_comment_takes_its_notification_with_it(world: World) -> None:
    plan = await page(world.editor, world.general, "Notes")
    thread = await open_thread(world.admin, plan["id"], text("first"))
    second = await world.admin.client.post(
        f"/comment-threads/{thread['id']}/comments",
        json={"body": [comment_mention(world.viewer), *text(" look")]},
    )
    assert await total(world.viewer) == 1
    deleted = await world.admin.client.delete(f"/comments/{second.json()['comment']['id']}")
    assert deleted.status_code == 204
    assert await total(world.viewer) == 0


# --- Reading ------------------------------------------------------------------------------


async def test_marking_one_all_or_a_place_and_paging(api: Api, world: World) -> None:
    channel = await create_channel(world.editor, world.general, "busy", level_rank=0)
    await join(world.viewer, channel)
    for number in range(4):
        await post(world.editor, channel, f"{mention(world.viewer)} {number}")
    plan = await page(world.editor, world.general, "Spec")
    await open_thread(world.admin, plan["id"], [comment_mention(world.viewer), *text(" hi")])
    first = await centre(world.viewer, limit=3)
    assert (len(first["items"]), first["has_more"]) == (3, True)
    rest = await centre(world.viewer, limit=3, before=first["items"][-1]["id"])
    assert (len(rest["items"]), rest["has_more"]) == (2, False)
    one = first["items"][1]["id"]
    patched = await world.viewer.client.patch(f"/notifications/{one}", json={"read": True})
    assert patched.json()["read_at"] is not None
    assert await total(world.viewer) == 4
    by_page = await world.viewer.client.post("/notifications/read", json={"page_id": plan["id"]})
    assert by_page.json() == {"updated": 1}
    by_conversation = await world.viewer.client.post(
        "/notifications/read", json={"conversation_id": channel["id"]}
    )
    assert by_conversation.json() == {"updated": 3}
    assert await kinds(world.viewer, unread=True) == []
    # Someone else's notification cannot be touched.
    assert (
        await world.editor.client.patch(f"/notifications/{one}", json={"read": False})
    ).status_code == 404
    unknown = await world.viewer.client.get("/notifications", params={"before": str(uuid.uuid4())})
    assert unknown.status_code == 404


async def test_tokens_see_conversation_notifications_only_as_they_read_conversations(
    api: Api, world: World
) -> None:
    channel = await create_channel(world.editor, world.general, "open", level_rank=0)
    await join(world.viewer, channel)
    await post(world.editor, channel, f"{mention(world.viewer)} in the open")
    direct = await open_direct(world.editor, world.acme, world.viewer)
    await post(world.editor, direct, "just between us")
    plan = await page(world.editor, world.general, "Spec")
    await open_thread(world.admin, plan["id"], [comment_mention(world.viewer), *text(" hi")])

    async def seen(client) -> tuple[list[str], int]:
        listed = (await client.get("/notifications")).json()
        counted = (await client.get("/notifications/counts")).json()
        assert listed["unread_count"] == counted["total"]
        return sorted(item["kind"] for item in listed["items"]), counted["total"]

    full, _ = await api.token(world.viewer, include_conversations=True)
    assert await seen(full) == (["comment_mention", "direct_message", "mention"], 3)
    # Without the conversations option: no conversation at all, neither rows nor counts.
    plain, _ = await api.token(world.viewer)
    assert await seen(plain) == (["comment_mention"], 1)
    # Limited to a level or to projects: never a direct conversation.
    capped, _ = await api.token(world.viewer, include_conversations=True, max_level_rank=0)
    assert await seen(capped) == (["comment_mention", "mention"], 2)
    scoped, _ = await api.token(
        world.viewer, include_conversations=True, project_ids=[world.general]
    )
    assert await seen(scoped) == (["comment_mention", "mention"], 2)


async def test_marking_read_in_bulk_reaches_only_what_the_caller_reads(
    api: Api, world: World
) -> None:
    private = await create_channel(
        world.editor, world.general, "board", is_private=True, level_rank=0
    )
    assert (await add_member(world.editor, private, world.viewer)).status_code == 200
    await post(world.editor, private, f"{mention(world.viewer)} the numbers")
    direct = await open_direct(world.editor, world.acme, world.viewer)
    await post(world.editor, direct, "between us")
    plan = await page(world.editor, world.general, "Spec")
    await open_thread(world.admin, plan["id"], [comment_mention(world.viewer), *text(" hi")])
    # The editor is also a viewer of Other, where a comment names them.
    other_plan = await page(world.outsider, world.other_general, "Other spec")
    await open_thread(world.owner, other_plan["id"], [comment_mention(world.editor), *text(" x")])

    plain, _ = await api.token(world.viewer)
    for url, body in [
        ("/notifications/read", {"conversation_id": private["id"]}),
        ("/messaging/notifications/read", {"conversation_id": private["id"]}),
    ]:
        marked = await plain.post(url, json=body)
        assert marked.json() == {"updated": 0}, url
    assert await total(world.viewer) == 4  # mention, added, direct message, comment
    # An empty body reads only what the token reads: here, the comment.
    assert (await plain.post("/notifications/read", json={})).json() == {"updated": 1}
    assert (await plain.post("/messaging/notifications/read", json={})).json() == {"updated": 0}
    assert sorted(await kinds(world.viewer, unread=True)) == [
        "conversation_added",
        "direct_message",
        "mention",
    ]
    capped, _ = await api.token(world.viewer, include_conversations=True, max_level_rank=0)
    assert (await capped.post("/notifications/read", json={})).json() == {"updated": 2}
    assert await kinds(world.viewer, unread=True) == ["direct_message"]

    # A token of one workspace leaves the other alone.
    acme_only, _ = await api.token(world.editor, workspace_id=world.acme)
    assert (await acme_only.post("/notifications/read", json={})).json() == {"updated": 1}
    assert await kinds(world.editor, unread=True) == ["comment_mention"]


async def test_the_centre_spans_workspaces_and_marks_one_or_all(world: World) -> None:
    channel = await create_channel(world.owner, world.general, "news")
    await join(world.editor, channel)
    await post(world.owner, channel, f"{mention(world.editor)} here")
    other_plan = await page(world.outsider, world.other_general, "Other spec")
    await open_thread(world.owner, other_plan["id"], [comment_mention(world.editor), *text(" x")])

    everything = (await centre(world.editor))["items"]
    assert [item["workspace_id"] for item in everything] == [world.other, world.acme]
    assert [
        i["workspace_id"] for i in (await centre(world.editor, workspace_id=world.acme))["items"]
    ] == [world.acme]
    assert (await centre(world.editor))["unread_count"] == 2

    here = await world.editor.client.post("/notifications/read", json={"workspace_id": world.acme})
    assert here.json() == {"updated": 1}
    assert await kinds(world.editor, unread=True) == ["comment_mention"]
    assert (await world.editor.client.post("/notifications/read", json={})).json() == {"updated": 1}
    assert await total(world.editor) == 0


# --- Settings --------------------------------------------------------------------------------


async def test_notification_settings_have_defaults_and_validate(world: World) -> None:
    url = "/notifications/settings"
    defaults = (await world.viewer.client.get(url)).json()
    assert defaults["email_enabled"] is True
    assert defaults["email_delay_minutes"] == 10
    assert defaults["message_text"] is None
    assert defaults["time_zone"] == "UTC"
    changed = await world.viewer.client.patch(
        url,
        json={
            "quiet_from": "22:00:00",
            "quiet_until": "07:00:00",
            "time_zone": "Europe/Rome",
            "message_text": "full",
            "email_delay_minutes": 30,
        },
    )
    assert changed.status_code == 200, changed.text
    assert (await world.viewer.client.get(url)).json()["time_zone"] == "Europe/Rome"
    half = await world.viewer.client.patch(url, json={"quiet_until": None})
    assert half.status_code == 422
    assert (
        await world.viewer.client.patch(url, json={"time_zone": "Mars/Base"})
    ).status_code == 422
    settings = (await world.owner.client.get(f"/workspaces/{world.acme}/settings")).json()
    assert (settings["notification_text"], settings["notification_text_limit"]) == (
        "summary",
        "full",
    )


def test_quiet_hours_and_pauses_hold_deliveries() -> None:
    from datetime import time

    from syna.notifications.preferences import NotificationPreferences, held_until

    night = NotificationPreferences(
        quiet_from=time(22), quiet_until=time(7), time_zone="Europe/Rome"
    )
    at_midnight = datetime(2026, 1, 10, 23, 30, tzinfo=UTC)  # 00:30 in Rome
    assert held_until(night, at_midnight) == datetime(2026, 1, 11, 6, 0, tzinfo=UTC)
    assert held_until(night, datetime(2026, 1, 10, 12, 0, tzinfo=UTC)) is None
    paused = NotificationPreferences(paused_until=at_midnight + timedelta(days=1))
    assert held_until(paused, at_midnight) == at_midnight + timedelta(days=1)
