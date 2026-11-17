"""The memory list: text search and level filters, and what the caller may do with an item."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.memory.models import MemoryItem, MemoryKind
from syna.messaging import tasks as messaging_tasks

from .conftest import Actor, Api, World
from .messaging import create_channel, post
from .search_support import imported, search
from .test_memory_api import fact, note


async def listed(actor: Actor | AsyncClient, **params: object) -> dict:
    client = actor.client if isinstance(actor, Actor) else actor
    response = await client.get("/memory/items", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def names(page: dict) -> list[str]:
    return [item["title"] for item in page["items"]]


@pytest.fixture
async def library(world: World, db: AsyncSession) -> dict:
    """Items about parsley at several levels, in two projects, of several kinds."""
    general, secret = world.general, world.secret
    items = {
        "plain": await note(world.editor, general, "Parsley supplier", level_rank=10),
        "public": await note(world.editor, general, "Parsley for everyone", level_rank=0),
        "board": await note(world.admin, general, "Parsley price board", level_rank=20),
        "vault": await note(world.owner, secret, "Parsley in the vault", level_rank=0),
        "other": await note(world.editor, general, "Basil supplier", level_rank=10),
    }
    items["fact"] = await fact(
        world.editor, "Parsley comes from Acme Farms", project_id=general, title="Parsley fact"
    )
    items["issue"] = await imported(
        db, general, "Parsley blight", "Parsley blight in the north field", level_rank=10
    )
    return items


async def test_text_search_inside_the_list_follows_the_access_rules_of_search(
    world: World, library: dict
) -> None:
    for actor in (world.owner, world.admin, world.editor, world.viewer, world.outsider):
        found = await listed(actor, q="parsley")
        hits = await search(actor.client, "parsley")
        # Exactly what the search finds, in the same order, whoever asks.
        assert [item["id"] for item in found["items"]] == [hit["item_id"] for hit in hits["hits"]]
        assert found["next_cursor"] is None

    assert set(names(await listed(world.viewer, q="parsley"))) == {"Parsley for everyone"}
    assert set(names(await listed(world.editor, q="parsley"))) == {
        "Parsley supplier",
        "Parsley for everyone",
        "Parsley blight",
        "Parsley fact",
    }
    assert "Parsley price board" in names(await listed(world.admin, q="parsley"))
    assert "Parsley in the vault" in names(await listed(world.owner, q="parsley"))
    assert (await listed(world.outsider, q="parsley"))["items"] == []
    # No match, blank words and words of other items.
    assert (await listed(world.owner, q="turnip"))["items"] == []
    assert set(names(await listed(world.editor, q="supplier"))) == {
        "Parsley supplier",
        "Basil supplier",
    }
    assert len((await listed(world.editor, q="   "))["items"]) == 5
    # Every word must match.
    assert names(await listed(world.editor, q="basil supplier")) == ["Basil supplier"]
    assert (await listed(world.editor, q="basil parsley"))["items"] == []


async def test_text_search_follows_the_conversations_option_of_a_token(
    world: World, api: Api, library: dict
) -> None:
    """The search of the list is the search: a token without the conversations option gets
    nothing a conversation contributed, and a fact resting only on one neither."""
    channel = await create_channel(world.editor, world.general, "kitchen")
    await post(world.editor, channel, "Parsley is out of stock until Friday")
    await messaging_tasks.sync_memory.func(conversation_id=channel["id"])
    session = await listed(world.editor, q="parsley")
    [mirrored] = [item for item in session["items"] if item["source_type"] == "messaging"]
    said = await fact(
        world.editor, "Parsley is short this week", evidence_ids=[mirrored["id"]], title="Said"
    )
    from_conversations = {mirrored["id"], said["id"]}
    session = await listed(world.editor, q="parsley")
    assert from_conversations <= {item["id"] for item in session["items"]}

    without, _ = await api.token(world.editor)
    opted, _ = await api.token(world.editor, include_conversations=True)
    plain = await without.get("/memory/items", params={"q": "parsley"})
    assert plain.status_code == 200, plain.text
    assert {item["id"] for item in plain.json()["items"]} == {
        item["id"] for item in session["items"]
    } - from_conversations
    assert "out of stock" not in plain.text
    assert "short this week" not in plain.text
    everything = await listed(opted, q="parsley")
    assert from_conversations <= {item["id"] for item in everything["items"]}


async def test_text_search_combines_with_the_filters_of_the_list(
    world: World, library: dict
) -> None:
    editor = world.editor

    assert names(await listed(editor, q="parsley", kind="fact")) == ["Parsley fact"]
    assert names(await listed(editor, q="parsley", source_type="github")) == ["Parsley blight"]
    assert names(await listed(editor, q="parsley", level_rank=0)) == ["Parsley for everyone"]
    assert set(names(await listed(editor, q="parsley", level_rank=10))) == {
        "Parsley supplier",
        "Parsley blight",
        "Parsley fact",
    }
    assert names(await listed(world.owner, q="parsley", project_id=world.secret)) == [
        "Parsley in the vault"
    ]
    assert "Parsley in the vault" not in names(
        await listed(world.owner, q="parsley", project_id=world.general)
    )
    written = await listed(editor, q="parsley", author_user_id=str(world.editor.id), kind="source")
    assert set(names(written)) == {"Parsley supplier", "Parsley for everyone"}
    assert (await listed(editor, q="parsley", author_user_id=str(world.admin.id)))["items"] == []
    issue_type = library["issue"].item_type
    assert "Parsley blight" in names(await listed(editor, q="parsley", item_type=issue_type))
    assert (await listed(editor, q="parsley", item_type="no-such-type"))["items"] == []
    assert (await listed(editor, q="parsley", since="2999-01-01T00:00:00Z"))["items"] == []
    assert (await listed(editor, q="parsley", until="2000-01-01T00:00:00Z"))["items"] == []
    assert names(await listed(editor, q="parsley", verified="true")) == []
    assert names(await listed(editor, q="parsley", verified="false")) == ["Parsley fact"]
    assert (await listed(editor, q="parsley", workspace_id=world.other))["items"] == []
    # Only the readable items are ever found, whatever the filter asks for.
    assert (await listed(world.viewer, q="parsley", level_rank=20))["items"] == []
    assert (await listed(world.viewer, q="parsley", project_id=world.secret))["items"] == []


async def test_text_search_combines_with_the_label_filter(world: World, library: dict) -> None:
    await note(world.editor, world.general, "Parsley order", labels=["urgent"])
    assert names(await listed(world.editor, q="parsley", label="urgent")) == ["Parsley order"]
    assert names(await listed(world.editor, q="parsley", label="nothing")) == []
    assert "Parsley order" in names(await listed(world.editor, q="parsley"))


async def test_text_search_has_pages_and_leaves_the_trash_out(world: World, library: dict) -> None:
    editor = world.editor
    everything = [item["id"] for item in (await listed(editor, q="parsley"))["items"]]
    assert len(everything) == 4

    seen: list[str] = []
    cursor = None
    while True:
        page = await listed(editor, q="parsley", limit=1, **({"cursor": cursor} if cursor else {}))
        seen += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == everything
    # A cursor belongs to the search that issued it.
    first = await listed(editor, q="parsley", limit=1)
    wrong = await editor.client.get(
        "/memory/items", params={"q": "basil", "limit": 1, "cursor": first["next_cursor"]}
    )
    assert wrong.status_code == 422

    trashed = await editor.client.delete(f"/memory/items/{library['plain']['id']}")
    assert trashed.status_code == 204
    assert library["plain"]["id"] not in [
        item["id"] for item in (await listed(editor, q="parsley"))["items"]
    ]


async def test_search_only_finds_approved_facts(world: World, library: dict) -> None:
    pending = await world.editor.client.get(
        "/memory/items", params={"q": "parsley", "review_status": "pending"}
    )
    assert pending.status_code == 422
    assert pending.json()["code"] == "memory.search_needs_approved"
    approved = await listed(world.editor, q="parsley", review_status="approved")
    assert "Parsley fact" in names(approved)


async def test_the_list_filters_by_level(world: World, library: dict) -> None:
    editor = world.editor

    assert names(await listed(editor, level_rank=0)) == ["Parsley for everyone"]
    assert set(names(await listed(editor, level_rank=10))) == {
        "Parsley supplier",
        "Basil supplier",
        "Parsley fact",
        "Parsley blight",
    }
    # Above the clearance of the caller there is nothing to list.
    assert (await listed(editor, level_rank=20))["items"] == []
    assert names(await listed(world.admin, level_rank=20)) == ["Parsley price board"]
    refused = await editor.client.get("/memory/items", params={"level_rank": -1})
    assert refused.status_code == 422


# --- What the caller may do with an item ------------------------------------

NOTHING = {
    "edit": False,
    "change_level": False,
    "trash": False,
    "restore": False,
    "purge": False,
    "verify": False,
}


async def can(actor: Actor | AsyncClient, item: dict) -> dict:
    client = actor.client if isinstance(actor, Actor) else actor
    response = await client.get(f"/memory/items/{item['id']}")
    assert response.status_code == 200, response.text
    return response.json()["can"]


async def test_an_item_says_what_the_caller_may_do_with_it(world: World, library: dict) -> None:
    editor_can = {**NOTHING, "edit": True, "change_level": True, "trash": True}

    assert await can(world.editor, library["plain"]) == editor_can
    assert await can(world.owner, library["plain"]) == editor_can
    assert await can(world.admin, library["plain"]) == editor_can
    # Viewers read and do nothing else.
    assert await can(world.viewer, library["public"]) == NOTHING
    # A fact an editor approved can be verified, a note cannot.
    assert await can(world.editor, library["fact"]) == {**editor_can, "verify": True}


async def test_a_flag_is_true_exactly_when_the_action_is_allowed(
    world: World, library: dict
) -> None:
    editor, viewer = world.editor.client, world.viewer.client
    note_id, fact_id = library["plain"]["id"], library["fact"]["id"]

    assert (await can(world.editor, library["plain"]))["edit"] is True
    assert (
        await editor.patch(f"/memory/items/{note_id}", json={"title": "New"})
    ).status_code == 200
    assert (await viewer.patch(f"/memory/items/{note_id}", json={"title": "x"})).status_code in (
        403,
        404,
    )
    verified = await editor.put(f"/memory/items/{fact_id}/verified", json={"verified": True})
    assert verified.status_code == 200
    assert (await can(world.editor, library["plain"]))["change_level"] is True
    lowered = await editor.put(
        f"/memory/items/{note_id}/level", json={"level_rank": 0, "lowering": True}
    )
    assert lowered.status_code == 200, lowered.text
    assert (
        await viewer.put(f"/memory/items/{fact_id}/level", json={"level_rank": 20})
    ).status_code in (
        403,
        404,
    )
    # An imported item is changed in its source; it can still be trashed and raised.
    imported_id = library["issue"].id
    flags = await can(world.editor, {"id": str(imported_id)})
    assert flags == {**NOTHING, "change_level": True, "trash": True}
    refused = await editor.patch(f"/memory/items/{imported_id}", json={"title": "x"})
    assert refused.status_code == 422
    # A note is not a fact: it cannot be verified.
    assert (
        await editor.put(f"/memory/items/{note_id}/verified", json={"verified": True})
    ).status_code == 422


async def test_a_rejected_or_pending_fact_cannot_be_verified(world: World, library: dict) -> None:
    fact_id = library["fact"]["id"]
    rejected = await world.editor.client.post(
        f"/memory/items/{fact_id}/review", json={"decision": "reject"}
    )
    assert rejected.status_code == 200, rejected.text

    flags = await can(world.editor, library["fact"])

    assert flags["verify"] is False
    assert flags["edit"] is True
    refused = await world.editor.client.put(
        f"/memory/items/{fact_id}/verified", json={"verified": True}
    )
    assert refused.status_code == 422


async def test_the_mirror_of_a_page_is_changed_through_its_page(
    world: World, db: AsyncSession
) -> None:
    page = await world.editor.client.post(
        f"/projects/{world.general}/pages", json={"title": "Handbook"}
    )
    assert page.status_code == 201
    mirror = await db.scalar(
        select(MemoryItem).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == page.json()["id"]
        )
    )
    assert mirror is not None

    assert await can(world.editor, {"id": str(mirror.id)}) == NOTHING
    assert (await world.editor.client.delete(f"/memory/items/{mirror.id}")).status_code == 422


async def test_a_read_only_token_may_do_nothing(world: World, api: Api, library: dict) -> None:
    client, _ = await api.token(world.editor, read_only=True)

    assert await can(client, library["plain"]) == NOTHING
    assert await can(client, library["fact"]) == NOTHING
