"""The favourites of each person in each workspace: shortcuts resolved for the reader.

The list is ordered and personal. On every read it holds only what the person can
open right now; what they lost access to is left out without a trace and comes back
with the access. Adding what the person cannot open answers like adding nothing.
"""

import asyncio
import contextlib
import dataclasses
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.errors import ApiError
from syna.favourites import router
from syna.favourites.models import Favourite
from syna.limits import FAVOURITES_MAX

from .bot_support import bot_token, install_bot
from .conftest import Actor, Api, World, wait_until_blocked
from .messaging import add_member, create_channel, open_direct
from .test_guests import invite_guest


def url(workspace_id: str) -> str:
    return f"/workspaces/{workspace_id}/favourites"


async def favourites(actor: Actor, workspace_id: str) -> list[tuple[str, str]]:
    response = await actor.client.get(url(workspace_id))
    assert response.status_code == 200, response.text
    return [(item["kind"], item["title"]) for item in response.json()["items"]]


async def add(actor: Actor, workspace_id: str, kind: str, target_id: str, expected: int = 201):
    response = await actor.client.post(
        url(workspace_id), json={"kind": kind, "target_id": target_id}
    )
    assert response.status_code == expected, response.text
    return response.json()


async def remove(actor: Actor, workspace_id: str, kind: str, target_id: str) -> None:
    response = await actor.client.delete(f"{url(workspace_id)}/{kind}/{target_id}")
    assert response.status_code == 204, response.text


async def reorder(actor: Actor, workspace_id: str, items: list[tuple[str, str]]) -> list:
    response = await actor.client.put(
        f"{url(workspace_id)}/order",
        json={"items": [{"kind": kind, "target_id": target} for kind, target in items]},
    )
    assert response.status_code == 200, response.text
    return [(item["kind"], item["title"]) for item in response.json()["items"]]


