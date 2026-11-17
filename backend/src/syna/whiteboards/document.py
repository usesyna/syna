"""The Yjs document of a whiteboard and what the server derives from it.

Layout
------
The frontend binds Excalidraw to two root types of the Yjs document:

``ydoc.getMap("elements")``
    One entry per Excalidraw element, keyed by the element id. Each value is a
    ``Y.Map`` with two keys:

    * ``el``: the element as a plain JSON object (``{id, type, x, y, ...}``),
      written as one value, so concurrent edits of the same element keep the
      last one. A deleted element stays with ``isDeleted: true`` (as Excalidraw
      does), so that clients converge on the deletion.
    * ``pos``: a string that orders the elements from back to front. It is a
      fractional index (the ``fractional-indexing`` library, keys like ``a0``,
      ``a1``, ``a0V``): a client that moves an element makes a key between its
      new neighbours and writes only that element. Equal keys are ordered by
      element id.

``ydoc.getMap("files")``
    One entry per image, keyed by the Excalidraw ``fileId`` an image element
    points to. The value is a plain JSON reference to a stored attachment, never
    the image itself::

        {"attachmentId": "<uuid>", "mimeType": "image/png", "created": 1731800000000}

    The image is uploaded with ``POST /whiteboards/{id}/images`` (which answers
    with this reference) and read with ``GET /attachments/{attachmentId}/content``.
    A data URL has no place in the document: the room refuses updates over
    ``SYNA_REALTIME_MAX_UPDATE_BYTES`` and a document over
    ``SYNA_REALTIME_MAX_DOCUMENT_BYTES``, closing the connection with ``4413``.

What the server derives (never taken from a client)
---------------------------------------------------
Every time the document is stored, the server computes:

* the **scene**: ``{"elements": [...], "files": {...}}``, the elements that are
  not deleted in z-order (back to front) and the references of the images some
  of them point to. It is what ``GET /whiteboards/{id}/scene`` returns and what
  ``PUT`` replaces;
* the **text**: the text of the text elements (also the labels of shapes, which
  Excalidraw stores as text elements bound to their container) and the names of
  frames, one line each, top to bottom then left to right. It feeds the memory
  mirror, hence search.

An entry that does not have this shape (a client wrote something else) is
skipped, never an error: the state is still stored and synchronized.
"""

import math
from typing import Any

from pycrdt import Doc, Map

from syna.pages.document import load

__all__ = ["load"]

ELEMENTS = "elements"
FILES = "files"

# The text mirrored into the memory stops here.
MAX_TEXT_CHARS = 200_000

type Json = dict[str, Any]

_FRAME_TYPES = frozenset({"frame", "magicframe"})
_FRACTIONAL_DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _plain(value: Any) -> Any:
    """A value of the document as plain Python, whether stored as JSON or as a nested type."""
    return value.to_py() if hasattr(value, "to_py") else value


def _clean(value: Any) -> Any:
    """Make a value from the document storable as PostgreSQL text and JSON.

    A document is written by clients: it may hold NUL characters, NaN or bytes.
    """
    if isinstance(value, str):
        return value.replace("\x00", "")
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return int(value) if value.is_integer() else value
    if isinstance(value, dict):
        return {str(_clean(key)): _clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return None


# --- Reading ----------------------------------------------------------------


def _elements(doc: Doc) -> list[Json]:
    """The elements of the document in z-order, deleted ones included."""
    entries: list[tuple[str, str, Json]] = []
    for key, entry in doc.get(ELEMENTS, type=Map).items():
        entry = _plain(entry)
        element = entry.get("el") if isinstance(entry, dict) else None
        if isinstance(element, dict):
            position = entry.get("pos")
            entries.append((position if isinstance(position, str) else "", str(key), element))
    entries.sort(key=lambda entry: entry[:2])
    return [_clean(element) for _, _, element in entries]


def _files(doc: Doc) -> dict[str, Json]:
    files = {}
    for key, value in doc.get(FILES, type=Map).items():
        value = _plain(value)
        if isinstance(value, dict) and isinstance(value.get("attachmentId"), str):
            files[str(key)] = _clean(value)
    return files


def scene(doc: Doc) -> Json:
    """The scene: live elements back to front, and the files they use."""
    elements = [element for element in _elements(doc) if not element.get("isDeleted")]
    used = {element.get("fileId") for element in elements}
    files = {key: value for key, value in _files(doc).items() if key in used}
    return {"elements": elements, "files": files}


def text_of(elements: list[Json]) -> str:
    """The text of text elements and frame names, one line each, top to bottom."""
    found: list[tuple[float, float, str]] = []
    for element in elements:
        kind = element.get("type")
        text = element.get("text") if kind == "text" else element.get("name")
        if (kind == "text" or kind in _FRAME_TYPES) and isinstance(text, str) and text.strip():
            found.append((_number(element.get("y")), _number(element.get("x")), text.strip()))
    found.sort(key=lambda entry: entry[:2])
    return "\n".join(text for _, _, text in found)[:MAX_TEXT_CHARS]


def _number(value: Any) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


def derive(doc: Doc) -> tuple[str, Json]:
    """The plain text and the scene of the document, for search and for clients without realtime."""
    snapshot = scene(doc)
    return text_of(snapshot["elements"]), snapshot


# --- Writing ----------------------------------------------------------------


def fractional_keys(count: int) -> list[str]:
    """``count`` increasing fractional indexes, the first ones a client would generate.

    ``a0``, ``a1`` ... ``az``, ``b00`` ... : valid keys for ``fractional-indexing``, so
    a client can insert between any two of them.
    """
    keys = []
    key = "a0"
    for _ in range(count):
        keys.append(key)
        key = _increment(key)
    return keys


def _increment(key: str) -> str:
    """The integer key after ``key`` (``a0`` -> ``a1``, ``az`` -> ``b00``)."""
    head, digits = key[0], list(key[1:])
    position = len(digits) - 1
    while position >= 0:
        index = _FRACTIONAL_DIGITS.index(digits[position]) + 1
        if index < len(_FRACTIONAL_DIGITS):
            digits[position] = _FRACTIONAL_DIGITS[index]
            return head + "".join(digits)
        digits[position] = _FRACTIONAL_DIGITS[0]
        position -= 1
    if head == "z":
        raise ValueError("Too many elements")
    # A longer integer part: ``az`` -> ``b00``, ``bzz`` -> ``c000``.
    return chr(ord(head) + 1) + "".join(digits) + _FRACTIONAL_DIGITS[0]


def replace_scene(doc: Doc, elements: list[Json], files: dict[str, Json]) -> None:
    """Make the document equal to a scene, as one change connected clients receive."""
    with doc.transaction():
        element_map = doc.get(ELEMENTS, type=Map)
        for key in list(element_map.keys()):
            del element_map[key]
        for element, position in zip(elements, fractional_keys(len(elements)), strict=True):
            element_map[str(element["id"])] = Map({"el": element, "pos": position})
        file_map = doc.get(FILES, type=Map)
        for key in list(file_map.keys()):
            del file_map[key]
        for file_id, reference in files.items():
            file_map[file_id] = reference
