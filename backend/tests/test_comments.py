"""Comment threads on pages and memory items.

Acme's General project has the default level 10. Its people read up to their
clearance: owner (everything), admin (20), editor (10), viewer (0). Secret is a
private project that only the owner and the admin reach. The outsider belongs
to another workspace only.
"""

import uuid
from collections.abc import Iterator

import pytest
from pycrdt import XmlElement, XmlFragment, XmlText
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.audiences import service as audiences
from syna.comments.models import Comment, CommentThread
from syna.db import SessionLocal
from syna.memory import service as memory
from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import document, service, tasks

from .conftest import Actor, World
from .test_notifications import kinds as notification_kinds
from .test_whiteboards import create as create_board

NOTIFYING = (
    "comment_thread.create",
    "comment.reply",
    "comment.mention",
    "comment_thread.resolve",
    "comment_thread.reopen",
)


@pytest.fixture
def notified() -> Iterator[list[events.Event]]:
    seen: list[events.Event] = []

    async def handler(session: AsyncSession, event: events.Event) -> None:
        seen.append(event)

    events.subscribe(handler, actions=NOTIFYING)
    yield seen
    events.unsubscribe(handler)


# --- Helpers ----------------------------------------------------------------


def text(value: str) -> list[dict]:
    return [{"type": "text", "text": value, "marks": []}]


def mention(user: Actor) -> dict:
    return {"type": "userMention", "attrs": {"userId": str(user.id)}}