async def page(actor: Actor, project_id: str, title: str, **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/pages", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def board(actor: Actor, project_id: str, title: str, **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/whiteboards", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_a_person_starts_without_favourites(world: World) -> None:
    assert await favourites(world.editor, world.acme) == []


async def test_favourites_keep_the_order_they_were_added_in(world: World) -> None:
    roadmap = await page(world.editor, world.general, "Roadmap")
    launch = await create_channel(world.editor, world.general, "launch")
    added = await add(world.editor, world.acme, "page", roadmap["id"])
    favourite_id = str(uuid.UUID(added["favourite_id"]))
    assert added == {
        "favourite_id": favourite_id,
        "kind": "page",
        "target_id": roadmap["id"],
        "title": "Roadmap",
        "icon": None,
        "page_kind": "doc",
        "conversation_kind": None,
        "is_private": False,
        "project": {"id": world.general, "name": "General", "slug": "general"},
        "path": [],
        "workspace_id": None,
    }
    channel = await add(world.editor, world.acme, "conversation", launch["id"])
    assert (channel["conversation_kind"], channel["is_private"]) == ("channel", False)
    project = await add(world.editor, world.acme, "project", world.general)
    assert project["project"]["slug"] == "general"
    assert project["icon"] is None
    await world.owner.client.patch(f"/projects/{world.general}", json={"icon": "📚"})
    items = (await world.editor.client.get(url(world.acme))).json()["items"]
    assert [item["icon"] for item in items if item["kind"] == "project"] == ["📚"]
    assert await favourites(world.editor, world.acme) == [
        ("page", "Roadmap"),
        ("conversation", "launch"),
        ("project", "General"),
    ]


async def test_pages_databases_whiteboards_and_direct_conversations_say_where_they_live(
    world: World,
) -> None:
    team = await page(world.editor, world.general, "Team")
    notes = await page(world.editor, world.general, "Notes", parent_id=team["id"], icon="📒")
    table = await page(world.editor, world.general, "Hiring", kind="database")
    sketch = await board(
        world.editor, world.general, "Sketch", parent_page_id=notes["id"], icon="🎨"
    )
    direct = await open_direct(world.editor, world.acme, world.viewer)
    for kind, target in [
        ("page", notes["id"]),
        ("page", table["id"]),
        ("whiteboard", sketch["id"]),
        ("conversation", direct["id"]),
    ]:
        await add(world.editor, world.acme, kind, target)
    from sqlalchemy import event

    from syna.db import engine

    walks = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if "WITH RECURSIVE" in statement and "ancestors" in statement:
            walks.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        items = (await world.editor.client.get(url(world.acme))).json()["items"]
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert len(walks) == 1
    assert [(item["title"], item["path"], item["icon"], item["page_kind"]) for item in items] == [
        ("Notes", ["Team"], "📒", "doc"),
        ("Hiring", [], None, "database"),
        ("Sketch", ["Team", "Notes"], "🎨", None),
        ("", [], None, None),
    ]
    assert (items[3]["conversation_kind"], items[3]["project"]) == ("direct", None)


async def test_adding_twice_changes_nothing(world: World) -> None:
    await add(world.editor, world.acme, "project", world.general)
    again = await add(world.editor, world.acme, "project", world.general, expected=200)
    assert again["title"] == "General"
    assert await favourites(world.editor, world.acme) == [("project", "General")]


async def test_removing_takes_it_out_and_removing_again_is_fine(world: World) -> None:
    roadmap = await page(world.editor, world.general, "Roadmap")
    await add(world.editor, world.acme, "page", roadmap["id"])
    await add(world.editor, world.acme, "project", world.general)
    await remove(world.editor, world.acme, "page", roadmap["id"])
    assert await favourites(world.editor, world.acme) == [("project", "General")]
    await remove(world.editor, world.acme, "page", roadmap["id"])
    await remove(world.editor, world.acme, "conversation", str(uuid.uuid4()))
    # Re-added, it goes to the end.
    await add(world.editor, world.acme, "page", roadmap["id"])
    assert await favourites(world.editor, world.acme) == [
        ("project", "General"),
        ("page", "Roadmap"),
    ]


async def test_the_order_is_changed_and_what_is_left_out_follows(world: World) -> None:
    pages = [await page(world.editor, world.general, title) for title in ("A", "B", "C", "D")]
    for item in pages:
        await add(world.editor, world.acme, "page", item["id"])
    a, b, c, d = (("page", item["id"]) for item in pages)
    assert await reorder(world.editor, world.acme, [c, a, b, d]) == [
        ("page", "C"),
        ("page", "A"),
        ("page", "B"),
        ("page", "D"),
    ]
    # Another tab added D meanwhile and does not know it: D keeps its place after the others;
    # names that are not favourites are ignored.
    stranger = ("page", str(uuid.uuid4()))
    assert [title for _, title in await reorder(world.editor, world.acme, [b, stranger, c])] == [
        "B",
        "C",
        "A",
        "D",
    ]
    assert [title for _, title in await favourites(world.editor, world.acme)] == [
        "B",
        "C",
        "A",
        "D",
    ]


async def test_the_list_is_capped(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("syna.favourites.router.FAVOURITES_MAX", 2)
    first, second, third = [await page(world.editor, world.general, t) for t in "XYZ"]
    await add(world.editor, world.acme, "page", first["id"])
    await add(world.editor, world.acme, "page", second["id"])
    response = await world.editor.client.post(
        url(world.acme), json={"kind": "page", "target_id": third["id"]}
    )
    assert response.status_code == 409
    assert (response.json()["code"], response.json()["params"]) == (
        "favourite.limit_reached",
        {"max": 2},
    )
    # What is already a favourite is still answered as one.
    await add(world.editor, world.acme, "page", first["id"], expected=200)
    too_long = await world.editor.client.put(
        f"{url(world.acme)}/order",
        json={"items": [{"kind": "page", "target_id": str(uuid.uuid4())}] * 101},
    )
    assert too_long.status_code == 422


async def test_a_workspace_scoped_caller_at_the_limit_never_lets_go_of_pins(
    db: AsyncSession, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("syna.favourites.router.FAVOURITES_MAX", 2)
    hidden, kept, added = [await page(world.owner, world.general, t) for t in ("H", "K", "A")]
    await add(world.editor, world.acme, "page", hidden["id"])
    await add(world.editor, world.acme, "page", kept["id"])
    await world.owner.client.put(f"/pages/{hidden['id']}/level", json={"level_rank": 20})
    scoped = dataclasses.replace(world.editor.principal, workspace_id=uuid.UUID(world.acme))
    access = await permissions.get_workspace_access(db, scoped, uuid.UUID(world.acme))
    assert access is not None
    with pytest.raises(ApiError) as refused:
        await router.add_pin(
            db, scoped, access, router.FavouriteTarget(kind="page", target_id=added["id"])
        )
    assert refused.value.code == "favourite.limit_reached"
    await db.rollback()
    # The pin the person cannot open now is still theirs: the scoped call did not delete it.
    mine = select(func.count()).select_from(Favourite).where(Favourite.user_id == world.editor.id)
    assert await db.scalar(mine) == 2


async def test_at_the_limit_what_the_person_can_no_longer_open_makes_room(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("syna.favourites.router.FAVOURITES_MAX", 2)
    hidden, kept, added = [await page(world.owner, world.general, t) for t in ("H", "K", "A")]
    await add(world.editor, world.acme, "page", hidden["id"])
    await add(world.editor, world.acme, "page", kept["id"])
    raised = await world.owner.client.put(f"/pages/{hidden['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    # The hidden favourite does not count against what the person can see.
    await add(world.editor, world.acme, "page", added["id"])
    assert await favourites(world.editor, world.acme) == [("page", "K"), ("page", "A")]
    # It was let go for good: opening the page again does not bring it back.
    lowered = await world.owner.client.put(
        f"/pages/{hidden['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    assert await favourites(world.editor, world.acme) == [("page", "K"), ("page", "A")]
    # With nothing to let go, the limit holds.
    await add(world.editor, world.acme, "page", hidden["id"], expected=409)


async def test_what_the_person_cannot_open_cannot_be_added_and_says_nothing(
    world: World,
) -> None:
    restricted = await page(world.owner, world.general, "Layoffs", level_rank=20)
    secret_page = await page(world.owner, world.secret, "Plans")
    private = await create_channel(world.owner, world.general, "board", is_private=True)
    elsewhere = await page(world.outsider, world.other_general, "Elsewhere")
    missing = await world.editor.client.post(
        url(world.acme), json={"kind": "page", "target_id": str(uuid.uuid4())}
    )
    assert (missing.status_code, missing.json()["code"]) == (404, "favourite.not_found")
    for kind, target in [
        ("page", restricted["id"]),
        ("page", secret_page["id"]),
        ("project", world.secret),
        ("conversation", private["id"]),
        # Readable by the editor in Other, but not a thing of Acme.
        ("project", world.other_general),
        ("page", elsewhere["id"]),
        # The right id with the wrong kind.
        ("whiteboard", restricted["id"]),
    ]:
        response = await world.editor.client.post(
            url(world.acme), json={"kind": kind, "target_id": target}
        )
        assert response.status_code == 404, (kind, target)
        assert response.json() == missing.json()
    assert await favourites(world.editor, world.acme) == []


async def test_a_favourite_follows_the_access_of_the_reader_both_ways(world: World) -> None:
    roadmap = await page(world.owner, world.general, "Roadmap")
    private = await create_channel(world.owner, world.general, "board", is_private=True)
    assert (await add_member(world.owner, private, world.editor)).status_code == 200
    await add(world.editor, world.acme, "page", roadmap["id"])
    await add(world.editor, world.acme, "conversation", private["id"])
    await add(world.editor, world.acme, "project", world.general)
    everything = [("page", "Roadmap"), ("conversation", "board"), ("project", "General")]
    assert await favourites(world.editor, world.acme) == everything

    # The level is raised above the editor's clearance; they leave the private channel.
    raised = await world.owner.client.put(f"/pages/{roadmap['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    left = await world.owner.client.delete(
        f"/conversations/{private['id']}/members/{world.editor.id}"
    )
    assert left.status_code == 204, left.text
    assert await favourites(world.editor, world.acme) == [("project", "General")]

    # Both come back, at their place.
    lowered = await world.owner.client.put(
        f"/pages/{roadmap['id']}/level", json={"level_rank": 0, "confirm_lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    assert (await add_member(world.owner, private, world.editor)).status_code == 200
    assert await favourites(world.editor, world.acme) == everything


async def test_trashed_and_archived_things_leave_and_come_back(world: World) -> None:
    roadmap = await page(world.editor, world.general, "Roadmap")
    sketch = await board(world.editor, world.general, "Sketch")
    launch = await create_channel(world.editor, world.general, "launch")
    for kind, target in [
        ("page", roadmap["id"]),
        ("whiteboard", sketch["id"]),
        ("conversation", launch["id"]),
    ]:
        await add(world.editor, world.acme, kind, target)
    assert (await world.editor.client.delete(f"/pages/{roadmap['id']}")).status_code == 204
    assert (await world.editor.client.delete(f"/whiteboards/{sketch['id']}")).status_code == 204
    archived = await world.editor.client.post(f"/conversations/{launch['id']}/archive")
    assert archived.status_code == 200, archived.text
    assert await favourites(world.editor, world.acme) == []
    # A trashed page cannot be added either.
    await add(world.editor, world.acme, "page", roadmap["id"], expected=404)

    assert (await world.editor.client.post(f"/pages/{roadmap['id']}/restore")).status_code == 200
    assert (
        await world.editor.client.post(f"/conversations/{launch['id']}/unarchive")
    ).status_code == 200
    assert await favourites(world.editor, world.acme) == [
        ("page", "Roadmap"),
        ("conversation", "launch"),
    ]


async def test_things_deleted_for_good_take_their_favourites_with_them(
    world: World, db: AsyncSession
) -> None:
    roadmap = await page(world.editor, world.general, "Roadmap")
    await add(world.editor, world.acme, "page", roadmap["id"])
    await add(world.owner, world.acme, "page", roadmap["id"])
    assert (await world.editor.client.delete(f"/pages/{roadmap['id']}")).status_code == 204
    assert (await world.owner.client.post(f"/pages/{roadmap['id']}/purge")).status_code == 204
    count = await db.scalar(select(func.count()).select_from(Favourite))
    assert count == 0


async def test_each_person_and_workspace_has_their_own(world: World) -> None:
    roadmap = await page(world.editor, world.general, "Roadmap")
    await add(world.editor, world.acme, "page", roadmap["id"])
    await add(world.viewer, world.acme, "project", world.general)
    assert await favourites(world.viewer, world.acme) == [("project", "General")]
    assert await favourites(world.owner, world.acme) == []
    # The editor is also a member of Other: a separate list there.
    assert await favourites(world.editor, world.other) == []
    await add(world.editor, world.other, "project", world.other_general)
    assert await favourites(world.editor, world.acme) == [("page", "Roadmap")]
    # Removing one's own leaves the others' untouched.
    await remove(world.viewer, world.acme, "project", world.general)
    assert await favourites(world.editor, world.acme) == [("page", "Roadmap")]


async def test_another_workspace_is_neither_readable_nor_writable(world: World) -> None:
    for method, path, body in [
        ("GET", "", None),
        ("POST", "", {"kind": "project", "target_id": world.general}),
        ("PUT", "/order", {"items": []}),
        ("DELETE", f"/project/{world.general}", None),
    ]:
        kwargs = {"json": body} if body is not None else {}
        response = await world.outsider.client.request(method, url(world.acme) + path, **kwargs)
        assert (response.status_code, response.json()["code"]) == (404, "workspace.not_found")


async def test_malformed_requests_are_refused(world: World) -> None:
    for body in [
        {"kind": "channel", "target_id": world.general},
        {"kind": "database", "target_id": world.general},
        {"kind": "project", "target_id": "general"},
        {"kind": "project"},
        {"kind": "project", "target_id": world.general, "note": "x"},
    ]:
        response = await world.editor.client.post(url(world.acme), json=body)
        assert (response.status_code, response.json()["code"]) == (422, "request.invalid"), body
    wrong_kind = await world.editor.client.delete(f"{url(world.acme)}/folder/{world.general}")
    assert wrong_kind.status_code == 422
    assert await favourites(world.editor, world.acme) == []


async def test_favourites_go_with_the_membership(api: Api, db: AsyncSession, world: World) -> None:
    await add(world.editor, world.acme, "project", world.general)
    await add(world.editor, world.other, "project", world.other_general)
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert removed.status_code == 204, removed.text
    rows = await db.scalars(
        select(Favourite.workspace_id).where(Favourite.user_id == world.editor.id)
    )
    assert [str(row) for row in rows] == [world.other]
    await api.add(world.owner, world.acme, world.editor)
    assert await favourites(world.editor, world.acme) == []


async def test_tokens_read_but_only_a_browser_session_arranges_them(api: Api, world: World) -> None:
    writer, _ = await api.token(world.editor, include_conversations=True)
    await add(world.editor, world.acme, "project", world.general)
    roadmap = await page(world.editor, world.general, "Roadmap")
    for method, path, body in [
        ("POST", "", {"kind": "page", "target_id": roadmap["id"]}),
        ("POST", "", {"kind": "project", "target_id": world.general}),
        ("POST", "", {"kind": "page", "target_id": str(uuid.uuid4())}),
        ("DELETE", f"/project/{world.general}", None),
        ("PUT", "/order", {"items": []}),
    ]:
        kwargs = {"json": body} if body is not None else {}
        refused = await writer.request(method, url(world.acme) + path, **kwargs)
        assert (refused.status_code, refused.json()["code"]) == (403, "auth.session_required")
    assert await favourites(world.editor, world.acme) == [("project", "General")]
    reader, _ = await api.token(world.editor, read_only=True)
    read = await reader.get(url(world.acme))
    assert [item["title"] for item in read.json()["items"]] == ["General"]
    refused = await reader.post(
        url(world.acme), json={"kind": "project", "target_id": world.general}
    )
    assert (refused.status_code, refused.json()["code"]) == (403, "auth.token_read_only")
    # A token without conversations does not see a favourite conversation.
    launch = await create_channel(world.editor, world.general, "launch")
    await add(world.editor, world.acme, "conversation", launch["id"])
    assert [item["kind"] for item in (await reader.get(url(world.acme))).json()["items"]] == [
        "project"
    ]


async def test_bots_have_no_favourites(api: Api, world: World) -> None:
    bot = await install_bot(world.admin, world.acme)
    as_bot, _ = await bot_token(api, world.admin, bot)
    response = await as_bot.get(url(world.acme))
    assert (response.status_code, response.json()["code"]) == (401, "bot.not_allowed")


async def test_a_guest_keeps_only_their_conversations(api: Api, world: World) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    await add(guest, world.acme, "conversation", channel["id"])
    await add(guest, world.acme, "project", world.general, expected=404)
    sketch = await board(world.owner, world.general, "Sketch", level_rank=0, icon="🎨")
    await add(guest, world.acme, "whiteboard", sketch["id"], expected=404)
    assert await favourites(guest, world.acme) == [("conversation", "project-x")]


async def test_a_channel_says_its_project_only_to_who_can_open_the_project(
    api: Api, world: World
) -> None:
    hidden = await world.owner.client.post(
        f"/workspaces/{world.acme}/projects",
        json={"name": "Skunkworks", "visibility": "private", "default_level_rank": 0},
    )
    assert hidden.status_code == 201, hidden.text
    channel = await create_channel(world.owner, hidden.json()["id"], "skunk")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    added = await add(guest, world.acme, "conversation", channel["id"])
    listed = (await guest.client.get(url(world.acme))).json()["items"]
    for item in (added, *listed):
        assert (item["title"], item["project"]) == ("skunk", None)
    assert "Skunkworks" not in str(listed)
    assert hidden.json()["id"] not in str(listed)
    # The owner, who opens the project, still sees where the channel lives.
    owned = await add(world.owner, world.acme, "conversation", channel["id"])
    assert owned["project"]["name"] == "Skunkworks"


async def test_two_additions_at_once_never_pass_the_limit(
    world: World, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    pages = [await page(world.editor, world.general, f"P{n}") for n in range(FAVOURITES_MAX + 1)]
    for item in pages[: FAVOURITES_MAX - 1]:
        await add(world.editor, world.acme, "page", item["id"])
    # Each addition waits after counting until the other has counted too, or a moment
    # has passed: without a lock both count 99.
    counted = 0
    both = asyncio.Event()
    count = router._count_and_last

    async def counting(*args):
        nonlocal counted
        found = await count(*args)
        counted += 1
        if counted >= 2:
            both.set()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(both.wait(), 1.0)
        return found

    monkeypatch.setattr(router, "_count_and_last", counting)
    answers = await asyncio.gather(
        *(
            world.editor.client.post(
                url(world.acme), json={"kind": "page", "target_id": item["id"]}
            )
            for item in pages[-2:]
        )
    )
    assert sorted(answer.status_code for answer in answers) == [201, 409]
    mine = select(func.count()).where(Favourite.user_id == world.editor.id)
    assert await db.scalar(mine) == FAVOURITES_MAX


async def test_a_guest_removed_while_restoring_a_favourite_never_gets_it_back_unseen(
    api: Api, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The manager removes the guest after the restore resolved the channel, before it
    inserts the favourite: the removal waits for the restore, which answers with what it
    restored."""
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    await add(guest, world.acme, "conversation", channel["id"])
    base = url(world.acme)
    removed = await guest.client.delete(
        f"{base}/conversation/{channel['id']}", params={"remember": True}
    )
    assert removed.status_code == 204, removed.text
    removal: asyncio.Task | None = None
    count = router._count_and_last

    async def removing_meanwhile(*args):
        nonlocal removal
        removal = asyncio.create_task(
            world.editor.client.delete(f"/conversations/{channel['id']}/members/{guest.id}")
        )
        await wait_until_blocked(removal)
        return await count(*args)

    monkeypatch.setattr(router, "_count_and_last", removing_meanwhile)
    restored = await guest.client.post(
        f"{base}/restore", json={"undo_token": removed.headers["X-Undo-Token"]}
    )
    assert removal is not None
    assert (await removal).status_code == 204
    assert restored.status_code == 200, restored.text
    assert [item["title"] for item in restored.json()["items"]] == ["project-x"]


async def test_favourites_take_the_conversations_listed_in_the_workspace(world: World) -> None:
    direct = await open_direct(world.editor, world.acme, world.owner)
    hidden = await create_channel(world.editor, world.general, "launch")
    shown = await create_channel(
        world.editor, world.general, "partners", show_in_all_workspaces=True
    )
    url = f"/workspaces/{world.other}/favourites"

    for conversation in (direct, shown):
        response = await world.editor.client.post(
            url, json={"kind": "conversation", "target_id": conversation["id"]}
        )
        assert response.status_code == 201, response.text
        assert response.json()["workspace_id"] == world.acme
        # A channel of another workspace never names its project there.
        assert response.json()["project"] is None
    response = await world.editor.client.post(
        url, json={"kind": "conversation", "target_id": hidden["id"]}
    )
    assert response.status_code == 404

    # Turned off, the channel leaves the favourites of Other until it is shown again.
    await world.editor.client.patch(
        f"/conversations/{shown['id']}", json={"show_in_all_workspaces": False}
    )
    items = (await world.editor.client.get(url)).json()["items"]
    assert [item["target_id"] for item in items] == [direct["id"]]


async def test_favourite_order_undo_checks_the_visible_order_and_current_access(
    world: World,
) -> None:
    actor = world.editor
    first, second = [await page(actor, world.general, name) for name in ["First", "Second"]]
    before = [{"kind": "page", "target_id": item["id"]} for item in [first, second]]
    expected_by_id = {}
    for item in before:
        saved = await add(actor, world.acme, item["kind"], item["target_id"])
        expected_by_id[item["target_id"]] = saved["favourite_id"]
    after = before[::-1]
    order_url = f"{url(world.acme)}/order"

    async def change(items, expected):
        return await actor.client.put(
            order_url,
            json={
                "items": items,
                "expected_items": [
                    {**item, "favourite_id": expected_by_id[item["target_id"]]} for item in expected
                ],
            },
        )

    assert (await change(after, before)).status_code == 200
    assert (await change(before, after)).status_code == 200
    assert (await change(before, after)).status_code == 409
    assert (await change(after, before)).status_code == 200

    response = await world.owner.client.put(f"/pages/{second['id']}/level", json={"level_rank": 30})
    assert response.status_code == 200, response.text
    conflict = await change(before, after)
    assert conflict.status_code == 409
    assert "Second" not in conflict.text
    assert await favourites(actor, world.acme) == [("page", "First")]


async def test_favourite_reorder_undo_rejects_a_recreated_favourite(world: World) -> None:
    actor = world.editor
    base = url(world.acme)
    a, b = [await page(actor, world.general, name) for name in ("A", "B")]
    b_saved = await add(actor, world.acme, "page", b["id"])
    a_saved = await add(actor, world.acme, "page", a["id"])

    def ref(item: dict) -> dict:
        return {"kind": item["kind"], "target_id": item["target_id"]}

    def expected(item: dict) -> dict:
        return {**ref(item), "favourite_id": item["favourite_id"]}

    moved = await actor.client.put(
        f"{base}/order",
        json={
            "items": [ref(a_saved), ref(b_saved)],
            "expected_items": [expected(b_saved), expected(a_saved)],
        },
    )
    assert moved.status_code == 200, moved.text
    await remove(actor, world.acme, "page", b["id"])
    replacement = await add(actor, world.acme, "page", b["id"])
    assert replacement["favourite_id"] != b_saved["favourite_id"]
    refused = await actor.client.put(
        f"{base}/order",
        json={
            "items": [ref(b_saved), ref(a_saved)],
            "expected_items": [expected(a_saved), expected(b_saved)],
        },
    )
    assert refused.status_code == 409, refused.text
    assert await favourites(actor, world.acme) == [("page", "A"), ("page", "B")]


async def test_removal_undo_restores_the_original_favourite_and_slot(world: World) -> None:
    actor = world.editor
    base = url(world.acme)
    pages = [await page(actor, world.general, title) for title in ("A", "B", "C")]
    original = [await add(actor, world.acme, "page", item["id"]) for item in pages]
    removed = await actor.client.delete(f"{base}/page/{pages[1]['id']}", params={"remember": True})
    assert removed.status_code == 204, removed.text
    restored = await actor.client.post(
        f"{base}/restore", json={"undo_token": removed.headers["X-Undo-Token"]}
    )
    assert restored.status_code == 200, restored.text
    assert [item["favourite_id"] for item in restored.json()["items"]] == [
        item["favourite_id"] for item in original
    ]
