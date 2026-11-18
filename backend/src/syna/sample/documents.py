"""Pages and whiteboards of the sample company."""

import random
import uuid
from typing import Any

from pycrdt import Doc
from sqlalchemy import select

from syna.memory.models import MemoryItem, MemoryKind
from syna.pages import document, mirror
from syna.pages import service as pages
from syna.pages.markdown import markdown_to_page_content
from syna.pages.models import Page, PageKind
from syna.sample.content import OWNER, SampleContext, with_references
from syna.whiteboards import document as board_document
from syna.whiteboards import service as whiteboards
from syna.workspaces.models import Role

type Json = dict[str, Any]

# --- Pages ------------------------------------------------------------------


async def _store(context: SampleContext, page_id: uuid.UUID, body: str, persona: str) -> None:
    """Write Markdown with reference markers into the page, as an edit of its document."""
    state = await context.session.scalar(select(Page.state).where(Page.id == page_id))
    doc: Doc = document.load(state)
    content = with_references(markdown_to_page_content(body.strip()), context.items, context.pages)
    document.replace_content(doc, content)
    text, snapshot = document.derive(doc)
    await pages.store_content(
        context.session,
        page_id,
        state=doc.get_update(),
        text=text,
        snapshot=snapshot,
        editor_id=context.user(persona),
    )


async def add_pages(context: SampleContext) -> None:
    """Create the trees first, so that any page can mention any other, then write them."""
    session = context.session
    specs = context.data["pages"]["pages"]
    for spec in specs:
        page = await pages.create_page(
            session,
            context.principal(spec["by"]),
            await context.access(spec["by"], spec["project"]),
            title=spec["title"],
            kind=PageKind.DOC,
            icon=spec.get("icon"),
            parent_id=context.pages[spec["parent"]] if spec.get("parent") else None,
            level_rank=spec.get("level"),
        )
        context.pages[spec["key"]] = page.id
    for spec in specs:
        page_id = context.pages[spec["key"]]
        for version in spec.get("versions", []):
            persona = version.get("by", spec["by"])
            await _store(context, page_id, version["body"], persona)
            found = await pages.get_page(session, context.principal(persona), page_id, Role.EDITOR)
            await pages.save_version(session, found, version.get("label"))
        await _store(context, page_id, spec["body"], spec.get("edited_by", spec["by"]))
        # What the worker would do a few seconds later: mirror the text, record the references.
        await mirror.sync_page(session, page_id)


async def trash_pages(context: SampleContext) -> None:
    for spec in context.data["pages"]["pages"]:
        if spec.get("trash"):
            found = await pages.get_page(
                context.session,
                context.principal(spec.get("by", OWNER)),
                context.pages[spec["key"]],
                Role.EDITOR,
            )
            await pages.trash_page(context.session, found)


# --- Whiteboards ------------------------------------------------------------

_SHAPE_WIDTH = 220
_SHAPE_HEIGHT = 90
_FONT_SIZE = 18
_LINE_HEIGHT = 1.25
_COLORS = {
    "blue": "#a5d8ff",
    "green": "#b2f2bb",
    "yellow": "#ffec99",
    "red": "#ffc9c9",
    "grey": "#e9ecef",
}


