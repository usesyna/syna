"""Whiteboards through the MCP server: finding, reading, organising and drawing on boards,
exactly as far as the whiteboard API lets the same token go, without ever breaking a scene."""

import math
import uuid
from typing import Any

import pytest
from pycrdt import Doc, Map
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.mcp.drawing import FILLS, STROKES
from syna.mcp.server import rate_limit
from syna.whiteboards import document
from syna.whiteboards.models import Whiteboard
from syna.whiteboards.realtime import rooms

from .conftest import Actor, Api, World
from .mcp_support import call, connect, ok
from .test_whiteboards import create, put_scene
from .test_whiteboards_nesting import page
from .test_whiteboards_realtime import draw, server  # noqa: F401

READ_TOOLS = {"list_whiteboards", "get_whiteboard"}
WRITE_TOOLS = {
    "create_whiteboard",
    "rename_whiteboard",
    "move_whiteboard",
    "trash_whiteboard",
    "restore_whiteboard",
}


@pytest.fixture(autouse=True)
def _fresh_rate_limit() -> None:
    rate_limit.clear()


async def token(api: Api, actor: Actor, **fields) -> str:
    _, created = await api.token(actor, **fields)
    return created["token"]


def element(element_id: str, kind: str, **fields: Any) -> dict:
    """An element as the web app stores it (the fields these tests need)."""
    return {
        "id": element_id,
        "type": kind,
        "x": 0,
        "y": 0,
        "width": 100,
        "height": 50,
        "version": 1,
        "versionNonce": 7,
        "isDeleted": False,
        **fields,
    }


# A frame holding a labelled rectangle connected by an arrow to an ellipse, a free text,
# an image and an embedded page: the last two are not in the agent's model.
SCENE = [
    element("f1", "frame", x=-50, y=-50, width=700, height=400, name="Plan"),
    element(
        "r1",
        "rectangle",
        frameId="f1",
        strokeColor="#1971c2",
        backgroundColor="#a5d8ff",
        boundElements=[{"id": "t1", "type": "text"}, {"id": "a1", "type": "arrow"}],
    ),
    element("t1", "text", text="Start", originalText="Start", containerId="r1", x=30, y=15),
    element("e1", "ellipse", x=300, boundElements=[{"id": "a1", "type": "arrow"}]),
    element(
        "a1",
        "arrow",
        x=100,
        y=25,
        width=200,
        height=0,
        points=[[0, 0], [200, 0]],
        startBinding={"elementId": "r1", "focus": 0, "gap": 8},
        endBinding={"elementId": "e1", "focus": 0, "gap": 8},
    ),
    element("t2", "text", text="Notes go here", x=0, y=200),
    element("i1", "image", x=400, y=200, status="saved"),
    element("p1", "embeddable", x=400, y=300, link="https://example.com/page"),
]


async def drawn_board(actor: Actor, project_id: str, title: str = "Plan", **fields) -> dict:
    board = await create(actor, project_id, title, **fields)
    response = await put_scene(actor, board, SCENE)
    assert response.status_code == 200, response.text
    return board


async def stored(db: AsyncSession, board_id: str) -> Doc:
    """The document of a board as stored, with what people have open written first."""
    await rooms.flush(uuid.UUID(board_id))
    await db.rollback()
    state = await db.scalar(select(Whiteboard.state).where(Whiteboard.id == uuid.UUID(board_id)))
    return document.load(state)


def entries(doc: Doc) -> dict[str, tuple[dict, str]]:
    found = {}
    for key, value in doc.get("elements", type=Map).items():
        assert isinstance(value, Map), key
        found[key] = (value["el"], value["pos"])
    return found


_BASE_FIELDS = {
    "id", "type", "x", "y", "width", "height", "angle", "strokeColor", "backgroundColor",
    "fillStyle", "strokeWidth", "strokeStyle", "roughness", "opacity", "groupIds", "frameId",
    "index", "roundness", "seed", "version", "versionNonce", "isDeleted", "boundElements",
    "updated", "link", "locked",
}  # fmt: skip
_TYPE_FIELDS = {
    "text": {
        "text", "originalText", "fontSize", "fontFamily", "textAlign", "verticalAlign",
        "containerId", "autoResize", "lineHeight",
    },
    "arrow": {
        "points", "lastCommittedPoint", "startBinding", "endBinding", "startArrowhead",
        "endArrowhead", "elbowed",
    },
    "line": {
        "points", "lastCommittedPoint", "startBinding", "endBinding", "startArrowhead",
        "endArrowhead",
    },
    "frame": {"name"},
}  # fmt: skip


