"""Whiteboards for agents: a small element model, turned into Excalidraw elements and back.

An agent never sees nor writes Excalidraw JSON. It reads a board as a compact
list (:func:`describe`): one entry per element with its ``kind`` (``rectangle``,
``ellipse``, ``diamond``, ``text``, ``sticky``, ``arrow``, ``line``, ``frame``,
or ``other`` for everything this model does not cover), position, size, text,
colours by name, what an arrow connects and the frame an element is in. The
label of a shape or an arrow (an Excalidraw text bound to its container) is the
``text`` of its container, not an element of its own.

It writes through :class:`Board`, a view of the ``elements`` map of the Yjs
document (layout in :mod:`syna.whiteboards.document`) that keeps the
invariants the web app relies on: every element complete, with an ``id``, a
``version`` and a ``versionNonce`` that change with every write (the app
applies an element only when that stamp changes), a label bound to its
container in both directions (``containerId`` and the container's
``boundElements``), an arrow bound to what it connects in both directions
(``startBinding``/``endBinding`` and the target's ``boundElements``), and a
fractional index (``pos``, also the element's ``index``) above everything
already drawn. Elements of kind ``other`` (images, freehand drawings, embedded
pages, elbow arrows...) are never changed, moved or deleted; an element that
leaves them is the only one written.
"""

import copy
import math
import secrets
import textwrap
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from pycrdt import Doc, Map

from syna.mcp.tools import ToolError
from syna.whiteboards.document import ELEMENTS, key_after

type Json = dict[str, Any]
type Point = tuple[float, float]

# Colours by name: those of Excalidraw's own palette, the one the app's colour picker
# offers. A stroke takes the strong shade of its colour, a fill the light one.
STROKES = {
    "black": "#1e1e1e",
    "gray": "#343a40",
    "red": "#e03131",
    "pink": "#c2255c",
    "violet": "#6741d9",
    "blue": "#1971c2",
    "cyan": "#0c8599",
    "teal": "#099268",
    "green": "#2f9e44",
    "yellow": "#f08c00",
    "orange": "#e8590c",
}
FILLS = {
    "none": "transparent",
    "white": "#ffffff",
    "gray": "#e9ecef",
    "red": "#ffc9c9",
    "pink": "#fcc2d7",
    "violet": "#d0bfff",
    "blue": "#a5d8ff",
    "cyan": "#99e9f2",
    "teal": "#96f2d7",
    "green": "#b2f2bb",
    "yellow": "#ffec99",
    "orange": "#ffd8a8",
}
_STROKE_NAMES = {value: name for name, value in STROKES.items()}
_FILL_NAMES = {value: name for name, value in FILLS.items()}
# Excalidraw's sizes S, M, L and XL.
TEXT_SIZES = {"small": 16, "medium": 20, "large": 28, "huge": 36}

SHAPES = frozenset({"rectangle", "ellipse", "diamond", "sticky"})
# What an arrow or a line may start or end at.
BINDABLE = SHAPES | {"text"}
# What holds a label.
LABELLED = SHAPES | {"arrow"}
# What an agent can write; everything else on a board is read as kind "other".
KINDS = SHAPES | {"text", "arrow", "line", "frame"}

# Excalidraw's own values: Excalifont, its line height, the padding around a label.
_FONT_FAMILY = 5
_LINE_HEIGHT = 1.25
_LABEL_PADDING = 5
_LABEL_SIZE = 20
_ARROW_LABEL_SIZE = 16
# An estimate of the average width of a character of Excalifont, by font size: the
# app measures text again when it is edited.
_CHAR_WIDTH = 0.55
# How far an arrow stops from the edge of what it points at.
_ARROW_GAP = 8
_STICKY = {"kind": "sticky"}
_MIN_SIZE = {
    "rectangle": (160.0, 80.0),
    "ellipse": (160.0, 100.0),
    "diamond": (160.0, 120.0),
    "sticky": (200.0, 200.0),
}
_MAX_LABEL_WIDTH = 360.0


