"""The sidebar layout of each person in each workspace: their own order and hidden entries.

The server stores what the person sent and gives it back to them only; it never
interprets the ids it holds.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.limits import SIDEBAR_LIST_MAX
from syna.sidebar.models import SidebarLayout

from .bot_support import bot_token, install_bot
from .conftest import Actor, Api, World
from .messaging import create_channel
from .test_guests import invite_guest

EMPTY = {
    "sections": [],
    "tools": [],
    "hidden_tools": [],
    "hidden_sections": [],
    "projects": [],
    "project_moves": [],
    "project_sort": None,
    "hidden_projects": [],
    "conversations": [],
    "hidden_conversations": [],
    "conversation_groups": [],
    "conversation_sections": [],
    "conversation_views": [],
    "hidden_conversation_views": [],
}


def url(workspace_id: str) -> str:
    return f"/workspaces/{workspace_id}/sidebar"


async def put(actor: Actor, workspace_id: str, layout: dict, expected: int = 200) -> dict:
    response = await actor.client.put(url(workspace_id), json={"layout": layout})
    assert response.status_code == expected, response.text
    return response.json()


async def get(actor: Actor, workspace_id: str) -> dict:
    response = await actor.client.get(url(workspace_id))
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_person_who_never_changed_anything_gets_an_empty_layout(world: World) -> None:
    assert await get(world.editor, world.acme) == {"layout": EMPTY, "updated_at": None}


async def test_a_layout_is_replaced_and_read_back(world: World) -> None:
    hidden = str(uuid.uuid4())
    saved = await put(
        world.editor,
        world.acme,
        {
            "sections": ["projects", "tools", "conversations"],
            "tools": ["search", "home", "ask"],
            "hidden_tools": ["automations"],
            "projects": [world.general, world.secret],
            "hidden_conversations": [hidden],
        },
    )
    assert saved["updated_at"] is not None
    assert saved["layout"] == {
        **EMPTY,
        "sections": ["projects", "tools", "conversations"],
        "tools": ["search", "home", "ask"],
        "hidden_tools": ["automations"],
        "projects": [world.general, world.secret],
        "hidden_conversations": [hidden],
    }
    assert await get(world.editor, world.acme) == saved

    # A replacement, not a merge: what is left out is gone.
    replaced = await put(world.editor, world.acme, {"tools": ["home"]})
    assert replaced["layout"] == {**EMPTY, "tools": ["home"]}


async def test_a_person_keeps_sections_of_their_own(world: World) -> None:
    section = {"id": "section.a1", "name": " Clients ", "ids": [str(uuid.uuid4())]}
    saved = await put(world.editor, world.acme, {"conversation_sections": [section]})
    assert saved["layout"]["conversation_sections"] == [{**section, "name": "Clients"}]
    assert (await get(world.owner, world.acme))["layout"] == EMPTY
    for wrong in ({**section, "name": "  "}, {**section, "id": "No spaces"}, {"id": "a"}):
        await put(world.editor, world.acme, {"conversation_sections": [wrong]}, expected=422)
    await put(world.editor, world.acme, {"conversation_sections": [section] * 51}, expected=422)


async def test_the_favourites_section_takes_part_like_the_others(world: World) -> None:
    saved = await put(
        world.editor,
        world.acme,
        {"sections": ["favourites", "tools", "projects"], "hidden_sections": ["favourites"]},
    )
    assert saved["layout"]["sections"] == ["favourites", "tools", "projects"]
    assert saved["layout"]["hidden_sections"] == ["favourites"]


async def test_each_person_and_workspace_has_their_own(world: World) -> None:
    await put(world.editor, world.acme, {"tools": ["search"]})
    assert (await get(world.viewer, world.acme))["layout"] == EMPTY
    assert (await get(world.owner, world.acme))["layout"] == EMPTY
    # The editor is also a viewer of Other: a separate layout there.
    assert (await get(world.editor, world.other))["layout"] == EMPTY
    await put(world.editor, world.other, {"tools": ["home"]})
    assert (await get(world.editor, world.acme))["layout"]["tools"] == ["search"]


async def test_another_workspace_is_neither_readable_nor_writable(world: World) -> None:
    await put(world.outsider, world.other, {"tools": ["home"]})
    for method in ("GET", "PUT", "DELETE"):
        body = {"json": {"layout": {}}} if method == "PUT" else {}
        response = await world.outsider.client.request(method, url(world.acme), **body)
        assert (response.status_code, response.json()["code"]) == (404, "workspace.not_found")
        missing = await world.outsider.client.request(method, url(str(uuid.uuid4())), **body)
        assert missing.status_code == 404
        assert missing.json() == response.json()


async def test_the_reset_returns_to_the_default(world: World) -> None:
    await put(world.editor, world.acme, {"tools": ["search"], "hidden_sections": ["sources"]})
    await put(world.viewer, world.acme, {"tools": ["home"]})
    response = await world.editor.client.delete(url(world.acme))
    assert response.status_code == 204, response.text
    assert await get(world.editor, world.acme) == {"layout": EMPTY, "updated_at": None}
    assert (await get(world.viewer, world.acme))["layout"]["tools"] == ["home"]
    # Resetting what was never changed is fine.
    again = await world.editor.client.delete(url(world.acme))
    assert again.status_code == 204


async def test_unknown_fields_and_malformed_values_are_refused(world: World) -> None:
    refused = [
        {"colour": "red"},
        {"sections": ["tools", "admin"]},
        {"hidden_sections": ["everything"]},
        {"tools": ["Home"]},
        {"tools": ["x" * 61]},
        {"tools": [""]},
        {"tools": ["<script>"]},
        {"tools": [1]},
        {"projects": ["not-an-id"]},
        {"conversations": [{"id": str(uuid.uuid4())}]},
        {"conversation_groups": ["Starred channels"]},
        {"tools": "home"},
    ]
    for layout in refused:
        response = await world.editor.client.put(url(world.acme), json={"layout": layout})
        assert response.status_code == 422, layout
        assert response.json()["code"] == "request.invalid", layout
    extra = await world.editor.client.put(url(world.acme), json={"layout": {}, "more": True})
    assert extra.status_code == 422
    assert (await get(world.editor, world.acme))["updated_at"] is None


async def test_every_list_is_capped(world: World) -> None:
    ids = [str(uuid.uuid4()) for _ in range(SIDEBAR_LIST_MAX + 1)]
    keys = [f"entry{n}" for n in range(SIDEBAR_LIST_MAX + 1)]
    for field, values in [
        ("projects", ids),
        ("hidden_projects", ids),
        ("conversations", ids),
        ("hidden_conversations", ids),
        ("tools", keys),
        ("hidden_tools", keys),
        ("conversation_groups", keys),
        ("sections", ["tools"] * (SIDEBAR_LIST_MAX + 1)),
    ]:
        response = await world.editor.client.put(url(world.acme), json={"layout": {field: values}})
        assert response.status_code == 422, field
    at_the_cap = await put(world.editor, world.acme, {"projects": ids[:SIDEBAR_LIST_MAX]})
    assert len(at_the_cap["layout"]["projects"]) == SIDEBAR_LIST_MAX


async def test_the_whole_layout_is_capped(world: World) -> None:
    ids = [str(uuid.uuid4()) for _ in range(SIDEBAR_LIST_MAX)]
    keys = [f"{n:03d}" + "k" * 56 for n in range(SIDEBAR_LIST_MAX)]
    layout = {
        "projects": ids,
        "hidden_projects": ids,
        "conversations": ids,
        "hidden_conversations": ids,
        "tools": keys,
        "hidden_tools": keys,
        "conversation_groups": keys,
    }
    response = await world.editor.client.put(url(world.acme), json={"layout": layout})
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "sidebar.layout_too_large"


async def test_the_layout_goes_with_the_membership(
    api: Api, db: AsyncSession, world: World
) -> None:
    await put(world.editor, world.acme, {"tools": ["search"]})
    await put(world.editor, world.other, {"tools": ["home"]})
    removed = await world.owner.client.delete(f"/workspaces/{world.acme}/members/{world.editor.id}")
    assert removed.status_code == 204, removed.text
    gone = await world.editor.client.get(url(world.acme))
    assert gone.status_code == 404
    rows = await db.scalars(
        select(SidebarLayout.workspace_id).where(SidebarLayout.user_id == world.editor.id)
    )
    assert [str(row) for row in rows] == [world.other]
    # Back in the workspace: the default again.
    await api.add(world.owner, world.acme, world.editor)
    assert await get(world.editor, world.acme) == {"layout": EMPTY, "updated_at": None}


async def test_tokens_read_and_write_within_their_mode(api: Api, world: World) -> None:
    writer, _ = await api.token(world.editor)
    response = await writer.put(url(world.acme), json={"layout": {"tools": ["ask"]}})
    assert response.status_code == 200, response.text
    reader, _ = await api.token(world.editor, read_only=True)
    read = await reader.get(url(world.acme))
    assert read.status_code == 200
    assert read.json()["layout"]["tools"] == ["ask"]
    for method in ("PUT", "DELETE"):
        body = {"json": {"layout": {}}} if method == "PUT" else {}
        refused = await reader.request(method, url(world.acme), **body)
        assert (refused.status_code, refused.json()["code"]) == (403, "auth.token_read_only")
    limited, _ = await api.token(world.editor, workspace_id=world.other)
    elsewhere = await limited.get(url(world.acme))
    assert elsewhere.status_code == 404


async def test_bots_have_no_sidebar(api: Api, db: AsyncSession, world: World) -> None:
    bot = await install_bot(world.admin, world.acme)
    as_bot, _ = await bot_token(api, world.admin, bot)
    for method in ("GET", "PUT", "DELETE"):
        body = {"json": {"layout": {}}} if method == "PUT" else {}
        response = await as_bot.request(method, url(world.acme), **body)
        assert (response.status_code, response.json()["code"]) == (401, "bot.not_allowed")
    assert await db.scalar(select(func.count()).select_from(SidebarLayout)) == 0


async def test_a_guest_arranges_their_own_conversations(api: Api, world: World) -> None:
    channel = await create_channel(world.editor, world.general, "project-x")
    guest = await invite_guest(api, world.owner, world.acme, "gina@partner.example.com", channel)
    saved = await put(guest, world.acme, {"hidden_conversations": [channel["id"]]})
    assert saved["layout"]["hidden_conversations"] == [channel["id"]]
    assert (await get(guest, world.acme))["layout"] == saved["layout"]
    other = await guest.client.get(url(world.other))
    assert other.status_code == 404


async def test_unified_order_is_personal_and_separate_from_every_workspace(world: World) -> None:
    mixed = {"projects": [world.secret, world.general]}
    single = {"projects": [world.general, world.secret]}
    await put(world.editor, world.acme, single)
    result = await world.editor.client.put("/me/sidebar", json={"layout": mixed})
    assert result.status_code == 200
    assert (await world.editor.client.get("/me/sidebar")).json()["layout"] == {**EMPTY, **mixed}
    assert (await world.viewer.client.get("/me/sidebar")).json()["layout"] == EMPTY
    assert (await world.editor.client.delete("/me/sidebar")).status_code == 204
    assert (await world.editor.client.get("/me/sidebar")).json()["updated_at"] is None
    assert (await get(world.editor, world.acme))["layout"] == {**EMPTY, **single}


async def test_sidebar_batch_returns_each_thread_once_and_only_its_peers(world, monkeypatch):
    from .messaging import open_direct, post

    direct = await open_direct(world.editor, world.acme, world.owner)
    await post(world.owner, direct, "Unread")
    await open_direct(world.editor, world.acme, world.admin)
    await open_direct(world.admin, world.acme, world.owner)
    response = await world.editor.client.get("/me/sidebar/contents")
    assert response.status_code == 200
    data = response.json()
    assert [c["id"] for c in data["conversations"]] == [direct["id"]]
    assert {(p["user_id"], p["workspace_id"]) for p in data["participants"]} == {
        (str(world.owner.id), world.acme),
        (str(world.owner.id), world.other),
    }
    assert world.secret not in {p["id"] for p in data["projects"]}
    solo = await world.editor.client.get(
        "/me/sidebar/contents", params={"workspace_id": world.other}
    )
    assert [p["id"] for p in solo.json()["projects"]] == [world.other_general]

    from syna.sidebar import router

    async def unexpected(*args):
        raise AssertionError("A conversation refresh loaded navigation")

    monkeypatch.setattr(router, "sidebar_favourites", unexpected)
    monkeypatch.setattr(router, "list_projects", unexpected)
    refreshed = await world.editor.client.get(
        "/me/sidebar/contents", params={"section": "conversations"}
    )
    assert refreshed.status_code == 200
    assert refreshed.json() == {**data, "favourites": [], "projects": []}


async def test_sidebar_undo_requires_the_revision_returned_to_the_tab(world: World) -> None:
    actor = world.owner
    url = f"/workspaces/{world.acme}/sidebar"
    hidden = {"layout": {"hidden_tools": ["inbox"]}, "expected_updated_at": None}
    first = await actor.client.put(url, json=hidden)
    assert first.status_code == 200, first.text
    first_at = first.json()["updated_at"]
    assert (await actor.client.put(url, json=hidden)).status_code == 409

    other_tab = await actor.client.put(url, json={"layout": {"hidden_tools": ["tasks"]}})
    assert other_tab.status_code == 200, other_tab.text
    assert (
        await actor.client.delete(url, params={"expected_updated_at": first_at})
    ).status_code == 409
    assert (
        await actor.client.put(url, json={"layout": {}, "expected_updated_at": first_at})
    ).status_code == 409
    assert (await actor.client.get(url)).json()["layout"]["hidden_tools"] == ["tasks"]

    second_at = other_tab.json()["updated_at"]
    assert (
        await actor.client.delete(url, params={"expected_updated_at": second_at})
    ).status_code == 204
    assert (await actor.client.get(url)).json()["updated_at"] is None
