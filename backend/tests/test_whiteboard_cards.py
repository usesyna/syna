"""Cards on whiteboards: a page, a database or a whiteboard shown on a board, resolved for
each reader, and kept out of everything derived from the board."""

import io
import json
import uuid
import zipfile
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import limits
from syna.config import get_settings
from syna.exports import tasks as export_tasks
from syna.memory.models import MemoryItem
from syna.whiteboards import document, tasks
from syna.whiteboards.models import WhiteboardReference

from .conftest import Actor, Api, World
from .test_whiteboards_embedding import embed, store

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture(autouse=True)
def storage_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "blobs"
    monkeypatch.setattr(get_settings(), "storage_dir", root)
    return root


async def page(actor: Actor, project_id: str, title: str, **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/pages", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def database(actor: Actor, project_id: str, title: str, **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/databases", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def board(actor: Actor, project_id: str, title: str, **fields) -> dict:
    response = await actor.client.post(
        f"/projects/{project_id}/whiteboards", json={"title": title, **fields}
    )
    assert response.status_code == 201, response.text
    return response.json()


def card(kind: str, target_id: str, element_id: str | None = None, **fields) -> dict:
    """The element the web app writes for a card: the kind, the id and the app's own path."""
    path = "/whiteboards/" if kind == "whiteboard" else "/pages/"
    return {
        "id": element_id or str(uuid.uuid4()),
        "type": "embeddable",
        "x": 0,
        "y": 0,
        "width": 320,
        "height": 160,
        "link": f"{path}{target_id}",
        "customData": {"syna": {"kind": kind, "id": target_id}},
        **fields,
    }


def text(value: str) -> dict:
    return {"id": str(uuid.uuid4()), "type": "text", "text": value, "x": 0, "y": 0}


async def draw(actor: Actor, target: dict, *elements: dict) -> None:
    current = (await actor.client.get(f"/whiteboards/{target['id']}/scene")).json()
    response = await actor.client.put(
        f"/whiteboards/{target['id']}/scene",
        json={"base_version": current["version"], "elements": list(elements), "files": {}},
    )
    assert response.status_code == 200, response.text


async def cards_of(client: AsyncClient, target: dict, expect: int = 200) -> dict:
    response = await client.get(f"/whiteboards/{target['id']}/cards")
    assert response.status_code == expect, response.text
    return response.json()


def restricted(kind: str, target_id: str) -> dict:
    return {
        "kind": kind,
        "id": target_id,
        "state": "restricted",
        "title": None,
        "icon": None,
        "level_rank": None,
        "project_id": None,
        "project_name": None,
        "breadcrumbs": [],
        "excerpt": None,
        "updated_at": None,
        "can_restore": False,
    }


# --- What a card is ---------------------------------------------------------


def test_a_card_is_an_embeddable_with_a_kind_an_id_and_the_apps_own_path() -> None:
    target = str(uuid.uuid4())
    other = str(uuid.uuid4())
    elements = [
        card("page", target),
        card("database", other),
        # The same target twice is one target, with the kind of its first card.
        card("database", target),
        card("whiteboard", str(uuid.uuid4()), isDeleted=True),
        # Not cards: an external address, a path that names another target or kind, no id.
        {**card("page", str(uuid.uuid4())), "link": "https://example.com/pages/x"},
        {**card("page", str(uuid.uuid4())), "link": f"/pages/{other}"},
        {**card("whiteboard", str(uuid.uuid4())), "link": f"/pages/{target}"},
        {**card("page", "not-an-id"), "link": "/pages/not-an-id"},
        {**card("page", target), "type": "rectangle"},
        {"id": "e", "type": "embeddable", "link": "https://www.youtube.com/watch?v=x"},
        {**card("note", target), "link": f"/pages/{target}"},
    ]
    assert document.cards(elements) == [
        document.Card("page", uuid.UUID(target)),
        document.Card("database", uuid.UUID(other)),
    ]
    # A card adds nothing to the text of the board, hence to its memory mirror.
    assert document.text_of([card("page", target), text("Plan")]) == "Plan"


def malformed_cards(target: str) -> list[dict]:
    """Elements that look like cards but whose metadata a client wrote wrong."""
    return [
        {**card("page", target), "customData": {"syna": {"kind": [], "id": target}}},
        {**card("page", target), "customData": {"syna": {"kind": {"a": 1}, "id": target}}},
        {**card("page", target), "customData": {"syna": {"kind": 5, "id": target}}},
        {**card("page", target), "customData": {"syna": {"kind": "note", "id": target}}},
        {**card("page", target), "customData": {"syna": {"kind": "page", "id": [target]}}},
        {**card("page", target), "customData": {"syna": {"kind": "page", "id": "not-an-id"}}},
        {**card("page", target), "customData": {"syna": {"kind": "page"}}},
        {**card("page", target), "customData": {"syna": [target]}},
    ]


def test_card_metadata_of_any_shape_is_read_without_failing() -> None:
    # What a realtime client wrote is stored as it is: reading it never fails.
    target = str(uuid.uuid4())
    garbage = [{**element, "type": [], "isDeleted": {}} for element in malformed_cards(target)]
    assert document.cards([*malformed_cards(target), *garbage, card("page", target)]) == [
        document.Card("page", uuid.UUID(target))
    ]


async def test_a_scene_with_malformed_card_metadata_is_refused(world: World) -> None:
    roadmap = await page(world.editor, world.general, "Roadmap")
    target = await board(world.editor, world.general, "Plan")
    url = f"/whiteboards/{target['id']}/scene"
    for element in malformed_cards(roadmap["id"]):
        response = await world.editor.client.put(
            url, json={"base_version": 0, "elements": [element], "files": {}}
        )
        assert response.status_code == 422, element
        assert (response.json()["code"], response.json()["params"]) == (
            "whiteboard.invalid_element",
            {"index": 0, "field": "customData"},
        )
    # The board still saves.
    await draw(world.editor, target, card("page", roadmap["id"]))
    assert [c["title"] for c in (await cards_of(world.editor.client, target))["cards"]] == [
        "Roadmap"
    ]


# --- Resolution -------------------------------------------------------------


async def test_cards_resolve_for_each_reader_and_restricted_answers_like_missing(
    world: World,
) -> None:
    owner = world.owner
    host = await board(owner, world.general, "Planning", level_rank=0)
    parent = await page(owner, world.general, "Handbook", level_rank=0, icon="📘")
    spec = await page(owner, world.general, "Spec", level_rank=0, parent_id=parent["id"])
    await store(spec["id"], embed(str(uuid.uuid4())))
    deals = await database(owner, world.general, "Deals", level_rank=0)
    sketch = await board(owner, world.general, "Sketch", level_rank=0, parent_page_id=parent["id"])
    hidden = await page(owner, world.general, "Layoffs", level_rank=20)
    secret = await page(owner, world.secret, "Acquisition", level_rank=0)
    foreign = await page(world.outsider, world.other_general, "Foreign", level_rank=0)
    missing = str(uuid.uuid4())
    await draw(
        owner,
        host,
        card("page", spec["id"]),
        card("database", deals["id"]),
        card("whiteboard", sketch["id"]),
        card("page", hidden["id"]),
        card("page", secret["id"]),
        card("page", foreign["id"]),
        card("page", missing),
        card("whiteboard", host["id"]),
    )

    seen = await cards_of(world.viewer.client, host)
    assert seen["truncated"] is False
    first = seen["cards"][0]
    assert {key: first[key] for key in ("kind", "id", "state", "title", "level_rank")} == {
        "kind": "page",
        "id": spec["id"],
        "state": "available",
        "title": "Spec",
        "level_rank": 0,
    }
    assert first["project_id"] == world.general
    assert first["project_name"] == "General"
    assert first["breadcrumbs"] == [{"id": parent["id"], "title": "Handbook", "icon": "📘"}]
    assert first["updated_at"] is not None
    assert first["can_restore"] is False
    assert seen["cards"][1]["kind"] == "database"
    assert seen["cards"][1]["title"] == "Deals"
    assert seen["cards"][1]["excerpt"] is None
    assert seen["cards"][2]["title"] == "Sketch"
    assert seen["cards"][2]["breadcrumbs"] == [
        {"id": parent["id"], "title": "Handbook", "icon": "📘"}
    ]
    # Above the clearance, in a private project, in another workspace, nonexistent: one answer.
    assert seen["cards"][3:7] == [
        restricted("page", target)
        for target in (hidden["id"], secret["id"], foreign["id"], missing)
    ]
    # A card for the board itself is the board.
    assert seen["cards"][7]["title"] == "Planning"
    body = json.dumps(seen)
    for title in ("Layoffs", "Acquisition", "Foreign", "Secret"):
        assert title not in body

    # The owner reads all of this workspace, never the foreign page.
    states = [entry["state"] for entry in (await cards_of(owner.client, host))["cards"]]
    assert states == ["available"] * 5 + ["restricted", "restricted", "available"]


async def test_revocation_shows_at_once(world: World, db: AsyncSession) -> None:
    owner, editor = world.owner, world.editor
    members = f"/projects/{world.secret}/members"
    added = await owner.client.post(members, json={"user_id": str(editor.id)})
    assert added.status_code == 201, added.text
    host = await board(owner, world.general, "Planning", level_rank=0)
    spec = await page(owner, world.general, "Spec", level_rank=0)
    plan = await page(owner, world.secret, "Plan", level_rank=0)
    await draw(owner, host, card("page", spec["id"]), card("page", plan["id"]))

    states = [entry["state"] for entry in (await cards_of(editor.client, host))["cards"]]
    assert states == ["available", "available"]

    # The level raised above the reader's clearance.
    raised = await owner.client.put(f"/pages/{spec['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    assert (await cards_of(editor.client, host))["cards"][0] == restricted("page", spec["id"])
    # The project membership removed.
    removed = await owner.client.delete(f"{members}/{editor.id}")
    assert removed.status_code == 204, removed.text
    assert (await cards_of(editor.client, host))["cards"][1] == restricted("page", plan["id"])


async def test_a_trashed_target_reads_as_removed_and_purged_as_restricted(world: World) -> None:
    owner = world.owner
    host = await board(owner, world.general, "Planning", level_rank=0)
    spec = await page(owner, world.general, "Spec", level_rank=0)
    sketch = await board(owner, world.general, "Sketch", level_rank=0)
    await draw(owner, host, card("page", spec["id"]), card("whiteboard", sketch["id"]))
    await owner.client.delete(f"/pages/{spec['id']}")
    await owner.client.delete(f"/whiteboards/{sketch['id']}")

    for actor, can_restore in ((world.editor, True), (world.viewer, False)):
        seen = (await cards_of(actor.client, host))["cards"]
        assert [(entry["state"], entry["title"]) for entry in seen] == [
            ("removed", "Spec"),
            ("removed", "Sketch"),
        ]
        assert [entry["can_restore"] for entry in seen] == [can_restore, can_restore]
    # Restored, it is back.
    restored = await world.editor.client.post(f"/pages/{spec['id']}/restore")
    assert restored.status_code == 200, restored.text
    assert (await cards_of(world.viewer.client, host))["cards"][0]["state"] == "available"
    # Purged, it is like any target that does not exist.
    await owner.client.post(f"/whiteboards/{sketch['id']}/purge")
    assert (await cards_of(world.viewer.client, host))["cards"][1] == restricted(
        "whiteboard", sketch["id"]
    )


async def test_many_cards_are_resolved_up_to_a_limit(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limits, "WHITEBOARD_CARDS_RESOLVED", 5)
    owner = world.owner
    host = await board(owner, world.general, "Wall", level_rank=0)
    spec = await page(owner, world.general, "Spec", level_rank=0)
    targets = [spec["id"]] + [str(uuid.uuid4()) for _ in range(7)]
    # Two hundred cards for eight targets: each target once, the first five resolved.
    await draw(owner, host, *(card("page", targets[n % 8]) for n in range(200)))

    seen = await cards_of(world.viewer.client, host)
    assert seen["truncated"] is True
    assert [entry["id"] for entry in seen["cards"]] == targets[:5]
    assert seen["cards"][0]["title"] == "Spec"


async def test_who_reads_the_board_reads_its_cards_and_tokens_follow_their_limits(
    world: World, api: Api
) -> None:
    owner = world.owner
    host = await board(owner, world.general, "Planning", level_rank=10)
    spec = await page(owner, world.general, "Spec", level_rank=10)
    await draw(owner, host, card("page", spec["id"]))

    # Who cannot open the board learns nothing, not even that it has cards.
    await cards_of(world.viewer.client, host, expect=404)
    await cards_of(world.outsider.client, host, expect=404)
    client, _ = await api.token(world.editor)
    assert (await cards_of(client, host))["cards"][0]["title"] == "Spec"
    capped, _ = await api.token(world.editor, max_level_rank=0)
    await cards_of(capped, host, expect=404)
    ops = await api.create_project(owner, world.acme, "Ops")
    elsewhere, _ = await api.token(world.editor, project_ids=[ops["id"]])
    await cards_of(elsewhere, host, expect=404)
    # A token that reads the board but not the target sees what any such reader sees.
    lobby = await board(owner, world.general, "Lobby", level_rank=0)
    await draw(owner, lobby, card("page", spec["id"]))
    assert (await cards_of(capped, lobby))["cards"] == [restricted("page", spec["id"])]


# --- References and backlinks -----------------------------------------------


async def test_a_page_lists_the_boards_that_show_it_to_who_can_open_them(
    world: World, db: AsyncSession
) -> None:
    owner = world.owner
    spec = await page(owner, world.general, "Spec", level_rank=0)
    host = await page(owner, world.general, "Host", level_rank=0)
    await store(host["id"], embed(str(uuid.uuid4())))
    open_board = await board(owner, world.general, "Open board", level_rank=0)
    internal = await board(owner, world.general, "Internal board", level_rank=10)
    await draw(owner, open_board, card("page", spec["id"]))
    await draw(owner, internal, card("page", spec["id"]), card("whiteboard", open_board["id"]))
    url = f"/pages/{spec['id']}/backlinks"

    linked = (await world.editor.client.get(url)).json()
    assert [(entry["kind"], entry["title"]) for entry in linked] == [
        ("whiteboard", "Internal board"),
        ("whiteboard", "Open board"),
    ]
    assert linked[0]["icon"] is None
    # The viewer (clearance 0) does not learn that a level 10 board shows it.
    assert [entry["title"] for entry in (await world.viewer.client.get(url)).json()] == [
        "Open board"
    ]
    # A board shown on a board lists it too.
    board_links = (
        await world.editor.client.get(f"/whiteboards/{open_board['id']}/backlinks")
    ).json()
    assert [entry["title"] for entry in board_links] == ["Internal board"]
    # Removing the card removes the backlink, and the stored reference.
    await draw(owner, open_board, text("No card"))
    assert (await world.viewer.client.get(url)).json() == []
    rows = await db.scalars(
        select(WhiteboardReference.target_id).where(
            WhiteboardReference.whiteboard_id == uuid.UUID(open_board["id"])
        )
    )
    assert list(rows) == []
    # A trashed board shows nothing.
    await owner.client.delete(f"/whiteboards/{internal['id']}")
    assert (await world.editor.client.get(url)).json() == []


async def test_a_card_for_the_board_itself_is_no_reference(world: World, db: AsyncSession) -> None:
    host = await board(world.owner, world.general, "Loop", level_rank=0)
    await draw(world.owner, host, card("whiteboard", host["id"]))

    rows = await db.scalars(
        select(WhiteboardReference.id).where(
            WhiteboardReference.whiteboard_id == uuid.UUID(host["id"])
        )
    )
    assert list(rows) == []
    assert (await world.owner.client.get(f"/whiteboards/{host['id']}/backlinks")).json() == []
    assert (await cards_of(world.viewer.client, host))["cards"][0]["state"] == "available"


# --- Nothing of the target in what is derived from the board ----------------


async def test_a_reader_without_access_learns_nothing_of_the_target_anywhere(
    world: World, api: Api, db: AsyncSession, anonymous: AsyncClient
) -> None:
    from .mcp_support import connect, ok

    owner = world.owner
    host = await board(owner, world.general, "Planning", level_rank=0)
    shown = await page(owner, world.general, "Roadmap", level_rank=0)
    hidden = await page(owner, world.general, "Layoffs plan", level_rank=30)
    await store(hidden["id"])
    await draw(
        owner, host, text("Flow"), card("page", shown["id"]), card("page", hidden["id"], "hid")
    )
    await owner.client.put(
        f"/whiteboards/{host['id']}/preview", content=PNG, headers={"content-type": "image/png"}
    )
    await tasks.mirror.func(whiteboard_id=host["id"])

    # The memory mirror: the board's own text only.
    mirror = (
        await world.viewer.client.get(
            "/memory/items", params={"workspace_id": world.acme, "q": "Planning"}
        )
    ).json()
    assert "Layoffs" not in json.dumps(mirror)
    # The scene itself holds the id and the path, never the title.
    scene = (await world.viewer.client.get(f"/whiteboards/{host['id']}/scene")).json()
    assert "Layoffs" not in json.dumps(scene)

    # The knowledge graph: an edge to what the reader can open, nothing towards the rest.
    graph = (
        await world.viewer.client.get(
            f"/workspaces/{world.acme}/graph/nodes/whiteboard:{host['id']}"
        )
    ).json()
    edges = {(edge["source"], edge["target"], edge["type"]) for edge in graph["edges"]}
    assert (f"whiteboard:{host['id']}", f"page:{shown['id']}", "links") in edges
    assert "Layoffs" not in json.dumps(graph)
    assert hidden["id"] not in json.dumps(graph)
    owner_graph = (
        await owner.client.get(f"/workspaces/{world.acme}/graph/nodes/page:{hidden['id']}")
    ).json()
    assert f"whiteboard:{host['id']}" in {node["id"] for node in owner_graph["nodes"]}
    overview = (
        await world.viewer.client.get(f"/workspaces/{world.acme}/graph", params={"limit": 200})
    ).json()
    assert (f"whiteboard:{host['id']}", f"page:{shown['id']}", "links") in {
        (edge["source"], edge["target"], edge["type"]) for edge in overview["edges"]
    }
    assert hidden["id"] not in json.dumps(overview)

    # The agent server: the board's cards as references resolved for the token.
    mirror_id = await db.scalar(select(MemoryItem.id).where(MemoryItem.external_id == host["id"]))
    _, created = await api.token(world.viewer)
    async with connect(created["token"]) as client:
        read = await ok(client, "get_memory_item", id=str(mirror_id))
        assert read.data["cards"][0]["title"] == "Roadmap"
        assert read.data["cards"][1] == {
            "kind": "page",
            "id": hidden["id"],
            "uri": f"syna://page/{hidden['id']}",
            "state": "restricted",
        }
        assert "Layoffs" not in read.dump()

    # The export (by an admin, clearance 20): a link with the title only for what it holds.
    request = await world.admin.client.post(f"/workspaces/{world.acme}/exports", json={})
    assert request.status_code == 201, request.text
    await export_tasks.build_export.func(export_id=request.json()["id"])
    download = await world.admin.client.get(f"/exports/{request.json()['id']}/download")
    archive = zipfile.ZipFile(io.BytesIO(download.content))
    everything = " ".join(archive.read(name).decode(errors="ignore") for name in archive.namelist())
    assert "Layoffs" not in everything
    [name] = [name for name in archive.namelist() if name.endswith("Planning.json")]
    record = json.loads(archive.read(name))
    assert record["cards"][0]["title"] == "Roadmap"
    assert record["cards"][0]["path"].endswith("Roadmap.md")
    assert record["cards"][1] == {
        "element_id": "hid",
        "kind": "page",
        "id": hidden["id"],
        "title": None,
        "path": None,
    }

    # Public links: a board is never public, with or without cards.
    allowed = await owner.client.patch(
        f"/workspaces/{world.acme}/settings", json={"public_links": "editors"}
    )
    assert allowed.status_code == 200, allowed.text
    root = await page(owner, world.general, "Handbook", level_rank=0)
    await store(root["id"], embed(host["id"]))
    preview = (await owner.client.post(f"/pages/{root['id']}/public-link/preview", json={})).json()
    scope = {
        name: preview[name] for name in ("page_ids", "attachment_ids", "level_rank", "project_id")
    }
    created_link = await owner.client.post(
        f"/pages/{root['id']}/public-link", json={"confirm": True, **scope}
    )
    assert created_link.status_code == 201, created_link.text
    token = created_link.json()["link"]["token"]
    served = await anonymous.get(f"/public/shares/{token}")
    for hidden_text in ("Roadmap", "Layoffs", shown["id"], hidden["id"], host["id"]):
        assert hidden_text not in json.dumps(served.json())
    for path in (f"/whiteboards/{host['id']}/cards", f"/whiteboards/{host['id']}/scene"):
        assert (await anonymous.get(f"/public/shares/{token}{path}")).status_code == 404