class _Scene:
    """Valid Excalidraw elements for boxes, their labels and the arrows between them."""

    def __init__(self, seed: str) -> None:
        self.random = random.Random(seed)
        self.elements: list[Json] = []
        self.shapes: dict[str, Json] = {}

    def _base(self, element_id: str, kind: str, x: float, y: float, w: float, h: float) -> Json:
        return {
            "id": element_id,
            "type": kind,
            "x": x,
            "y": y,
            "width": w,
            "height": h,
            "angle": 0,
            "strokeColor": "#1e1e1e",
            "backgroundColor": "transparent",
            "fillStyle": "solid",
            "strokeWidth": 2,
            "strokeStyle": "solid",
            "roughness": 1,
            "opacity": 100,
            "groupIds": [],
            "frameId": None,
            "roundness": None,
            "seed": self.random.randrange(1, 2**31),
            "version": 1,
            "versionNonce": self.random.randrange(1, 2**31),
            "isDeleted": False,
            "boundElements": [],
            "updated": 1,
            "link": None,
            "locked": False,
        }

    def _text(
        self, element_id: str, text: str, cx: float, cy: float, container: str | None
    ) -> Json:
        lines = text.split("\n")
        width = max(len(line) for line in lines) * _FONT_SIZE * 0.55
        height = len(lines) * _FONT_SIZE * _LINE_HEIGHT
        element = self._base(element_id, "text", cx - width / 2, cy - height / 2, width, height)
        element.update(
            text=text,
            originalText=text,
            fontSize=_FONT_SIZE,
            fontFamily=5,
            textAlign="center",
            verticalAlign="middle",
            containerId=container,
            autoResize=True,
            lineHeight=_LINE_HEIGHT,
        )
        return element

    def shape(self, spec: Json) -> None:
        kind = spec.get("type", "rectangle")
        w, h = spec.get("width", _SHAPE_WIDTH), spec.get("height", _SHAPE_HEIGHT)
        shape = self._base(spec["id"], kind, spec["x"], spec["y"], w, h)
        shape["backgroundColor"] = _COLORS[spec.get("color", "grey")]
        shape["roundness"] = {"type": 3} if kind == "rectangle" else None
        label = self._text(
            f"{spec['id']}-label", spec["label"], spec["x"] + w / 2, spec["y"] + h / 2, spec["id"]
        )
        shape["boundElements"].append({"type": "text", "id": label["id"]})
        self.shapes[spec["id"]] = shape
        self.elements.extend([shape, label])

    def arrow(self, spec: Json) -> None:
        source, target = self.shapes[spec["from"]], self.shapes[spec["to"]]
        sx, sy = source["x"] + source["width"] / 2, source["y"] + source["height"] / 2
        tx, ty = target["x"] + target["width"] / 2, target["y"] + target["height"] / 2
        gap = 8
        if abs(tx - sx) >= abs(ty - sy):
            side = 1 if tx > sx else -1
            start = (sx + side * (source["width"] / 2 + gap), sy)
            end = (tx - side * (target["width"] / 2 + gap), ty)
        else:
            side = 1 if ty > sy else -1
            start = (sx, sy + side * (source["height"] / 2 + gap))
            end = (tx, ty - side * (target["height"] / 2 + gap))
        dx, dy = end[0] - start[0], end[1] - start[1]
        arrow_id = f"{spec['from']}-to-{spec['to']}"
        arrow = self._base(arrow_id, "arrow", start[0], start[1], abs(dx), abs(dy))
        arrow.update(
            roundness={"type": 2},
            points=[[0, 0], [dx, dy]],
            lastCommittedPoint=None,
            startBinding={"elementId": source["id"], "focus": 0, "gap": gap},
            endBinding={"elementId": target["id"], "focus": 0, "gap": gap},
            startArrowhead=None,
            endArrowhead="arrow",
            elbowed=False,
        )
        source["boundElements"].append({"type": "arrow", "id": arrow_id})
        target["boundElements"].append({"type": "arrow", "id": arrow_id})
        self.elements.append(arrow)
        if spec.get("label"):
            label = self._text(
                f"{arrow_id}-label", spec["label"], start[0] + dx / 2, start[1] + dy / 2, arrow_id
            )
            arrow["boundElements"].append({"type": "text", "id": label["id"]})
            self.elements.append(label)

    def note(self, spec: Json) -> None:
        element = self._text(f"note-{len(self.elements)}", spec["text"], spec["x"], spec["y"], None)
        element["textAlign"] = "left"
        element["x"] = spec["x"]
        self.elements.append(element)


def scene(spec: Json) -> list[Json]:
    """The Excalidraw elements of a whiteboard of the data."""
    drawing = _Scene(spec["key"])
    for shape in spec["shapes"]:
        drawing.shape(shape)
    for arrow in spec.get("arrows", []):
        drawing.arrow(arrow)
    for note in spec.get("notes", []):
        drawing.note(note)
    return drawing.elements


async def make_board(
    context: SampleContext, spec: Json, *, parent_page_id: uuid.UUID | None = None
) -> uuid.UUID:
    """Create a whiteboard of the data, drawn from its shapes, and mirror its text."""
    session = context.session
    access = await context.access(spec["by"], spec["project"])
    board = await whiteboards.create_whiteboard(
        session,
        access,
        title=spec["title"],
        level_rank=spec.get("level"),
        parent_page_id=parent_page_id,
        principal=context.principal(spec["by"]),
    )
    board_id = board.id
    doc: Doc = board_document.load(None)
    board_document.replace_scene(doc, scene(spec), {})
    text, snapshot = board_document.derive(doc)
    await whiteboards.store_content(
        session,
        board_id,
        state=doc.get_update(),
        text=text,
        snapshot=snapshot,
        editor_id=access.user_id,
    )
    # What the worker would do a few seconds later: the text reaches the memory.
    session.expire(board)
    await whiteboards.refresh_mirror(session, board_id)
    context.items[spec["key"]] = await session.scalar(
        select(MemoryItem.id).where(
            MemoryItem.kind == MemoryKind.PAGE, MemoryItem.external_id == str(board_id)
        )
    )
    return board_id


async def add_whiteboards(context: SampleContext) -> None:
    for spec in context.data["whiteboards"]["whiteboards"]:
        await make_board(context, spec)