def _number(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return default
    return float(value)


def _rounded(value: float) -> float | int:
    value = round(value, 1)
    return int(value) if value.is_integer() else value


def _now_ms() -> int:
    return int(time.time() * 1000)


def _random_int() -> int:
    return secrets.randbelow(2**31 - 1) + 1


def new_id() -> str:
    """An element id like Excalidraw's: 20 URL-safe characters."""
    return secrets.token_urlsafe(15)


# --- Reading ----------------------------------------------------------------


def _is_sticky(element: Json) -> bool:
    data = element.get("customData")
    return isinstance(data, dict) and data.get("kind") == "sticky"


def kind_of(element: Json, live: dict[str, Json]) -> str:
    """The kind of an element for an agent; ``label`` for a text bound to a live container."""
    kind = element.get("type")
    if kind == "rectangle":
        return "sticky" if _is_sticky(element) else "rectangle"
    if kind in ("ellipse", "diamond", "frame", "line"):
        return str(kind)
    if kind == "arrow":
        return "other" if element.get("elbowed") else "arrow"
    if kind == "text":
        container = element.get("containerId")
        return "label" if isinstance(container, str) and container in live else "text"
    return "other"


def _points(element: Json) -> list[Point]:
    """The absolute points of an arrow or a line."""
    x, y = _number(element.get("x")), _number(element.get("y"))
    points = []
    for point in element.get("points") or []:
        if isinstance(point, list | tuple) and len(point) >= 2:
            points.append((x + _number(point[0]), y + _number(point[1])))
    return points or [(x, y)]


def _bound_id(binding: Any) -> str | None:
    if isinstance(binding, dict) and isinstance(binding.get("elementId"), str):
        return binding["elementId"]
    return None


def _label_text(label: Json) -> str:
    original = label.get("originalText")
    return original if isinstance(original, str) else str(label.get("text") or "")


def describe(elements: Iterable[Json]) -> list[Json]:
    """The compact view of the live elements of a scene, back to front."""
    elements = [element for element in elements if isinstance(element.get("id"), str)]
    live = {element["id"]: element for element in elements}
    labels: dict[str, Json] = {}
    for element in elements:
        if kind_of(element, live) == "label":
            labels.setdefault(element["containerId"], element)
    out = []
    for element in elements:
        kind = kind_of(element, live)
        if kind == "label":
            continue
        entry: Json = {"id": element["id"], "kind": kind}
        if kind == "other":
            entry["type"] = str(element.get("type"))
        entry |= {
            "x": _rounded(_number(element.get("x"))),
            "y": _rounded(_number(element.get("y"))),
            "width": _rounded(_number(element.get("width"))),
            "height": _rounded(_number(element.get("height"))),
        }
        if kind == "text":
            entry["text"] = _label_text(element)
        elif kind == "frame":
            entry["text"] = element.get("name") or ""
        elif element["id"] in labels:
            entry["text"] = _label_text(labels[element["id"]])
        if kind in SHAPES | {"text", "arrow", "line"}:
            stroke = element.get("strokeColor")
            entry["stroke"] = _STROKE_NAMES.get(stroke, stroke)
        if kind in SHAPES:
            fill = element.get("backgroundColor")
            entry["fill"] = _FILL_NAMES.get(fill, fill)
        if kind in ("arrow", "line"):
            points = _points(element)
            entry["start"] = [_rounded(points[0][0]), _rounded(points[0][1])]
            entry["end"] = [_rounded(points[-1][0]), _rounded(points[-1][1])]
            if kind == "arrow":
                start = _bound_id(element.get("startBinding"))
                end = _bound_id(element.get("endBinding"))
                entry["from"] = start if start in live else None
                entry["to"] = end if end in live else None
        frame = element.get("frameId")
        if isinstance(frame, str) and frame in live:
            entry["frame_id"] = frame
        groups = element.get("groupIds")
        if isinstance(groups, list) and groups:
            entry["group_ids"] = [str(group) for group in groups]
        out.append(entry)
    return out


def describe_line(entry: Json) -> str:
    """One line of text for an element of :func:`describe`."""
    kind = entry["kind"] if entry["kind"] != "other" else f"other ({entry['type']})"
    words = f' "{" ".join(str(entry["text"]).split())}"' if entry.get("text") else ""
    if entry["kind"] in ("arrow", "line"):
        start = entry.get("from") or tuple(entry["start"])
        end = entry.get("to") or tuple(entry["end"])
        where = f"from {start} to {end}"
    else:
        where = f"at ({entry['x']}, {entry['y']}) {entry['width']}x{entry['height']}"
    colours = "/".join(str(entry[key]) for key in ("stroke", "fill") if entry.get(key))
    frame = f" in frame {entry['frame_id']}" if entry.get("frame_id") else ""
    return f"- {entry['id']} {kind}{words} {where}{f' {colours}' if colours else ''}{frame}"


# --- Text and geometry --------------------------------------------------------


def _wrap(text: str, size: float, width: float) -> str:
    """Text broken into lines that fit ``width``, as Excalidraw wraps a label."""
    columns = max(1, int(width / (size * _CHAR_WIDTH)))
    lines = []
    for paragraph in text.split("\n"):
        lines += textwrap.wrap(paragraph, columns, break_on_hyphens=False) or [""]
    return "\n".join(lines)


def _measure(text: str, size: float) -> tuple[float, float]:
    lines = text.split("\n")
    longest = max(len(line) for line in lines)
    return max(longest, 1) * size * _CHAR_WIDTH, len(lines) * size * _LINE_HEIGHT


def auto_size(kind: str, text: str | None) -> tuple[float, float]:
    """The size of a shape when the agent gives none: room for its label."""
    width, height = _MIN_SIZE[kind]
    if not text:
        return width, height
    text_width, _ = _measure(text, _LABEL_SIZE)
    text_width = min(text_width, _MAX_LABEL_WIDTH)
    text_width, text_height = _measure(_wrap(text, _LABEL_SIZE, text_width), _LABEL_SIZE)
    factor = {"ellipse": 1.45, "diamond": 2.0}.get(kind, 1.0)
    return (
        max(width, round((text_width + 40) * factor)),
        max(height, round((text_height + 40) * factor)),
    )


def _center(element: Json) -> Point:
    return (
        _number(element.get("x")) + _number(element.get("width")) / 2,
        _number(element.get("y")) + _number(element.get("height")) / 2,
    )


def _edge(element: Json, toward: Point) -> Point:
    """Where a line from the centre of ``element`` toward a point leaves it, plus the gap."""
    cx, cy = _center(element)
    dx, dy = toward[0] - cx, toward[1] - cy
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return cx, cy
    a = max(abs(_number(element.get("width"))) / 2, 1.0)
    b = max(abs(_number(element.get("height"))) / 2, 1.0)
    kind = element.get("type")
    if kind == "ellipse":
        scale = 1 / math.hypot(dx / a, dy / b)
    elif kind == "diamond":
        scale = 1 / (abs(dx) / a + abs(dy) / b)
    else:
        scale = 1 / max(abs(dx) / a, abs(dy) / b)
    scale = min(scale, 1.0)
    return (
        cx + dx * scale + dx / length * _ARROW_GAP,
        cy + dy * scale + dy / length * _ARROW_GAP,
    )


def _midpoint(points: list[Point]) -> Point:
    if len(points) % 2:
        return points[len(points) // 2]
    first, second = points[len(points) // 2 - 1], points[len(points) // 2]
    return (first[0] + second[0]) / 2, (first[1] + second[1]) / 2


def _label_width(container: Json, size: float) -> float:
    """The widest a label may be inside its container (Excalidraw's rule, by shape)."""
    width = abs(_number(container.get("width")))
    kind = container.get("type")
    if kind == "arrow":
        return max(width * 0.7, size * 11)
    if kind == "ellipse":
        width = width / 2 * math.sqrt(2)
    elif kind == "diamond":
        width = width / 2
    return max(width - 2 * _LABEL_PADDING, 20.0)


# --- Writing ------------------------------------------------------------------


def _base(kind: str, element_id: str, x: float, y: float, width: float, height: float) -> Json:
    """The fields every Excalidraw element has, with Excalidraw's defaults."""
    return {
        "id": element_id,
        "type": kind,
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "angle": 0,
        "strokeColor": STROKES["black"],
        "backgroundColor": FILLS["none"],
        "fillStyle": "solid",
        "strokeWidth": 2,
        "strokeStyle": "solid",
        "roughness": 1,
        "opacity": 100,
        "groupIds": [],
        "frameId": None,
        "index": None,
        "roundness": None,
        "seed": _random_int(),
        "version": 1,
        "versionNonce": _random_int(),
        "isDeleted": False,
        "boundElements": None,
        "updated": _now_ms(),
        "link": None,
        "locked": False,
    }


def _text_element(element_id: str, text: str, size: float, colour: str) -> Json:
    width, height = _measure(text, size)
    return {
        **_base("text", element_id, 0, 0, width, height),
        "strokeColor": colour,
        "text": text,
        "originalText": text,
        "fontSize": size,
        "fontFamily": _FONT_FAMILY,
        "textAlign": "left",
        "verticalAlign": "top",
        "containerId": None,
        "autoResize": True,
        "lineHeight": _LINE_HEIGHT,
    }


@dataclass
class _Entry:
    element: Json
    pos: str


@dataclass(frozen=True, slots=True)
class Spec:
    """A new element as an agent describes it, before it has an id."""

    kind: str
    x: float | None = None
    y: float | None = None
    width: float | None = None
    height: float | None = None
    text: str | None = None
    stroke: str | None = None
    fill: str | None = None
    size: str | None = None
    start: str | Point | None = None
    end: str | Point | None = None
    frame: str | None = None


def refused(code: str, message: str, ids: Iterable[str]) -> ToolError:
    return ToolError(code, message, ids=sorted(set(ids)))


class Board:
    """The elements of a whiteboard's document, changed as one write.

    Built from a document (a draft the room then sends as one update), changed
    through the methods below, and written back with :meth:`save`. A method that
    refuses raises a :class:`ToolError` and the document is left as it was.
    """

    def __init__(self, doc: Doc) -> None:
        self.doc = doc
        self.entries: dict[str, _Entry] = {}
        top: str | None = None
        for key, value in list(doc.get(ELEMENTS, type=Map).items()):
            if not isinstance(value, Map):
                continue
            try:
                element = value.get("el")
                element = element.to_py() if hasattr(element, "to_py") else element
                pos = value.get("pos")
            except Exception:
                continue
            pos = pos if isinstance(pos, str) else ""
            top = pos if top is None or pos > top else top
            if isinstance(element, dict) and element.get("id") == key:
                self.entries[key] = _Entry(copy.deepcopy(element), pos)
        self._top = top
        self._changed: set[str] = set()
        self._created: set[str] = set()

    # --- Looking up -----------------------------------------------------------

    def live(self, element_id: str) -> Json | None:
        entry = self.entries.get(element_id)
        if entry is None or entry.element.get("isDeleted"):
            return None
        return entry.element

    def kind(self, element: Json) -> str:
        container = element.get("containerId")
        if element.get("type") == "text" and isinstance(container, str):
            return "label" if self.live(container) is not None else "text"
        return kind_of(element, {})

    def live_elements(self) -> list[Json]:
        return [entry.element for key, entry in self.entries.items() if self.live(key)]

    def label_of(self, container: Json) -> Json | None:
        for entry in container.get("boundElements") or []:
            if isinstance(entry, dict) and entry.get("type") == "text":
                label = self.live(str(entry.get("id")))
                if label is not None and label.get("containerId") == container["id"]:
                    return label
        return None

    def arrows_at(self, element_id: str) -> list[Json]:
        """The arrows bound to an element, that an agent may change."""
        return [
            element
            for element in self.live_elements()
            if self.kind(element) == "arrow"
            and element_id
            in (_bound_id(element.get("startBinding")), _bound_id(element.get("endBinding")))
        ]

    def children_of(self, frame_id: str) -> list[Json]:
        return [
            element
            for element in self.live_elements()
            if element.get("frameId") == frame_id and self.kind(element) != "label"
        ]

    def require(self, ids: Iterable[str]) -> list[Json]:
        """The live elements an agent may change: all of them, or a refusal naming the others."""
        ids = list(dict.fromkeys(ids))
        missing = [element_id for element_id in ids if self.live(element_id) is None]
        if missing:
            raise refused(
                "whiteboard.element_not_found",
                "Not on the whiteboard (deleted meanwhile, or never there): "
                + ", ".join(missing)
                + ". Read it again with get_whiteboard.",
                missing,
            )
        found = [self.live(element_id) for element_id in ids]
        others = [el["id"] for el in found if el and self.kind(el) not in KINDS]
        if others:
            raise refused(
                "whiteboard.element_not_supported",
                "These elements are not shapes, texts, stickies, arrows, lines or frames (or are "
                "the label of one: change its text instead), and only a person changes them: "
                + ", ".join(others),
                others,
            )
        locked = [el["id"] for el in found if el and el.get("locked")]
        if locked:
            raise refused(
                "whiteboard.element_locked",
                "A person locked these elements on the board: " + ", ".join(locked),
                locked,
            )
        return [element for element in found if element is not None]

    # --- Changing -----------------------------------------------------------------

    def touch(self, element: Json) -> None:
        self._changed.add(element["id"])

    def _place(self, element: Json, *, above: str | None = None) -> None:
        """A new element: on top of everything, or right above ``above`` (its container)."""
        if above is not None and self.entries[above].pos:
            pos = self.entries[above].pos + "V"
        else:
            pos = self._top = key_after(self._top)
        element["index"] = pos
        self.entries[element["id"]] = _Entry(element, pos)
        self._created.add(element["id"])

    def delete(self, element: Json) -> None:
        element["isDeleted"] = True
        self.touch(element)

    def _bind(self, arrow: Json, side: str, target: Json | None) -> None:
        """Bind one end of an arrow, or unbind it with None; the targets follow."""
        key = "startBinding" if side == "start" else "endBinding"
        other = _bound_id(arrow.get("endBinding" if side == "start" else "startBinding"))
        old = _bound_id(arrow.get(key))
        previous = self.live(old) if old is not None and old != other else None
        # What the agent may not change keeps an entry that names nothing: the app skips it.
        if previous is not None and self.kind(previous) in KINDS:
            previous["boundElements"] = [
                entry
                for entry in previous.get("boundElements") or []
                if not (isinstance(entry, dict) and entry.get("id") == arrow["id"])
            ]
            self.touch(previous)
        if target is None:
            arrow[key] = None
            return
        arrow[key] = {"elementId": target["id"], "focus": 0, "gap": _ARROW_GAP}
        bound = list(target.get("boundElements") or [])
        if not any(isinstance(entry, dict) and entry.get("id") == arrow["id"] for entry in bound):
            target["boundElements"] = [*bound, {"id": arrow["id"], "type": "arrow"}]
            self.touch(target)

    def _endpoint(self, value: str | Point) -> Json | Point:
        if isinstance(value, tuple):
            return value
        target = self.live(value)
        if target is None:
            raise refused(
                "whiteboard.element_not_found",
                f"An arrow or a line cannot start or end at {value}: it is not on the whiteboard",
                [value],
            )
        if self.kind(target) not in BINDABLE:
            raise refused(
                "whiteboard.not_bindable",
                f"An arrow or a line starts or ends at a shape, a sticky or a text, not at {value}",
                [value],
            )
        return target

    def connect(self, line: Json, start: str | Point | None, end: str | Point | None) -> None:
        """Point an arrow or a line from ``start`` to ``end`` (an element or a point).

        An end left out stays where it is, bound to what it was bound to. Arrows are
        bound to the elements they touch, lines are only drawn up to their edges.
        """
        points = _points(line)
        wanted = {"start": start, "end": end}
        resolved: dict[str, Json | Point] = {}
        for side, key, point in (
            ("start", "startBinding", points[0]),
            ("end", "endBinding", points[-1]),
        ):
            value = wanted[side]
            if value is not None:
                resolved[side] = self._endpoint(value)
                continue
            # An end that stays keeps what it is bound to, whatever that is; bound to
            # something deleted meanwhile, it stays where it was drawn.
            bound = _bound_id(line.get(key))
            target = self.live(bound) if bound is not None else None
            if bound is not None and target is None:
                line[key] = None
            resolved[side] = target if target is not None else point
        if (
            isinstance(resolved["start"], dict)
            and isinstance(resolved["end"], dict)
            and resolved["start"]["id"] == resolved["end"]["id"]
        ):
            raise refused(
                "whiteboard.invalid_connection",
                "An arrow or a line cannot start and end at the same element",
                [resolved["start"]["id"]],
            )
        if line["type"] == "arrow":
            for side in ("start", "end"):
                if wanted[side] is not None:
                    target = resolved[side]
                    self._bind(line, side, target if isinstance(target, dict) else None)
        middle = points[1:-1] if start is None or end is None else []
        self._route(line, resolved["start"], resolved["end"], middle)

    def _route(
        self, line: Json, start: Json | Point, end: Json | Point, middle: list[Point]
    ) -> None:
        def reference(value: Json | Point) -> Point:
            return _center(value) if isinstance(value, dict) else value

        after_start = middle[0] if middle else reference(end)
        before_end = middle[-1] if middle else reference(start)
        first = _edge(start, after_start) if isinstance(start, dict) else start
        last = _edge(end, before_end) if isinstance(end, dict) else end
        points = [first, *middle, last]
        x0, y0 = first
        line["x"], line["y"] = x0, y0
        line["points"] = [[px - x0, py - y0] for px, py in points]
        line["width"] = max(px for px, _ in points) - min(px for px, _ in points)
        line["height"] = max(py for _, py in points) - min(py for _, py in points)
        self.touch(line)
        label = self.label_of(line)
        if label is not None:
            self._fit_label(line, label, rewrap=False)

    def follow(self, element: Json, *, resized: bool = False) -> None:
        """After a shape moved or changed size: its label and the arrows bound to it follow."""
        label = self.label_of(element)
        if label is not None:
            self._fit_label(element, label, rewrap=resized)
        for arrow in self.arrows_at(element["id"]):
            # Its bound ends are drawn again from what they are bound to, whatever that is.
            self.connect(arrow, None, None)

    def _fit_label(self, container: Json, label: Json, *, rewrap: bool = True) -> None:
        """Centre a label on its container, wrapped again to its width when ``rewrap``
        (new text, new size); a shape grows to hold it."""
        size = _number(label.get("fontSize"), _LABEL_SIZE)
        if rewrap:
            text = _wrap(_label_text(label), size, _label_width(container, size))
            width, height = _measure(text, size)
        else:
            text = str(label.get("text") or "")
            width, height = _number(label.get("width")), _number(label.get("height"))
        if container.get("type") != "arrow":
            needed = height + 2 * _LABEL_PADDING * 4
            if rewrap and _number(container.get("height")) < needed:
                container["height"] = needed
                self.touch(container)
            cx, cy = _center(container)
        else:
            cx, cy = _midpoint(_points(container))
        label |= {"text": text, "width": width, "height": height}
        label |= {"x": cx - width / 2, "y": cy - height / 2}
        self.touch(label)

    def set_text(self, element: Json, text: str) -> None:
        """The words an element shows: a text's, a frame's title, the label of the others."""
        kind = self.kind(element)
        if kind == "frame":
            element["name"] = text or None
            self.touch(element)
            return
        if kind == "text":
            if not text:
                raise refused(
                    "whiteboard.empty_text", "A text cannot be empty: delete it", [element["id"]]
                )
            size = _number(element.get("fontSize"), TEXT_SIZES["medium"])
            width, height = _measure(text, size)
            element |= {"text": text, "originalText": text, "width": width, "height": height}
            self.touch(element)
            return
        if kind not in LABELLED:
            raise refused(
                "whiteboard.no_label", "A line has no label: add a text next to it", [element["id"]]
            )
        label = self.label_of(element)
        if not text:
            if label is not None:
                self.delete(label)
                element["boundElements"] = [
                    entry
                    for entry in element.get("boundElements") or []
                    if not (isinstance(entry, dict) and entry.get("id") == label["id"])
                ]
                self.touch(element)
            return
        if label is None:
            size = _ARROW_LABEL_SIZE if kind == "arrow" else _LABEL_SIZE
            label = _text_element(new_id(), text, size, element.get("strokeColor") or "#1e1e1e")
            label |= {
                "textAlign": "center",
                "verticalAlign": "middle",
                "containerId": element["id"],
                "frameId": element.get("frameId"),
                "groupIds": list(element.get("groupIds") or []),
            }
            self._place(label, above=element["id"])
            element["boundElements"] = [
                *(element.get("boundElements") or []),
                {"id": label["id"], "type": "text"},
            ]
            self.touch(element)
        label["originalText"] = text
        if kind == "arrow":
            self._fit_label(element, label)
        else:
            # The shape may grow to hold its label: the arrows bound to it follow.
            self.follow(element, resized=True)

    def set_colours(self, element: Json, stroke: str | None, fill: str | None) -> None:
        kind = self.kind(element)
        if stroke is not None:
            if kind == "frame":
                raise refused("whiteboard.no_colour", "A frame has no colour", [element["id"]])
            element["strokeColor"] = STROKES[stroke]
            label = self.label_of(element)
            if label is not None:
                label["strokeColor"] = STROKES[stroke]
                self.touch(label)
        if fill is not None:
            if kind not in SHAPES:
                raise refused(
                    "whiteboard.no_fill",
                    "Only shapes and stickies have a fill colour",
                    [element["id"]],
                )
            element["backgroundColor"] = FILLS[fill]
        self.touch(element)

    def move(self, element: Json, x: float | None, y: float | None) -> None:
        """Move a shape, a text or a frame; a frame takes what it holds along."""
        dx = (x - _number(element.get("x"))) if x is not None else 0.0
        dy = (y - _number(element.get("y"))) if y is not None else 0.0
        moved = [element]
        if self.kind(element) == "frame":
            children = self.children_of(element["id"])
            self.require(child["id"] for child in children)
            moved += children
        for item in moved:
            item["x"] = _number(item.get("x")) + dx
            item["y"] = _number(item.get("y")) + dy
            self.touch(item)
        for item in moved:
            if self.kind(item) in ("arrow", "line"):
                self.connect(item, None, None)
            else:
                self.follow(item)

    def resize(self, element: Json, width: float | None, height: float | None) -> None:
        if width is not None:
            element["width"] = width
        if height is not None:
            element["height"] = height
        self.touch(element)
        self.follow(element, resized=True)

    def remove(self, element: Json) -> None:
        """Delete an element with its label; arrows bound to it are left unbound where they are."""
        kind = self.kind(element)
        if kind == "frame":
            children = self.children_of(element["id"])
            self.require(child["id"] for child in children)
            for child in children:
                child["frameId"] = None
                self.touch(child)
                label = self.label_of(child)
                if label is not None:
                    label["frameId"] = None
                    self.touch(label)
        label = self.label_of(element)
        if label is not None:
            self.delete(label)
        if kind == "arrow":
            self._bind(element, "start", None)
            self._bind(element, "end", None)
        for arrow in self.arrows_at(element["id"]):
            for key in ("startBinding", "endBinding"):
                if _bound_id(arrow.get(key)) == element["id"]:
                    arrow[key] = None
            self.touch(arrow)
        self.delete(element)

    def add(self, spec: Spec, element_id: str) -> Json:
        """A new shape, text, sticky or frame (arrows and lines: :meth:`add_line`)."""
        kind = spec.kind
        if kind == "text":
            size = TEXT_SIZES[spec.size or "medium"]
            element = _text_element(
                element_id, spec.text or "", size, STROKES[spec.stroke or "black"]
            )
            element |= {"x": spec.x or 0.0, "y": spec.y or 0.0}
        elif kind == "frame":
            element = {
                **_base("frame", element_id, spec.x or 0.0, spec.y or 0.0, 0.0, 0.0),
                "name": spec.text or None,
            }
            element["width"], element["height"] = spec.width or 400.0, spec.height or 300.0
        else:
            width, height = auto_size(kind, spec.text)
            element = _base(
                "rectangle" if kind == "sticky" else kind,
                element_id,
                spec.x or 0.0,
                spec.y or 0.0,
                spec.width or width,
                spec.height or height,
            )
            fill = spec.fill or ("yellow" if kind == "sticky" else "none")
            element |= {
                "strokeColor": STROKES[spec.stroke or "black"],
                "backgroundColor": FILLS[fill],
                "roundness": {"type": 2} if kind == "diamond" else None,
            }
            if kind in ("rectangle", "sticky"):
                element["roundness"] = {"type": 3}
            if kind == "sticky":
                element["customData"] = dict(_STICKY)
        self._place(element)
        if kind in SHAPES and spec.text:
            self.set_text(element, spec.text)
        return element

    def add_line(self, spec: Spec, element_id: str) -> Json:
        start, end = spec.start, spec.end
        if start is None or end is None:
            raise ValueError("An arrow or a line needs both ends")
        origin = start if isinstance(start, tuple) else (0.0, 0.0)
        element = {
            **_base(spec.kind, element_id, origin[0], origin[1], 0.0, 0.0),
            "strokeColor": STROKES[spec.stroke or "black"],
            "roundness": {"type": 2},
            "points": [[0, 0], [0, 0]],
            "lastCommittedPoint": None,
            "startBinding": None,
            "endBinding": None,
            "startArrowhead": None,
            "endArrowhead": "arrow" if spec.kind == "arrow" else None,
        }
        if spec.kind == "arrow":
            element["elbowed"] = False
        self._place(element)
        self.connect(element, start, end)
        if spec.kind == "arrow" and spec.text:
            self.set_text(element, spec.text)
        return element

    def put_in_frame(self, frame: Json, members: list[Json]) -> None:
        """Put elements in a frame; a frame without a given size is drawn around them."""
        for member in members:
            if self.kind(member) == "frame":
                raise refused(
                    "whiteboard.invalid_frame", "A frame cannot hold a frame", [member["id"]]
                )
            member["frameId"] = frame["id"]
            self.touch(member)
            label = self.label_of(member)
            if label is not None:
                label["frameId"] = frame["id"]
                self.touch(label)

    def fit_frame(self, frame: Json, members: list[Json], padding: float = 40.0) -> None:
        boxes = [_box(member) for member in members]
        left = min(box[0] for box in boxes) - padding
        top = min(box[1] for box in boxes) - padding
        right = max(box[2] for box in boxes) + padding
        bottom = max(box[3] for box in boxes) + padding
        frame |= {"x": left, "y": top, "width": right - left, "height": bottom - top}
        self.touch(frame)

    def bounds(self) -> tuple[float, float, float, float] | None:
        """The box around everything drawn: left, top, right, bottom."""
        boxes = [_box(element) for element in self.live_elements()]
        if not boxes:
            return None
        return (
            min(box[0] for box in boxes),
            min(box[1] for box in boxes),
            max(box[2] for box in boxes),
            max(box[3] for box in boxes),
        )

    def _ensure_changeable(self) -> None:
        """Refuse the whole change when it reaches, directly or through what follows it
        (arrows bound to a moved shape, labels, binding targets, frame members), an element
        a person locked or one the tools do not model."""
        reached = [self.entries[key].element for key in sorted(self._changed - self._created)]
        others = [el["id"] for el in reached if self.kind(el) not in KINDS | {"label"}]
        if others:
            raise refused(
                "whiteboard.element_not_supported",
                "This change would also change elements only a person changes: "
                + ", ".join(others),
                others,
            )
        locked = [el["id"] for el in reached if el.get("locked")]
        if locked:
            raise refused(
                "whiteboard.element_locked",
                "This change would also change elements a person locked on the board: "
                + ", ".join(locked),
                locked,
            )

    def save(self) -> list[str]:
        """Write what changed into the document, as one transaction; returns the ids written.

        Nothing is written when the change reaches what an agent may not change."""
        self._ensure_changeable()
        element_map = self.doc.get(ELEMENTS, type=Map)
        written = sorted(self._changed | self._created)
        with self.doc.transaction():
            for element_id in written:
                entry = self.entries[element_id]
                element = entry.element
                if element_id in self._created:
                    element_map[element_id] = Map({"el": element, "pos": entry.pos})
                    continue
                element["version"] = int(_number(element.get("version"))) + 1
                element["versionNonce"] = _random_int()
                element["updated"] = _now_ms()
                element_map[element_id]["el"] = element
        return written


def _box(element: Json) -> tuple[float, float, float, float]:
    if element.get("type") in ("arrow", "line"):
        points = _points(element)
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        return min(xs), min(ys), max(xs), max(ys)
    x, y = _number(element.get("x")), _number(element.get("y"))
    return x, y, x + abs(_number(element.get("width"))), y + abs(_number(element.get("height")))


# --- Diagrams -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Node:
    key: str
    label: str
    kind: str


def layout(
    nodes: list[Node], edges: list[tuple[str, str]], direction: str
) -> dict[str, tuple[float, float, float, float]]:
    """A layered layout: ``key -> (x, y, width, height)`` from the origin.

    Longest-path layering (an edge that closes a cycle is left out of it), nodes of
    a layer in the order they were given, sizes from their labels, fixed gaps: no
    two nodes overlap.
    """
    order = {node.key: index for index, node in enumerate(nodes)}
    successors: dict[str, list[str]] = {node.key: [] for node in nodes}
    for start, end in edges:
        successors[start].append(end)
    # Depth-first in the order given: an edge to a node still on the path closes a cycle.
    state: dict[str, int] = {}
    forward: list[tuple[str, str]] = []
    for root in order:
        if root in state:
            continue
        state[root] = 1
        stack = [(root, iter(successors[root]))]
        while stack:
            node, following = stack[-1]
            successor = next(following, None)
            if successor is None:
                state[node] = 2
                stack.pop()
            elif state.get(successor) == 1:
                continue
            else:
                forward.append((node, successor))
                if successor not in state:
                    state[successor] = 1
                    stack.append((successor, iter(successors[successor])))
    layer = dict.fromkeys(order, 0)
    incoming = dict.fromkeys(order, 0)
    for _, end in forward:
        incoming[end] += 1
    ready = sorted((key for key in order if incoming[key] == 0), key=order.__getitem__)
    while ready:
        node = ready.pop(0)
        for start, end in forward:
            if start != node:
                continue
            layer[end] = max(layer[end], layer[node] + 1)
            incoming[end] -= 1
            if incoming[end] == 0:
                ready.append(end)
                ready.sort(key=order.__getitem__)
    sizes = {node.key: auto_size(node.kind, node.label) for node in nodes}
    layers: list[list[str]] = [[] for _ in range(max(layer.values(), default=0) + 1)]
    for node in nodes:
        layers[layer[node.key]].append(node.key)
    across, along = (0, 1) if direction == "down" else (1, 0)
    gap_across, gap_along = 60.0, 120.0
    spans = [
        sum(sizes[key][across] for key in keys) + gap_across * (len(keys) - 1) for keys in layers
    ]
    widest = max(spans, default=0.0)
    placed: dict[str, tuple[float, float, float, float]] = {}
    offset_along = 0.0
    for keys, span in zip(layers, spans, strict=True):
        depth = max((sizes[key][along] for key in keys), default=0.0)
        offset_across = (widest - span) / 2
        for key in keys:
            size = sizes[key]
            position = [0.0, 0.0]
            position[across] = offset_across
            position[along] = offset_along + (depth - size[along]) / 2
            placed[key] = (position[0], position[1], size[0], size[1])
            offset_across += size[across] + gap_across
        offset_along += depth + gap_along
    return placed