def check_scene(doc: Doc, written: set[str] = frozenset()) -> dict[str, dict]:
    """The invariants the web app relies on (frontend whiteboards/board/binding.ts and
    Excalidraw): every entry an element with its id, version and nonce and a position;
    labels bound to their container both ways, arrows to what they connect both ways,
    frames that exist; and every element in ``written`` complete, with the app's colours.
    Returns the live elements."""
    found = entries(doc)
    live = {key: el for key, (el, _) in found.items() if not el.get("isDeleted")}

    def bound(el: dict, kind: str) -> list[str]:
        return [entry["id"] for entry in el.get("boundElements") or [] if entry["type"] == kind]

    for key, (el, pos) in found.items():
        assert el["id"] == key
        assert isinstance(pos, str)
        assert pos
        assert isinstance(el["version"], int | float)
        assert el["version"] >= 1
        assert isinstance(el["versionNonce"], int | float)
        if key in written:
            missing = (_BASE_FIELDS | _TYPE_FIELDS.get(el["type"], set())) - set(el)
            assert not missing, (key, missing)
            assert el["index"] == pos
            assert el["strokeColor"] in set(STROKES.values()), el
            assert el["backgroundColor"] in set(FILLS.values()), el
            for name in ("x", "y", "width", "height"):
                assert math.isfinite(el[name])
        if key not in live:
            continue
        if el["type"] == "text" and el.get("containerId"):
            container = live[el["containerId"]]
            assert key in bound(container, "text")
            assert pos > found[el["containerId"]][1]
        labels = [label for label in bound(el, "text") if label in live]
        assert len(labels) <= 1
        assert all(live[label]["containerId"] == key for label in labels)
        if el["type"] in ("arrow", "line"):
            points = el["points"]
            assert len(points) >= 2
            assert points[0] == [0, 0]
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            assert math.isclose(el["width"], max(xs) - min(xs), abs_tol=0.01)
            assert math.isclose(el["height"], max(ys) - min(ys), abs_tol=0.01)
        for side in ("startBinding", "endBinding"):
            if el.get(side):
                target = live[el[side]["elementId"]]
                assert key in bound(target, "arrow")
        for arrow in bound(el, "arrow"):
            if arrow in live:
                ends = {
                    (live[arrow].get(side) or {}).get("elementId")
                    for side in ("startBinding", "endBinding")
                }
                assert key in ends, (key, arrow)
        if el.get("frameId"):
            assert live[el["frameId"]]["type"] == "frame"
    return live


def boxes_overlap(a: dict, b: dict) -> bool:
    return not (
        a["x"] + a["width"] <= b["x"]
        or b["x"] + b["width"] <= a["x"]
        or a["y"] + a["height"] <= b["y"]
        or b["y"] + b["height"] <= a["y"]
    )


# --- The catalogue ------------------------------------------------------------