async def page(actor: Actor, project_id: str, title: str = "Plan", **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/pages", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def note(actor: Actor, project_id: str, title: str, level_rank: int = 0) -> dict:
    response = await actor.client.post(
        "/memory/items",
        json={
            "project_id": project_id,
            "title": title,
            "body": f"Body of {title}",
            "level_rank": level_rank,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def open_thread(
    actor: Actor,
    target_id: str,
    body: list[dict] | None = None,
    *,
    target_type: str = "page",
    expect: int = 201,
    **fields,
) -> dict:
    response = await actor.client.post(
        "/comment-threads",
        json={
            "target_type": target_type,
            "target_id": target_id,
            "body": body or text("A question"),
            **fields,
        },
    )
    assert response.status_code == expect, response.text
    return response.json()


async def reply(actor: Actor, thread_id: str, body: list[dict], expect: int = 201) -> dict:
    response = await actor.client.post(
        f"/comment-threads/{thread_id}/comments", json={"body": body}
    )
    assert response.status_code == expect, response.text
    return response.json()


async def threads(
    actor: Actor, target_id: str, *, target_type: str = "page", expect: int = 200, **params
) -> dict:
    response = await actor.client.get(
        "/comment-threads",
        params={"target_type": target_type, "target_id": target_id, **params},
    )
    assert response.status_code == expect, response.text
    return response.json()


async def counts(actor: Actor, *target_ids: str, target_type: str = "page") -> dict:
    response = await actor.client.get(
        "/comment-threads/counts",
        params={"target_type": target_type, "target_id": list(target_ids)},
    )
    assert response.status_code == 200, response.text
    return {row["target_id"]: (row["open"], row["resolved"]) for row in response.json()}


def build(*runs: tuple[str, str | None], mark: str = document.COMMENT_ANCHOR) -> tuple:
    """One paragraph of text runs; a run with a thread id carries its anchor mark."""
    doc = document.load(None)
    fragment = doc.get(document.FRAGMENT, type=XmlFragment)
    with doc.transaction():
        group = fragment.children.append(XmlElement("blockGroup"))
        container = group.children.append(XmlElement("blockContainer", {"id": "b1"}))
        paragraph = container.children.append(XmlElement("paragraph"))
        content = paragraph.children.append(XmlText())
        for value, thread_id in runs:
            attrs = {mark: {document.ANCHOR_ATTRIBUTE: thread_id}} if thread_id else {}
            content.insert(len(content), value, attrs)
    plain, snapshot = document.derive(doc)
    return doc.get_update(), plain, snapshot


async def store(page_id: str, *runs: tuple[str, str | None], **kwargs) -> None:
    state, plain, snapshot = build(*runs, **kwargs)
    async with SessionLocal() as session:
        await service.store_content(
            session, uuid.UUID(page_id), state=state, text=plain, snapshot=snapshot, editor_id=None
        )
        await session.commit()


NOT_FOUND_THREAD = {
    "detail": "Comment thread not found",
    "code": "comment_thread.not_found",
    "params": {},
}
NOT_FOUND_TARGET = {
    "detail": "There is nothing to comment on here",
    "code": "comment_target.not_found",
    "params": {},
}


async def hidden_from(actor: Actor, target_id: str, thread_id: str, comment_id: str) -> None:
    """Everything about the thread answers as if it did not exist."""
    assert await threads(actor, target_id, expect=404) == NOT_FOUND_TARGET
    assert await counts(actor, target_id) == {}
    response = await actor.client.get(f"/comment-threads/{thread_id}")
    assert (response.status_code, response.json()) == (404, NOT_FOUND_THREAD)
    response = await actor.client.get(f"/comment-threads/{thread_id}/comments")
    assert response.status_code == 404
    assert (await reply(actor, thread_id, text("Hi"), expect=404))["code"] == (
        "comment_thread.not_found"
    )
    for request in (
        actor.client.patch(f"/comments/{comment_id}", json={"body": text("x")}),
        actor.client.delete(f"/comments/{comment_id}"),
        actor.client.put(f"/comments/{comment_id}/reactions/👍"),
        actor.client.post(f"/comment-threads/{thread_id}/resolve"),
    ):
        response = await request
        assert response.status_code == 404, response.text
    mine = await actor.client.get("/comment-threads/mine")
    assert thread_id not in {row["id"] for row in mine.json()["items"]}


# --- Life cycle ---------------------------------------------------------------


async def test_a_thread_from_opening_to_resolution(world: World, notified: list) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    created = await open_thread(world.editor, target["id"], text("Is this **final**?"))
    thread = created["thread"]
    assert created["mentioned_without_access"] == []
    assert thread["status"] == "open"
    assert thread["anchored"] is False
    assert thread["detached"] is False
    assert thread["created_by"] == {
        "id": str(world.editor.id),
        "name": "Editor",
        "invited": None,
    }
    assert thread["comment_count"] == 1
    assert thread["can_resolve"] is True
    first = thread["comments"][0]
    assert first["body"] == text("Is this **final**?")
    assert (first["can_edit"], first["can_delete"], first["deleted"]) == (True, True, False)

    # Viewers comment where they can read.
    posted = await reply(world.viewer, thread["id"], [*text("Not yet"), {"type": "hardBreak"}])
    assert posted["comment"]["author"]["id"] == str(world.viewer.id)

    listed = await threads(world.owner, target["id"])
    assert [t["id"] for t in listed["items"]] == [thread["id"]]
    assert [c["author"]["name"] for c in listed["items"][0]["comments"]] == ["Editor", "Viewer"]
    # Seen by the owner: neither comment is theirs, but the owner may delete any.
    assert [(c["can_edit"], c["can_delete"]) for c in listed["items"][0]["comments"]] == [
        (False, True),
        (False, True),
    ]
    assert await counts(world.viewer, target["id"]) == {target["id"]: (1, 0)}

    edited = await world.viewer.client.patch(
        f"/comments/{posted['comment']['id']}", json={"body": text("Not yet, sorry")}
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["comment"]["edited_at"] is not None
    assert edited.json()["comment"]["body"] == text("Not yet, sorry")
    others = await world.editor.client.patch(
        f"/comments/{posted['comment']['id']}", json={"body": text("Hijack")}
    )
    assert others.status_code == 403
    assert others.json()["code"] == "comment.not_author"

    for emoji in ("👍", "👍", "🎉"):
        assert (
            await world.editor.client.put(f"/comments/{first['id']}/reactions/{emoji}")
        ).status_code == 204
    assert (
        await world.owner.client.put(f"/comments/{first['id']}/reactions/👍")
    ).status_code == 204
    detail = (await world.editor.client.get(f"/comment-threads/{thread['id']}")).json()
    assert detail["thread"]["comments"][0]["reactions"] == [
        {"emoji": "👍", "count": 2, "mine": True},
        {"emoji": "🎉", "count": 1, "mine": True},
    ]
    assert (
        await world.editor.client.delete(f"/comments/{first['id']}/reactions/🎉")
    ).status_code == 204

    # A viewer who did not open the thread cannot resolve it; its author and editors can.
    refused = await world.viewer.client.post(f"/comment-threads/{thread['id']}/resolve")
    assert refused.status_code == 403
    assert refused.json()["code"] == "comment_thread.cannot_resolve"
    resolved = await world.editor.client.post(f"/comment-threads/{thread['id']}/resolve")
    assert resolved.status_code == 200
    assert resolved.json()["thread"]["status"] == "resolved"
    assert resolved.json()["thread"]["resolved_by"]["id"] == str(world.editor.id)
    assert (await threads(world.owner, target["id"]))["items"] == []
    assert len((await threads(world.owner, target["id"], status="resolved"))["items"]) == 1
    assert await counts(world.owner, target["id"]) == {target["id"]: (0, 1)}

    reopened = await world.owner.client.post(f"/comment-threads/{thread['id']}/reopen")
    assert reopened.json()["thread"]["status"] == "open"
    await world.owner.client.post(f"/comment-threads/{thread['id']}/resolve")
    # Replying opens a resolved thread again.
    await reply(world.owner, thread["id"], text("One more thing"))
    assert (await threads(world.owner, target["id"]))["items"][0]["status"] == "open"

    assert [event.action for event in notified] == [
        "comment_thread.create",
        "comment.reply",
        "comment_thread.resolve",
        "comment_thread.reopen",
        "comment_thread.resolve",
        "comment.reply",
    ]


async def test_threads_and_comments_are_paged(world: World) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    opened = [(await open_thread(world.owner, target["id"]))["thread"]["id"] for _ in range(3)]
    for index in range(4):
        await reply(world.editor, opened[0], text(f"Reply {index}"))

    first = await threads(world.owner, target["id"], limit=2, comments_limit=2)
    assert [t["id"] for t in first["items"]] == opened[:0:-1]
    second = await threads(world.owner, target["id"], limit=2, cursor=first["next_cursor"])
    assert [t["id"] for t in second["items"]] == opened[:1]
    assert second["next_cursor"] is None
    oldest = (
        await threads(world.owner, target["id"], cursor=first["next_cursor"], comments_limit=2)
    )["items"][0]
    assert oldest["comment_count"] == 5
    assert oldest["more_comments"] is True
    assert len(oldest["comments"]) == 2

    response = await world.owner.client.get(
        f"/comment-threads/{opened[0]}/comments",
        params={"after": oldest["comments"][-1]["id"], "limit": 2},
    )
    page_two = response.json()
    assert [c["body"][0]["text"] for c in page_two["items"]] == ["Reply 1", "Reply 2"]
    rest = await world.owner.client.get(
        f"/comment-threads/{opened[0]}/comments", params={"after": page_two["next_cursor"]}
    )
    assert [c["body"][0]["text"] for c in rest.json()["items"]] == ["Reply 3"]
    assert rest.json()["next_cursor"] is None


async def test_bodies_are_limited_to_inline_content(world: World) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    rich = [
        {"type": "text", "text": "bold", "marks": [{"type": "bold"}, {"type": "italic"}]},
        {
            "type": "text",
            "text": " link",
            "marks": [{"type": "link", "attrs": {"href": "https://example.com"}}],
        },
    ]
    assert (await open_thread(world.owner, target["id"], rich))["thread"]["comments"][0][
        "body"
    ] == rich
    for body in (
        text("   "),
        [{"type": "hardBreak"}],
        [{"type": "paragraph", "content": text("block")}],
        [
            {
                "type": "text",
                "text": "x",
                "marks": [{"type": "link", "attrs": {"href": "javascript:alert(1)"}}],
            }
        ],
        [{"type": "text", "text": "x", "marks": [{"type": "textColor"}]}],
        text("x" * 10_001),
    ):
        refused = await open_thread(world.owner, target["id"], body, expect=422)
        assert refused["code"] == "request.invalid"
    unknown = await open_thread(
        world.owner, target["id"], target_type="whiteboard_element", expect=422
    )
    assert unknown["code"] == "comment_target.unknown_type"


# --- Who sees what ------------------------------------------------------------


async def test_every_reader_sees_exactly_the_threads_of_what_they_can_read(
    world: World, api, notified: list
) -> None:
    target = await page(world.owner, world.general, level_rank=10)
    created = await open_thread(world.editor, target["id"])
    thread_id = created["thread"]["id"]
    comment_id = created["thread"]["comments"][0]["id"]

    for reader in (world.owner, world.admin, world.editor):
        assert len((await threads(reader, target["id"]))["items"]) == 1
        assert await counts(reader, target["id"]) == {target["id"]: (1, 0)}
    # Low clearance, another workspace.
    for outsider in (world.viewer, world.outsider):
        await hidden_from(outsider, target["id"], thread_id, comment_id)
        assert (await open_thread(outsider, target["id"], expect=404)) == NOT_FOUND_TARGET

    # A private project: the editor is not a member.
    secret = await page(world.owner, world.secret, level_rank=0)
    secret_thread = await open_thread(world.admin, secret["id"])
    await hidden_from(
        world.editor,
        secret["id"],
        secret_thread["thread"]["id"],
        secret_thread["thread"]["comments"][0]["id"],
    )

    # A token reaches only what its limits allow.
    limited, _ = await api.token(world.owner, max_level_rank=0)
    response = await limited.get(
        "/comment-threads", params={"target_type": "page", "target_id": target["id"]}
    )
    assert response.status_code == 404
    read_only, _ = await api.token(world.owner, read_only=True)
    response = await read_only.post(
        f"/comment-threads/{thread_id}/comments", json={"body": text("x")}
    )
    assert response.status_code == 403

    # Counts are asked for several targets at once: unreadable ones are left out.
    open_page = await page(world.owner, world.general, level_rank=0)
    assert await counts(world.viewer, open_page["id"], target["id"], str(uuid.uuid4())) == {
        open_page["id"]: (0, 0)
    }
    for event in notified:
        assert str(world.viewer.id) not in event.payload["recipient_ids"]
        assert str(world.outsider.id) not in event.payload["recipient_ids"]


async def test_a_level_raise_or_the_trash_hides_the_comments_at_once(
    db: AsyncSession, world: World
) -> None:
    target = await page(world.owner, world.general, level_rank=10)
    created = await open_thread(world.editor, target["id"])
    thread_id = created["thread"]["id"]
    comment_id = created["thread"]["comments"][0]["id"]

    raised = await world.owner.client.put(f"/pages/{target['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200
    await hidden_from(world.editor, target["id"], thread_id, comment_id)
    assert len((await threads(world.admin, target["id"]))["items"]) == 1

    lowered = await world.owner.client.put(
        f"/pages/{target['id']}/level", json={"level_rank": 10, "confirm_lowering": True}
    )
    assert lowered.status_code == 200
    assert len((await threads(world.editor, target["id"]))["items"]) == 1

    assert (await world.owner.client.delete(f"/pages/{target['id']}")).status_code == 204
    for reader in (world.owner, world.editor):
        await hidden_from(reader, target["id"], thread_id, comment_id)
    assert (await world.owner.client.post(f"/pages/{target['id']}/restore")).status_code == 200
    assert len((await threads(world.editor, target["id"]))["items"]) == 1

    # Purged with the page.
    await world.owner.client.delete(f"/pages/{target['id']}")
    assert (await world.owner.client.post(f"/pages/{target['id']}/purge")).status_code == 204
    assert await db.scalar(select(func.count()).select_from(CommentThread)) == 0
    assert await db.scalar(select(func.count()).select_from(Comment)) == 0


async def test_moving_a_page_to_a_private_project_hides_its_comments(world: World) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    created = await open_thread(world.editor, target["id"])
    moved = await world.owner.client.post(
        f"/pages/{target['id']}/move", json={"project_id": world.secret, "parent_id": None}
    )
    assert moved.status_code == 200, moved.text
    await hidden_from(
        world.editor, target["id"], created["thread"]["id"], created["thread"]["comments"][0]["id"]
    )
    assert len((await threads(world.admin, target["id"]))["items"]) == 1


async def test_memory_items_of_a_private_conversation_keep_their_audience(
    db: AsyncSession, world: World, notified: list
) -> None:
    chat = await note(world.owner, world.general, "Private channel", level_rank=0)
    audience = await audiences.create_audience(
        db, uuid.UUID(world.acme), [world.admin.id, world.viewer.id]
    )
    await memory.set_audience(db, [uuid.UUID(chat["id"])], audience.id)
    await db.commit()

    created = await open_thread(
        world.admin,
        chat["id"],
        [*text("cc "), mention(world.owner), mention(world.viewer)],
        target_type="memory_item",
    )
    # The owner of the workspace is not in the conversation: not notified, and the author is told.
    assert [user["id"] for user in created["mentioned_without_access"]] == [str(world.owner.id)]
    assert notified[-1].action == "comment.mention"
    assert notified[-1].payload["recipient_ids"] == [str(world.viewer.id)]
    thread_id = created["thread"]["id"]
    comment_id = created["thread"]["comments"][0]["id"]
    assert len((await threads(world.viewer, chat["id"], target_type="memory_item"))["items"]) == 1
    for outsider in (world.owner, world.editor):
        response = await outsider.client.get(
            "/comment-threads", params={"target_type": "memory_item", "target_id": chat["id"]}
        )
        assert response.status_code == 404
        assert (await outsider.client.get(f"/comment-threads/{thread_id}")).status_code == 404
        assert (await outsider.client.delete(f"/comments/{comment_id}")).status_code == 404
        assert await counts(outsider, chat["id"], target_type="memory_item") == {}

    # Purged with the item.
    await memory.purge_item(db, uuid.UUID(chat["id"]))
    await db.commit()
    assert await db.scalar(select(func.count()).select_from(CommentThread)) == 0


async def test_memory_items_hide_their_comments_in_the_trash(world: World) -> None:
    item = await note(world.editor, world.general, "Decision", level_rank=0)
    created = await open_thread(world.viewer, item["id"], target_type="memory_item")
    assert (await world.editor.client.delete(f"/memory/items/{item['id']}")).status_code == 204
    response = await world.viewer.client.get(f"/comment-threads/{created['thread']['id']}")
    assert response.status_code == 404
    assert (
        await world.editor.client.post(f"/memory/items/{item['id']}/restore")
    ).status_code == 200
    assert (
        await world.viewer.client.get(f"/comment-threads/{created['thread']['id']}")
    ).status_code == 200


async def test_the_mirror_of_a_page_is_commented_on_as_the_page(
    db: AsyncSession, world: World
) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    mirror = await db.scalar(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == target["id"]
        )
    )
    refused = await open_thread(world.owner, str(mirror), target_type="memory_item", expect=404)
    assert refused == NOT_FOUND_TARGET


# --- Mentions -----------------------------------------------------------------


async def test_mention_distinguishes_members_with_the_same_name(
    world: World, andreas: tuple[Actor, Actor], notified: list[events.Event]
) -> None:
    other, intended = andreas
    target = await page(world.owner, world.general, level_rank=0)
    created = await open_thread(world.owner, target["id"], [mention(intended)])

    assert created["references"]["users"] == [
        {"id": str(intended.id), "name": "Andrea Rossi", "invited": None}
    ]
    [event] = [event for event in notified if event.action == "comment.mention"]
    assert event.payload["recipient_ids"] == [str(intended.id)]
    assert await notification_kinds(intended) == ["comment_mention"]
    assert await notification_kinds(other) == []

    # Both ids survive reference resolution when both names appear in the same thread.
    await reply(world.owner, created["thread"]["id"], [mention(other)])
    read = await other.client.get(f"/comment-threads/{created['thread']['id']}")
    assert read.status_code == 200, read.text
    assert {(u["id"], u["name"]) for u in read.json()["references"]["users"]} == {
        (str(intended.id), "Andrea Rossi"),
        (str(other.id), "Andrea Rossi"),
    }


async def test_mentioning_someone_who_cannot_read_the_page_does_not_reach_them(
    world: World, notified: list
) -> None:
    target = await page(world.owner, world.general, level_rank=10)
    created = await open_thread(
        world.editor, target["id"], [*text("Ping "), mention(world.viewer), mention(world.admin)]
    )
    assert created["mentioned_without_access"] == [
        {"id": str(world.viewer.id), "name": "Viewer", "invited": None}
    ]
    by_action = {event.action: event for event in notified}
    assert by_action["comment.mention"].payload["recipient_ids"] == [str(world.admin.id)]
    # The page creator is told about the new thread; mentioned people only once.
    assert by_action["comment_thread.create"].payload["recipient_ids"] == [str(world.owner.id)]
    # The mention is stored and shown to readers of the page.
    body = created["thread"]["comments"][0]["body"]
    assert mention(world.viewer) in body
    assert {user["id"] for user in created["references"]["users"]} == {
        str(world.viewer.id),
        str(world.admin.id),
    }

    # Mentioned again in an edit: still not notified; a newly mentioned reader is.
    notified.clear()
    comment_id = created["thread"]["comments"][0]["id"]
    edited = await world.editor.client.patch(
        f"/comments/{comment_id}",
        json={
            "body": [
                *text("Ping "),
                mention(world.viewer),
                mention(world.admin),
                mention(world.owner),
            ]
        },
    )
    assert edited.json()["mentioned_without_access"] == [
        {"id": str(world.viewer.id), "name": "Viewer", "invited": None}
    ]
    assert [(e.action, e.payload["recipient_ids"]) for e in notified] == [
        ("comment.mention", [str(world.owner.id)])
    ]

    # People outside the workspace cannot be mentioned at all.
    refused = await reply(
        world.editor, created["thread"]["id"], [mention(world.outsider)], expect=422
    )
    assert refused["code"] == "comment.unknown_person"


async def test_replies_notify_the_participants_who_can_still_read(
    world: World, notified: list
) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    created = await open_thread(world.viewer, target["id"])
    thread_id = created["thread"]["id"]
    await reply(world.editor, thread_id, text("Answer"))
    raised = await world.owner.client.put(f"/pages/{target['id']}/level", json={"level_rank": 10})
    assert raised.status_code == 200
    notified.clear()

    await reply(world.admin, thread_id, text("Closing"))
    await world.admin.client.post(f"/comment-threads/{thread_id}/resolve")
    assert [(e.action, e.payload["recipient_ids"]) for e in notified] == [
        ("comment.reply", [str(world.editor.id)]),
        ("comment_thread.resolve", sorted([str(world.editor.id)])),
    ]
    payload = notified[0].payload
    assert set(payload) == {
        "thread_id",
        "comment_id",
        "target_type",
        "target_id",
        "project_id",
        "actor_id",
        "recipient_ids",
    }
    assert payload["target_id"] == target["id"]
    assert payload["actor_id"] == str(world.admin.id)
    assert notified[0].workspace_id == uuid.UUID(world.acme)


async def test_mentioned_pages_and_items_are_resolved_for_each_reader(world: World) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    hidden_page = await page(world.owner, world.general, "Salaries", level_rank=20)
    hidden_item = await note(world.owner, world.general, "Board minutes", level_rank=20)
    body = [
        *text("See "),
        {"type": "pageMention", "attrs": {"pageId": hidden_page["id"]}},
        {"type": "memoryCitation", "attrs": {"itemId": hidden_item["id"]}},
        {"type": "pageMention", "attrs": {"pageId": str(uuid.uuid4())}},
    ]
    created = await open_thread(world.owner, target["id"], body)
    thread_id = created["thread"]["id"]

    seen = (await world.admin.client.get(f"/comment-threads/{thread_id}")).json()["references"]
    # A page that does not exist looks like one the reader cannot open.
    assert [(p["state"], p["title"]) for p in seen["pages"]] == [
        ("available", "Salaries"),
    ]
    assert seen["items"][0]["item"]["title"] == "Board minutes"

    restricted = (await world.viewer.client.get(f"/comment-threads/{thread_id}")).json()[
        "references"
    ]
    assert restricted["pages"] == restricted["items"] == []


async def test_references_to_missing_or_unreachable_objects_look_the_same(
    world: World,
) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    above = await page(world.owner, world.general, "Salaries", level_rank=20)
    elsewhere = await page(world.outsider, world.other_general, "Other plans", level_rank=0)
    above_item = await note(world.owner, world.general, "Board minutes", level_rank=20)
    elsewhere_item = await note(world.outsider, world.other_general, "Other notes")
    pages = [above["id"], elsewhere["id"], str(uuid.uuid4())]
    items = [above_item["id"], elsewhere_item["id"], str(uuid.uuid4())]
    body = [
        *text("See "),
        *({"type": "pageMention", "attrs": {"pageId": page_id}} for page_id in pages),
        *({"type": "memoryCitation", "attrs": {"itemId": item_id}} for item_id in items),
    ]

    # The editor is also a member of Other (clearance 30) and can read both objects
    # there: a comment of Acme still treats them as if they did not exist.
    for reader in (world.viewer, world.editor):
        created = await open_thread(reader, target["id"], body)
        thread = await reader.client.get(f"/comment-threads/{created['thread']['id']}")
        references = thread.json()["references"]
        assert references["pages"] == references["items"] == []
        assert not any(identifier in thread.text for identifier in pages + items)

    # Mentioning a person of another workspace or nobody at all fails the same way.
    for user_id in (str(world.outsider.id), str(uuid.uuid4())):
        refused = await world.viewer.client.post(
            "/comment-threads",
            json={
                "target_type": "page",
                "target_id": target["id"],
                "body": [{"type": "userMention", "attrs": {"userId": user_id}}],
            },
        )
        assert (refused.status_code, refused.json()["code"]) == (422, "comment.unknown_person")
        assert refused.json()["params"] == {"user_ids": [user_id]}


async def test_my_open_threads_follow_access(world: World) -> None:
    target = await page(world.owner, world.general, level_rank=10)
    other = await page(world.owner, world.general, "Other", level_rank=0)
    mine = await open_thread(world.editor, target["id"])
    mentioned = await open_thread(world.owner, other["id"], [*text("cc "), mention(world.editor)])
    await open_thread(world.owner, other["id"])

    response = await world.editor.client.get("/comment-threads/mine")
    assert [(row["id"], row["mentioned"]) for row in response.json()["items"]] == [
        (mentioned["thread"]["id"], True),
        (mine["thread"]["id"], False),
    ]
    await world.owner.client.put(f"/pages/{target['id']}/level", json={"level_rank": 20})
    response = await world.editor.client.get(
        "/comment-threads/mine", params={"workspace_id": world.acme}
    )
    assert [row["id"] for row in response.json()["items"]] == [mentioned["thread"]["id"]]


# --- Anchors ------------------------------------------------------------------


async def test_an_anchor_that_disappears_leaves_a_detached_thread(world: World) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    await store(target["id"], ("The deadline is next Friday", None))
    thread_id = str(uuid.uuid4())
    created = await open_thread(
        world.editor, target["id"], id=thread_id, anchor={"quote": "next Friday"}
    )
    thread = created["thread"]
    assert (thread["id"], thread["anchored"], thread["quote"], thread["detached"]) == (
        thread_id,
        True,
        "next Friday",
        False,
    )
    # The editor writes the mark; until a version without it is stored the thread is attached.
    await store(target["id"], ("The deadline is ", None), ("next Friday", thread_id))
    assert (await threads(world.viewer, target["id"]))["items"][0]["detached"] is False

    await store(target["id"], ("The deadline moved", None))
    detached = (await threads(world.viewer, target["id"]))["items"][0]
    assert (detached["detached"], detached["quote"]) == (True, "next Friday")

    # Overlapping anchors are stored under a key of their own by the editor binding.
    await store(target["id"], ("next Friday", thread_id), mark=f"{document.COMMENT_ANCHOR}--x1")
    assert (await threads(world.viewer, target["id"]))["items"][0]["detached"] is False

    taken = await open_thread(world.editor, target["id"], id=thread_id, expect=409)
    assert taken["code"] == "comment_thread.id_taken"


async def test_anchors_stay_out_of_the_text_and_the_memory(db: AsyncSession, world: World) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    thread_id = str(uuid.uuid4())
    _, plain, snapshot = build(("Due ", None), ("Friday", thread_id))
    assert plain == "Due Friday"
    assert snapshot["content"][0]["content"][0]["content"][0]["content"][1]["marks"] == [
        {"type": "commentAnchor", "attrs": {"threadId": thread_id}}
    ]
    await store(target["id"], ("Due ", None), ("Friday", thread_id))
    await tasks.sync_memory.func(page_id=target["id"])
    body = await db.scalar(
        select(MemoryItem.body).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == target["id"]
        )
    )
    assert body == "Due Friday"


async def test_memory_item_anchors_are_detached_when_the_passage_changes(world: World) -> None:
    item = await note(world.editor, world.general, "Decision", level_rank=0)
    created = await open_thread(
        world.viewer, item["id"], target_type="memory_item", anchor={"quote": "Body of"}
    )
    assert created["thread"]["detached"] is False
    edited = await world.editor.client.patch(
        f"/memory/items/{item['id']}", json={"body": "Rewritten"}
    )
    assert edited.status_code == 200, edited.text
    listed = await threads(world.viewer, item["id"], target_type="memory_item")
    assert listed["items"][0]["detached"] is True


# --- Deletion -----------------------------------------------------------------


async def test_deletion_rules(db: AsyncSession, world: World, api) -> None:
    target = await page(world.owner, world.general, level_rank=0)
    created = await open_thread(world.editor, target["id"], text("Root"))
    thread_id = created["thread"]["id"]
    root_id = created["thread"]["comments"][0]["id"]
    first_reply = (await reply(world.viewer, thread_id, text("Reply")))["comment"]["id"]
    second_reply = (await reply(world.viewer, thread_id, text("Again")))["comment"]["id"]

    # Others cannot delete; only the author or an admin of the project.
    refused = await world.viewer.client.delete(f"/comments/{root_id}")
    assert refused.status_code == 403
    assert refused.json()["code"] == "comment.not_author"

    # A reply goes without a trace.
    assert (await world.viewer.client.delete(f"/comments/{first_reply}")).status_code == 204
    # The root with replies stays as a tombstone.
    assert (await world.editor.client.delete(f"/comments/{root_id}")).status_code == 204
    listed = (await threads(world.owner, target["id"]))["items"][0]
    assert [(c["id"], c["deleted"], c["body"]) for c in listed["comments"]] == [
        (root_id, True, None),
        (second_reply, False, text("Again")),
    ]
    assert listed["comment_count"] == 1
    assert (
        await world.editor.client.patch(f"/comments/{root_id}", json={"body": text("x")})
    ).status_code == 404
    assert (await world.editor.client.delete(f"/comments/{root_id}")).status_code == 404

    # An admin deletes anyone's comment; with nothing left, the thread goes.
    assert (await world.admin.client.delete(f"/comments/{second_reply}")).status_code == 204
    assert (await world.owner.client.get(f"/comment-threads/{thread_id}")).status_code == 404
    assert await db.scalar(select(func.count()).select_from(CommentThread)) == 0

    audit = await api.audit(world.owner, world.acme, action="comment.delete")
    assert [(event["metadata"]["own"], event["metadata"]["thread_deleted"]) for event in audit] == [
        (False, True),
        (True, False),
        (True, False),
    ]
    assert all("body" not in event["metadata"] for event in audit)


async def test_a_whiteboard_is_not_a_target_of_comments(world: World) -> None:
    board = await create_board(world.owner, world.general, "Sketch", level_rank=0)
    missing = await open_thread(world.owner, str(uuid.uuid4()), expect=404)
    refused = await open_thread(world.owner, board["id"], expect=404)
    assert refused == missing
    unknown = await world.owner.client.post(
        "/comment-threads",
        json={"target_type": "whiteboard", "target_id": board["id"], "body": text("Hello")},
    )
    assert unknown.status_code in (404, 422), unknown.text
    listed = await world.owner.client.get(
        "/comment-threads", params={"target_type": "page", "target_id": board["id"]}
    )
    assert listed.status_code == 404, listed.text
