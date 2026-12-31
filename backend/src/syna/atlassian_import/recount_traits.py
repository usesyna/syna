"""What tells a row from another besides its words: who signed it, the addresses of its links,
its dates to the last digit, its place among the others.

Each function takes a row by the names of its columns, from the database or from the plan of
the import, and gives the same traits for both: whatever somebody changed since comes out as a
trait with another value. A trait is called as its code in the document is, after ``now.``.
"""

import hashlib
import itertools
import json
import re
import uuid
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, datetime
from typing import Any

from syna.atlassian_import.model import Text
from syna.atlassian_import.recount_words import CDATA, COMMENT, pieces, unescaped
from syna.config import get_settings
from syna.pages import document

type Traits = dict[str, Any]


def _even(value: Any) -> Any:
    """The same number however it came: a document of Yjs gives back 3 as 3.0."""
    if isinstance(value, dict):
        return {key: _even(one) for key, one in value.items()}
    if isinstance(value, list | tuple):
        return [_even(one) for one in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def digest(content: Any) -> str:
    """Of a text with all that is in it: order, marks, addresses, who is mentioned."""
    written = json.dumps(_even(content), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(written.encode("utf-8", "surrogatepass")).hexdigest()


def read(state: bytes | None) -> tuple[str, Any]:
    """The words of a page and the whole of it, from what people open."""
    return document.derive(document.load(state)) if state else ("", None)


def _exactly(at: datetime | None) -> str | None:
    return at.astimezone(UTC).isoformat() if at is not None else None


def _who(*ids: Any, names: Any = None) -> list[str]:
    said = [str(id) if id is not None else "" for id in ids]
    return [*said, digest(names) if names else ""]


def page(row: Mapping[str, Any], content: Any) -> Traits:
    return {
        "content": digest(content),
        "at": _exactly(row["created_at"]),
        "changed": [row["version"], _exactly(row["updated_at"])],
        "author": _who(
            row["created_by_id"],
            row["content_author_id"],
            row["updated_by_id"],
            names=row["origin"],
        ),
        # When it was locked is a matter of the import.
        "locked": bool(row.get("locked", row.get("locked_at"))),
    }


def listing(id: Any, title: str, properties: Any, rows: Iterable[Any], shown: Iterable[Any]) -> str:
    """Of a list of pages inside a page: its columns, its rows in order and its views."""
    return digest([str(id), title, properties, [[str(a), *b] for a, *b in rows], list(shown)])


def version(row: Mapping[str, Any], content: Any) -> Traits:
    return {
        "content": digest(content),
        "at": _exactly(row["created_at"]),
        "author": _who(row["created_by_id"], row["content_author_id"], names=row["origin"]),
        "note": row["label"],
        "number": row["page_version"],
        "of": str(row["page_id"]),
    }


def comment(row: Mapping[str, Any], thread: Mapping[str, Any]) -> Traits:
    """``thread``: the discussion it is in."""
    return {
        "content": digest(row["body"]),
        "at": _exactly(row["created_at"]),
        "changed": _exactly(row["edited_at"]),
        "author": _who(row["author_id"], names=row["origin"]),
        "of": str(thread["target_id"]),
        "thread": [str(row["thread_id"]), thread["anchored"], thread["quote"]],
        "resolved": _exactly(thread["resolved_at"]),
    }


def file(row: Mapping[str, Any], origin: Any, page_id: Any) -> Traits:
    """``origin`` and ``page_id``: those of its ``ImportAsset``."""
    return {
        "name": row["file_name"],
        "type": row["content_type"],
        "at": _exactly(row["created_at"]),
        "author": _who(row["created_by_id"], names=origin),
        "of": str(page_id),
    }


def change(row: Mapping[str, Any]) -> Traits:
    return {
        "content": digest(row["items"]),
        "at": _exactly(row["changed_at"]),
        "author": _who(row["author_id"], names=row["author_name"]),
        "of": str(row["row_id"]),
    }


def together(parts: Iterable[Traits]) -> Traits:
    """Those of a comment that is in several."""
    several = list(parts)
    if len(several) == 1:
        return several[0]
    return {name: [one[name] for one in several] for name in several[0]}


# --- What is of others ------------------------------------------------------

# What a text can say another page or a person with, or have the words of another page with.
_OTHERS = {
    "storage": re.compile(r"<(?:ri|ac):|<a\b|\b[A-Z][A-Z0-9_]++-\d", re.A),
    "wiki": re.compile(r"[\[{!]|://|\b[A-Z][A-Z0-9_]++-\d", re.A),
}


def shows_others(text: Text | None) -> bool:
    """Whether something in a text may be the title, the name or the words of something else, which
    can change without it."""
    if text is None:
        return False
    return _OTHERS["wiki" if text.format == "wiki" else "storage"].search(text.text) is not None


# --- Addresses --------------------------------------------------------------

_ANCHOR = re.compile(r"<a\b", re.I)
_HREF = re.compile(r"""[^>]*?\bhref\s*+=\s*+(?:"([^"]*+)"|'([^']*+)')""", re.I)
_OUTSIDE = ("http://", "https://", "mailto:")


def addresses_of(text: Text | None, site: str | None) -> list[str]:
    """Where the links of a text of the source go, in order. Only those out of the site: the
    others are pages and issues, which are somewhere else here. Of the markup of old, which has
    many ways to write one, nothing is said."""
    if text is None or text.format not in ("storage", "html"):
        return []
    own = (site or "").rstrip("/")
    return [
        one
        for one in _addresses(text.text)
        if one.lower().startswith(_OUTSIDE) and not (own and _in(one, own))
    ]


def _as_written(piece: str | tuple[str, str] | re.Match[str]) -> str:
    match piece:
        case (opening, inside):
            return " " if opening in (CDATA, COMMENT) else f"{opening}{inside}>"
        case str():
            return piece
        case _:
            return piece[0]


def _addresses(source: str) -> Iterator[str]:
    """Those of its links, also of one whose tag is not written as it should be. No further than
    where the next one begins: nothing is gone through twice."""
    seen = "".join(_as_written(one) for one in pieces(source))
    starts = [found.end() for found in _ANCHOR.finditer(seen)]
    for start, end in itertools.pairwise([*starts, len(seen)]):
        if found := _HREF.match(seen, start, end):
            yield unescaped(found[1] or found[2] or "").strip()


def _in(address: str, site: str) -> bool:
    rest = address.partition("://")[2].lower()
    own = site.partition("://")[2].lower()
    return rest == own or rest.startswith((f"{own}/", f"{own}?", f"{own}#"))


def addresses_in(content: Any) -> Iterator[str]:
    """Where the links of a page here go."""
    waiting: list[Any] = [content]
    while waiting:
        node = waiting.pop()
        if isinstance(node, list):
            waiting += reversed(node)
        elif isinstance(node, dict):
            for mark in node.get("marks") or ():
                if mark.get("type") == "link":
                    yield str((mark.get("attrs") or {}).get("href") or "")
            for name in ("url", "href"):
                if isinstance(address := (node.get("attrs") or {}).get(name), str):
                    yield address
            waiting += reversed(node.get("content") or ())


def files_in(content: Any) -> set[uuid.UUID]:
    """The files of the workspace that a text or a comment shows or opens. One of a server
    elsewhere is not, whatever its address looks like."""
    own = get_settings().public_base_url.rstrip("/")
    found = (document.ATTACHMENT_URL.match(one.removeprefix(own)) for one in addresses_in(content))
    return uuids(one[1] for one in found if one)


def uuids(values: Iterable[Any]) -> set[uuid.UUID]:
    found = set()
    for value in values:
        try:
            found.add(uuid.UUID(str(value)))
        except ValueError:
            continue
    return found


def lost_addresses(source: Iterable[str], now: Iterable[str]) -> int:
    """How many links of the source go nowhere to be found here. An address is the same with
    or without what a browser puts in by itself."""
    here = {_plain(one) for one in now}
    return sum(_plain(one) not in here for one in source)


def _plain(address: str) -> str:
    return re.sub(r"%[0-9a-f]{2}", lambda found: found[0].upper(), address, flags=re.I).rstrip("/")


__all__ = [
    "Traits",
    "addresses_in",
    "addresses_of",
    "change",
    "comment",
    "digest",
    "file",
    "files_in",
    "lost_addresses",
    "page",
    "read",
    "together",
    "uuids",
    "version",
]