async def test_read_only_tokens_get_the_reading_tools_only(api: Api, world: World) -> None:
    async with connect(await token(api, world.editor, read_only=True)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        refused = await call(client, "create_whiteboard", project_id=world.general, title="x")
    assert names >= READ_TOOLS
    assert not names & WRITE_TOOLS
    assert refused.error["code"] == "tool.not_found"
    async with connect(await token(api, world.editor)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
    assert names >= READ_TOOLS | WRITE_TOOLS


# --- Finding and reading ------------------------------------------------------


async def test_a_board_reads_as_a_compact_list_of_elements(
    api: Api, world: World, db: AsyncSession
) -> None:
    board = await drawn_board(world.editor, world.general)
    handbook = await page(world.editor, world.general, "Handbook", level_rank=0)
    nested = await create(world.editor, world.general, "Sketch", parent_page_id=handbook["id"])
    async with connect(await token(api, world.editor)) as client:
        listed = await ok(client, "list_whiteboards", project_id=world.general)
        read = await ok(client, "get_whiteboard", id=board["id"])

    boards = {item["title"]: item for item in listed.data["whiteboards"]}
    assert set(boards) == {"Plan", "Sketch"}
    assert boards["Sketch"]["parent_page_id"] == handbook["id"]
    assert boards["Sketch"]["uri"] == f"syna://whiteboard/{nested['id']}"
    assert boards["Plan"]["level"] == {"rank": 10, "name": "Internal"}
    assert listed.data["untrusted_content"] is True
    assert listed.text.startswith("[untrusted content]")

    whiteboard = read.data["whiteboard"]
    assert (whiteboard["title"], whiteboard["can_edit"]) == ("Plan", True)
    assert whiteboard["project"]["name"] == "General"
    assert whiteboard["version"] == 1
    assert read.data["element_count"] == 7
    elements = {entry["id"]: entry for entry in read.data["elements"]}
    # The label of the rectangle is its text, not an element of its own.
    assert list(elements) == ["f1", "r1", "e1", "a1", "t2", "i1", "p1"]
    assert elements["r1"] == {
        "id": "r1",
        "kind": "rectangle",
        "x": 0,
        "y": 0,
        "width": 100,
        "height": 50,
        "text": "Start",
        "stroke": "blue",
        "fill": "blue",
        "frame_id": "f1",
    }
    assert (elements["a1"]["from"], elements["a1"]["to"]) == ("r1", "e1")
    assert (elements["a1"]["start"], elements["a1"]["end"]) == ([100, 25], [300, 25])
    assert (elements["f1"]["kind"], elements["f1"]["text"]) == ("frame", "Plan")
    assert elements["t2"]["text"] == "Notes go here"
    assert elements["i1"] == {
        "id": "i1", "kind": "other", "type": "image", "x": 400, "y": 200, "width": 100,
        "height": 50,
    }  # fmt: skip
    assert elements["p1"]["kind"] == "other"
    assert "example.com" not in read.dump()
    assert read.data["text"] == "Plan\nStart\nNotes go here"
    assert '- r1 rectangle "Start" at (0, 0) 100x50 blue/blue in frame f1' in read.text
    assert read.data["untrusted_content"] is True


async def test_a_large_board_is_read_in_windows(api: Api, world: World) -> None:
    board = await create(world.editor, world.general, "Grid")
    many = [element(f"r{index:03}", "rectangle", x=index * 10) for index in range(120)]
    assert (await put_scene(world.editor, board, many)).status_code == 200
    async with connect(await token(api, world.editor)) as client:
        first = await ok(client, "get_whiteboard", id=board["id"], limit=100)
        rest = await ok(client, "get_whiteboard", id=board["id"], offset=100, limit=100)
        too_many = await call(client, "get_whiteboard", id=board["id"], limit=501)

    assert (len(first.data["elements"]), first.data["next_offset"]) == (100, 100)
    assert "offset=100" in first.text
    assert (len(rest.data["elements"]), rest.data["next_offset"]) == (20, None)
    assert "text" not in rest.data
    assert rest.data["elements"][-1]["id"] == "r119"
    assert too_many.error["code"] == "request.invalid"


async def test_what_is_out_of_reach_reads_like_nothing(api: Api, world: World) -> None:
    restricted = await drawn_board(world.owner, world.general, "Merger", level_rank=20)
    secret = await drawn_board(world.owner, world.secret, "Payroll", level_rank=0)
    public = await drawn_board(world.owner, world.general, "Lunch", level_rank=0)
    internal = await drawn_board(world.owner, world.general, "Roadmap", level_rank=10)

    async with connect(await token(api, world.editor)) as client:
        errors = [
            (await call(client, "get_whiteboard", id=board["id"])).error
            for board in (restricted, secret, {"id": str(uuid.uuid4())})
        ]
        listed = await ok(client, "list_whiteboards", project_id=world.general)
        hidden_project = await call(client, "list_whiteboards", project_id=world.secret)
        missing_project = await call(client, "list_whiteboards", project_id=str(uuid.uuid4()))
    assert all(error == errors[-1] for error in errors), errors
    assert errors[-1]["code"] == "whiteboard.not_found"
    rest, _ = await api.token(world.editor)
    for board in (restricted, secret):
        assert (await rest.get(f"/whiteboards/{board['id']}")).status_code == 404
        assert (await rest.get(f"/whiteboards/{board['id']}/scene")).status_code == 404
    assert {item["title"] for item in listed.data["whiteboards"]} == {"Lunch", "Roadmap"}
    assert "Merger" not in listed.dump()
    assert hidden_project.error == missing_project.error

    # A token capped at a level, or limited to some projects, reaches no more than that.
    capped = await token(api, world.editor, max_level_rank=0)
    limited = await token(api, world.owner, project_ids=[world.secret])
    async with connect(capped) as client:
        listed = await ok(client, "list_whiteboards", project_id=world.general)
        above_cap = await call(client, "get_whiteboard", id=internal["id"])
    assert {item["title"] for item in listed.data["whiteboards"]} == {"Lunch"}
    assert above_cap.error == errors[-1]
    async with connect(limited) as client:
        outside = await call(client, "get_whiteboard", id=public["id"])
        inside = await ok(client, "get_whiteboard", id=secret["id"])
        refused = await call(client, "list_whiteboards", project_id=world.general)
    assert outside.error == errors[-1]
    assert inside.data["whiteboard"]["title"] == "Payroll"
    assert refused.error == missing_project.error


async def test_the_trash_is_listed_like_the_api_lists_it(api: Api, world: World) -> None:
    board = await create(world.owner, world.general, "Old", level_rank=0)
    assert (await world.owner.client.delete(f"/whiteboards/{board['id']}")).status_code == 204
    _, viewer_api = await api.token(world.viewer)
    viewer_token = viewer_api["token"]
    rest, _ = await api.token(world.viewer)
    refused_by_api = await rest.get(f"/projects/{world.general}/whiteboard-trash")
    async with connect(viewer_token) as client:
        refused = await call(client, "list_whiteboards", project_id=world.general, trash=True)
    async with connect(await token(api, world.editor)) as client:
        trashed = await ok(client, "list_whiteboards", project_id=world.general, trash=True)
        current = await ok(client, "list_whiteboards", project_id=world.general)
    assert refused_by_api.status_code == 403
    assert refused.error["code"] == refused_by_api.json()["code"] == "permission.role_required"
    assert [item["title"] for item in trashed.data["whiteboards"]] == ["Old"]
    assert trashed.data["whiteboards"][0]["purge_at"]
    assert current.data["whiteboards"] == []


# --- Creating and organising --------------------------------------------------


async def test_boards_are_created_renamed_moved_trashed_and_restored(
    api: Api, world: World, db: AsyncSession
) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=10)
    async with connect(await token(api, world.editor)) as client:
        created = await ok(client, "create_whiteboard", project_id=world.general, title="Flow")
        board_id = created.data["whiteboard"]["id"]
        renamed = await ok(client, "rename_whiteboard", id=board_id, title="Release flow")
        moved = await ok(client, "move_whiteboard", id=board_id, parent_page_id=handbook["id"])
        listed = await ok(client, "list_pages", parent_id=handbook["id"])
        back = await ok(client, "move_whiteboard", id=board_id)
        trashed = await ok(client, "trash_whiteboard", id=board_id)
        hidden = await ok(client, "list_whiteboards", project_id=world.general)
        restored = await ok(client, "restore_whiteboard", id=board_id)
        not_in_trash = await call(client, "restore_whiteboard", id=board_id)

    assert created.data["whiteboard"]["level"] == {"rank": 10, "name": "Internal"}
    assert created.data["whiteboard"]["parent_page_id"] is None
    assert renamed.data["whiteboard"]["title"] == "Release flow"
    assert moved.data["whiteboard"]["parent_page_id"] == handbook["id"]
    assert [(node["node"], node["id"]) for node in listed.data["pages"]] == [
        ("whiteboard", board_id)
    ]
    assert back.data["whiteboard"]["parent_page_id"] is None
    assert trashed.data["in_trash"] is True
    assert hidden.data["whiteboards"] == []
    assert restored.data["whiteboard"]["title"] == "Release flow"
    assert not_in_trash.error["code"] == "request.conflict"
    stored_board = (await world.editor.client.get(f"/whiteboards/{board_id}")).json()
    assert (stored_board["title"], stored_board["trashed_at"]) == ("Release flow", None)
    assert stored_board["created_by_id"] == str(world.editor.id)
    events = await api.audit(world.owner, world.acme, action="mcp.write")
    assert [(e["metadata"]["tool"], e["target_type"]) for e in reversed(events)] == [
        ("create_whiteboard", "whiteboard"),
        ("rename_whiteboard", "whiteboard"),
        ("move_whiteboard", "whiteboard"),
        ("move_whiteboard", "whiteboard"),
        ("trash_whiteboard", "whiteboard"),
        ("restore_whiteboard", "whiteboard"),
    ]
    assert all(e["target_id"] == board_id for e in events)
    assert all(e["metadata"]["token_id"] for e in events)
    # Titles are content: never in the audit metadata.
    assert "Release flow" not in str(events)


async def test_a_nested_board_follows_its_page(api: Api, world: World) -> None:
    handbook = await page(world.editor, world.general, "Handbook", level_rank=10)
    async with connect(await token(api, world.editor)) as client:
        nested = await ok(
            client,
            "create_whiteboard",
            project_id=world.general,
            title="Sketch",
            parent_page_id=handbook["id"],
        )
        below = await call(
            client,
            "create_whiteboard",
            project_id=world.general,
            title="Low",
            parent_page_id=handbook["id"],
            level_rank=0,
        )
    by_api = await world.editor.client.post(
        f"/projects/{world.general}/whiteboards",
        json={"title": "Low", "parent_page_id": handbook["id"], "level_rank": 0},
    )
    assert nested.data["whiteboard"]["level"]["rank"] == 10
    assert by_api.status_code == 409
    assert below.error["code"] == by_api.json()["code"] == "whiteboard.level_below_parent"

    raised = await world.owner.client.put(f"/pages/{handbook['id']}/level", json={"level_rank": 20})
    assert raised.status_code == 200, raised.text
    board_id = nested.data["whiteboard"]["id"]
    async with connect(await token(api, world.owner)) as client:
        read = await ok(client, "get_whiteboard", id=board_id)
    async with connect(await token(api, world.editor)) as client:
        gone = await call(client, "get_whiteboard", id=board_id)
    assert read.data["whiteboard"]["level"]["rank"] == 20
    assert read.data["whiteboard"]["path"] == [{"id": handbook["id"], "title": "Handbook"}]
    assert gone.error["code"] == "whiteboard.not_found"


async def test_a_move_that_widens_the_audience_is_left_to_a_person(api: Api, world: World) -> None:
    board = await drawn_board(world.owner, world.secret, "Payroll", level_rank=0)
    rest, created = await api.token(world.owner)
    by_api = await rest.post(f"/whiteboards/{board['id']}/move", json={"project_id": world.general})
    confirmed = await rest.post(
        f"/whiteboards/{board['id']}/move",
        json={"project_id": world.general, "confirm_widening": True},
    )
    async with connect(created["token"]) as client:
        refused = await call(client, "move_whiteboard", id=board["id"], project_id=world.general)
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert by_api.status_code == 409
    assert confirmed.json()["code"] == "auth.session_required"
    assert refused.error["code"] == by_api.json()["code"]
    assert refused.error["code"] == "whiteboard.widening_confirmation_required"
    assert refused.error["params"]["move_change"]["widening"] is True
    # Nothing that changes who reads a board is offered.
    assert "confirm_widening" not in tools["move_whiteboard"].input_schema["properties"]
    assert not any("level" in name or "share" in name or "purge" in name for name in tools)
    stored_board = (await world.owner.client.get(f"/whiteboards/{board['id']}")).json()
    assert stored_board["project_id"] == world.secret


ROLE_REFUSALS = {
    "create_whiteboard": ("post", "/projects/{project}/whiteboards", {"title": "x"}),
    "rename_whiteboard": ("patch", "/whiteboards/{board}", {"title": "x"}),
    "move_whiteboard": ("post", "/whiteboards/{board}/move", {}),
    "trash_whiteboard": ("delete", "/whiteboards/{board}", None),
    "restore_whiteboard": ("post", "/whiteboards/{trashed}/restore", None),
}


@pytest.mark.parametrize("name", sorted(ROLE_REFUSALS))
async def test_a_viewer_is_refused_like_the_api_refuses_them(
    api: Api, world: World, name: str
) -> None:
    board = await drawn_board(world.owner, world.general, "Lunch", level_rank=0)
    trashed = await create(world.owner, world.general, "Old", level_rank=0)
    assert (await world.owner.client.delete(f"/whiteboards/{trashed['id']}")).status_code == 204
    rest, created = await api.token(world.viewer)
    method, path, body = ROLE_REFUSALS[name]
    path = path.format(project=world.general, board=board["id"], trashed=trashed["id"])
    response = await rest.request(method, path, json=body)
    arguments = {
        "create_whiteboard": {"project_id": world.general, "title": "x"},
        "rename_whiteboard": {"id": board["id"], "title": "x"},
        "move_whiteboard": {"id": board["id"]},
        "trash_whiteboard": {"id": board["id"]},
        "restore_whiteboard": {"id": trashed["id"]},
    }[name]
    async with connect(created["token"]) as client:
        refused = await call(client, name, **arguments)
    assert response.status_code == 403
    assert refused.error["code"] == response.json()["code"] == "permission.role_required"
    assert (await world.owner.client.get(f"/whiteboards/{board['id']}")).json()["version"] == 1
