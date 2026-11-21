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
* the **cards** (:func:`cards`): the pages, databases and whiteboards the scene
  shows, kept in ``whiteboard_references``.

Cards
-----
A card is an Excalidraw ``embeddable`` element that stands for a page, a
database or another whiteboard. It carries the target's kind and id and the
app's own path to it, never its title or text: the scene is one document read by
people with different rights, and each of them sees the target as they may
(``GET /whiteboards/{id}/cards``)::

    {"type": "embeddable", "link": "/pages/<id>",
     "customData": {"syna": {"kind": "page", "id": "<id>"}}, ...}

``kind`` is ``page`` or ``database`` (link ``/pages/<id>``) or ``whiteboard``
(link ``/whiteboards/<id>``). Any other embeddable, an external address above
all, is not a card: the server reads nothing from it and fetches nothing.

An entry that does not have this shape (a client wrote something else) is
skipped, never an error: the state is still stored and synchronized. A value
nested deeper than `MAX_DEPTH` is left out of the scene.

A scene replaced over HTTP is checked first (:func:`element_problem`): the
fields the server reads have their type, card metadata has the form above, and
every value is one a document and PostgreSQL can hold.
"""

import contextlib
import hashlib
import json
import math
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from pycrdt import Doc, Map

from syna.pages.document import load

__all__ = ["load"]

ELEMENTS = "elements"
FILES = "files"

# The text mirrored into the memory stops here.
MAX_TEXT_CHARS = 200_000
# How deeply values may nest inside an element.
MAX_DEPTH = 32

type Json = dict[str, Any]

_FRAME_TYPES = frozenset({"frame", "magicframe"})
# Fields of an element the server reads: strings (or null), and numbers.
_STRING_FIELDS = ("id", "type", "fileId", "text", "name", "index")
_NUMBER_FIELDS = ("x", "y", "width", "height", "angle")
# The integers a document can hold.
_INTEGERS = range(-(2**63), 2**63)
_FRACTIONAL_DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _plain(value: Any) -> Any:
    """A value of the document as plain Python, whether stored as JSON or as a nested type."""
    return value.to_py() if hasattr(value, "to_py") else value


def _clean(value: Any, depth: int = 0) -> Any:
    """Make a value from the document storable as PostgreSQL text and JSON.

    A document is written by clients: it may hold NUL characters, NaN, bytes or
    values nested without end.
    """
    if depth > MAX_DEPTH:
        return None
    if isinstance(value, str):
        return value.replace("\x00", "")
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return int(value) if value.is_integer() else value
    if isinstance(value, dict):
        return {str(_clean(key)): _clean(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean(item, depth + 1) for item in value]
    return None


def _storable(value: Any, depth: int = 0) -> bool:
    """Whether a value from a client can go into the document and be stored as it is."""
    if depth > MAX_DEPTH:
        return False
    if value is None or isinstance(value, bool):
        return True
    if isinstance(value, int):
        return value in _INTEGERS
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, str):
        try:
            value.encode()
        except UnicodeEncodeError:
            return False
        return True
    if isinstance(value, list):
        return all(_storable(item, depth + 1) for item in value)
    if isinstance(value, dict):
        return all(_storable(key) and _storable(item, depth + 1) for key, item in value.items())
    return False


def storable(value: Any) -> bool:
    """Whether a value (a reference to an image, say) can go into the document as it is."""
    return _storable(value)


def element_problem(element: Json) -> tuple[str, str] | None:
    """The field that makes an element of a scene unusable and why; None when it is fine."""
    for field in _STRING_FIELDS:
        if element.get(field) is not None and not isinstance(element[field], str):
            return field, "must be a string"
    for field in _NUMBER_FIELDS:
        if field in element and not (
            isinstance(element[field], int | float)
            and not isinstance(element[field], bool)
            and _storable(element[field])
        ):
            return field, "must be a finite number"
    for field, value in element.items():
        if not _storable(field) or not _storable(value, 1):
            return field, f"holds values nested deeper than {MAX_DEPTH} or that JSON cannot hold"
    if _card_metadata_problem(element.get("customData")):
        return "customData", "the card needs a kind among page, database, whiteboard and an id"
    return None


def _card_metadata_problem(data: Any) -> bool:
    """Whether ``customData.syna`` (the app's card metadata) is there without the card's form."""
    if not isinstance(data, dict) or "syna" not in data:
        return False
    syna = data["syna"]
    if not isinstance(syna, dict):
        return True
    kind, raw = syna.get("kind"), syna.get("id")
    if not isinstance(kind, str) or kind not in CARD_PATHS or not isinstance(raw, str):
        return True
    try:
        uuid.UUID(raw)
    except ValueError:
        return True
    return False


# --- Reading ----------------------------------------------------------------


def _entries(doc: Doc, name: str) -> list[tuple[str, Any]]:
    """The entries of a root map as plain Python; none when a client made it something else."""
    try:
        items = list(doc.get(name, type=Map).items())
    except Exception:
        return []
    entries = []
    for key, value in items:
        try:
            entries.append((str(key), _plain(value)))
        except Exception:
            # Skipped like any entry of the wrong shape: the others still count.
            continue
    return entries


def _elements(doc: Doc) -> list[Json]:
    """The elements of the document in z-order, deleted ones included."""
    entries: list[tuple[str, str, Json]] = []
    for key, entry in _entries(doc, ELEMENTS):
        element = entry.get("el") if isinstance(entry, dict) else None
        if isinstance(element, dict):
            position = entry.get("pos")
            entries.append((position if isinstance(position, str) else "", key, _clean(element)))
    entries.sort(key=lambda entry: entry[:2])
    return [element for _, _, element in entries]


def file_references(doc: Doc) -> dict[str, Json]:
    files = {}
    for key, value in _entries(doc, FILES):
        if isinstance(value, dict) and isinstance(value.get("attachmentId"), str):
            files[key] = _clean(value)
    return files


def remove_file_references(doc: Doc, keys: Collection[str]) -> None:
    with doc.transaction():
        files = doc.get(FILES, type=Map)
        for key in keys:
            del files[key]


def scene(doc: Doc) -> Json:
    """The scene: live elements back to front, and the files they use."""
    elements = [element for element in _elements(doc) if not element.get("isDeleted")]
    used = {file_id for element in elements if isinstance(file_id := element.get("fileId"), str)}
    files = {key: value for key, value in file_references(doc).items() if key in used}
    return {"elements": elements, "files": files}


def scene_hash(snapshot: Json | None) -> str:
    """Identify the stored elements and attachment references, independently of the version."""
    data = json.dumps(snapshot or {"elements": [], "files": {}}, sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def text_of(elements: list[Json]) -> str:
    """The text of text elements and frame names, one line each, top to bottom."""
    found: list[tuple[float, float, str]] = []
    for element in elements:
        kind = element.get("type")
        if not isinstance(kind, str):
            continue
        text = element.get("text") if kind == "text" else element.get("name")
        if (kind == "text" or kind in _FRAME_TYPES) and isinstance(text, str) and text.strip():
            found.append((_number(element.get("y")), _number(element.get("x")), text.strip()))
    found.sort(key=lambda entry: entry[:2])
    return "\n".join(text for _, _, text in found)[:MAX_TEXT_CHARS]


@dataclass(frozen=True, slots=True)
class Card:
    """What a card on a whiteboard stands for, as written in the scene."""

    kind: str
    id: uuid.UUID


# The kinds of card and the app's own path to each, without workspace or project:
# a slug in the scene would tell every reader of the board where the target lives.
CARD_PATHS = {"page": "/pages/", "database": "/pages/", "whiteboard": "/whiteboards/"}


def card_of(element: Json) -> Card | None:
    """The target of an element when it is a card, else None."""
    if element.get("type") != "embeddable" or element.get("isDeleted"):
        return None
    data = element.get("customData")
    syna = data.get("syna") if isinstance(data, dict) else None
    if not isinstance(syna, dict):
        return None
    kind, raw, link = syna.get("kind"), syna.get("id"), element.get("link")
    # Types first: a client may have written anything, unhashable values included.
    if not isinstance(kind, str) or not isinstance(raw, str) or not isinstance(link, str):
        return None
    if kind not in CARD_PATHS:
        return None
    try:
        target = uuid.UUID(raw)
    except ValueError:
        return None
    if link.strip() != f"{CARD_PATHS[kind]}{target}":
        return None
    return Card(kind, target)


def cards(elements: list[Json]) -> list[Card]:
    """The cards of a scene in z-order, each target once (the kind of its first card)."""
    found: dict[uuid.UUID, Card] = {}
    for element in elements:
        card = card_of(element) if isinstance(element, dict) else None
        if card is not None and card.id not in found:
            found[card.id] = card
    return list(found.values())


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


def key_after(key: str | None) -> str:
    """A fractional index above ``key``: the next integer key, as ``fractional-indexing``
    makes one after the last element (``a5V`` -> ``a6``).

    A key written by a client that is not an integer key of that library gets a
    character appended instead, as the frontend does.
    """
    if not key or key < "a0":
        return "a0"
    head = key[0]
    if "a" <= head <= "z":
        integer = key[: ord(head) - ord("a") + 2]
        if len(integer) > 1 and all(digit in _FRACTIONAL_DIGITS for digit in integer[1:]):
            with contextlib.suppress(ValueError):
                return _increment(integer)
    return f"{key}V"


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
