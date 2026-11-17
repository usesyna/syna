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

import math
import secrets
import time
from collections.abc import Iterable
from typing import Any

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
