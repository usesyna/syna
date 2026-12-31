"""The texts of Confluence and Jira as the content of a Syna page or of a comment.

Pure functions: nothing here reads the database or the backup. What a text points to (pages,
files, people, issues) is asked to a :class:`Links`, which the writer implements over what it
has imported so far, so the same text converts again once its targets exist.

Words are never lost: what Syna cannot show as it was becomes text in reading order, and each
such case is a :class:`Loss` in :attr:`Converted.lost`. Nothing raises on messy input.

``macros.outcome(name)`` says how a macro is carried without converting anything, and
``macros.macros_in(text)`` which ones a text holds.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, NamedTuple, Protocol

from syna.atlassian_import.model import Text

type Json = dict[str, Any]


@dataclass(frozen=True, slots=True)
class File:
    """An attachment as Syna serves it."""

    # The download path of an attachment: "/api/v1/attachments/<id>/content".
    url: str
    name: str
    media_type: str | None = None


@dataclass(frozen=True, slots=True)
class Person:
    # The account to mention; None when nobody in Syna is this person: the name stays as text.
    user_id: str | None
    name: str


class Unsaid(str):
    """An address :class:`Links` gives for something whose name was never shown to who reads the
    text, such as a draft: a link without words of its own is not to say it. One that has some is
    to go to ``worded``, for those they did read."""

    worded: str

    def __new__(cls, address: str, worded: str) -> "Unsaid":
        found = super().__new__(cls, address)
        found.worded = worded
        return found

    def __getnewargs__(self) -> tuple[str, str]:
        return str(self), self.worded


class Links(Protocol):
    """What a text points to. The writer implements it; None always means "not found"."""

    # The address of the source site, to know its own links in a text.
    base_url: str | None

    # An href of Syna: "/pages/<page id>". A link that shows the title of its page becomes a
    # mention of it, so the id has to be the last segment of the path.
    # ``space_key`` None: the space of the page that is being converted. Title "" is the home
    # page of the space.
    def page(self, space_key: str | None, title: str) -> str | None: ...

    # The same by the id of the source, from "?pageId=" and "/pages/123/" addresses. It may be
    # the id of a comment or of an attachment: None then.
    def content(self, content_id: str) -> str | None: ...

    # ``page_title`` None: of the page (or issue) that is being converted. ``content_id``: of the
    # page with that id of the source instead, from "/download/attachments/123/" addresses.
    def attachment(
        self,
        name: str,
        *,
        space_key: str | None = None,
        page_title: str | None = None,
        content_id: str | None = None,
    ) -> File | None: ...

    # Every file of a page, for the macros that list or show them all (attachments, gallery).
    # ``page_title`` None: of the page that is being converted.
    def files(
        self, *, space_key: str | None = None, page_title: str | None = None
    ) -> Sequence[File]: ...

    # By the key or the username, whichever the text has.
    def person(self, key_or_username: str) -> Person | None: ...

    # An href for a Jira issue: "/pages/<row id>", or its address on the web.
    def issue(self, key: str) -> str | None: ...

    # The whole body of another page, for include and excerpt-include: the converter takes the
    # excerpt out of it. ``excerpt``: which one will be taken, "" the first; None: all the page.
    # The writer answers None when the readers of this page may not all read that one.
    def include(self, space_key: str | None, title: str, excerpt: str | None) -> Text | None: ...

    # The comment thread of an inline marker (``ac:ref`` of ``ac:inline-comment-marker``).
    def thread(self, marker: str) -> str | None: ...

    # The database made for a macro, "<page id>" (its first view) or "<page id>/<view id>".
    # ``kind``: "page-properties-report", "jira", "content-by-label", "task-report"... ``params``
    # are those of the macro, with their names in lower case: ``properties.report_of`` reads
    # those of a report. For "jira", ``jqlquery`` and ``filterid`` are there also when only the
    # address of the macro says them.
    def database(self, kind: str, params: Mapping[str, str]) -> str | None: ...


class Loss(NamedTuple):
    """Something not carried as it was. ``code`` is stable: "macro.missing", "table.nested"..."""

    code: str
    # Names and counts, never the words of the page.
    detail: dict[str, Any]
    severity: Literal["changed", "missing"] = "changed"


class Outgoing(NamedTuple):
    """A link of the text, for the report."""

    # "page", "blog", "content", "attachment", "user", "issue", "space", "anchor", "web"
    kind: str
    # As the source names it: "KEY:Title", "file.png", a key, an address.
    target: str
    # Where it goes now; None when nothing was found and only its words are left.
    href: str | None


@dataclass(slots=True)
class Converted:
    # ``to_page``: a ProseMirror doc for ``document.replace_content``.
    # ``to_comment``: a list of inline nodes (``syna.comments.schemas.CommentNode``).
    content: Any
    lost: list[Loss] = field(default_factory=list)
    links: list[Outgoing] = field(default_factory=list)
    # The inline comment markers that hold words of the text, in order and once each, also when
    # ``Links.thread`` knew none for them: a comment whose marker is not here has lost its
    # passage and goes on the whole page.
    markers: list[str] = field(default_factory=list)
    # Every macro met and how it ended here: (name, "same" | "changed" | "missing"). Those that
    # hid their body (``macros.hides``) are all here, also from where nothing shows them.
    macros: list[tuple[str, str]] = field(default_factory=list)


def to_page(text: Text, links: Links, *, seed: str = "", language: str = "en") -> Converted:
    """The content of a page: ``.content`` is a ProseMirror doc.

    ``seed`` (the id of the page) makes the ids of the blocks: the same text and seed give the
    same document. ``language`` is that of the few words added, such as the notes that name a
    macro with no equal.
    """
    from syna.atlassian_import.text import convert

    return convert.to_page(text, links, seed=seed, language=language)


def to_comment(
    text: Text,
    links: Links,
    *,
    language: str = "en",
    site: str = "",
    look: Callable[[Json], object] | None = None,
) -> Converted:
    """The body of a comment: ``.content`` is a list of inline nodes, empty when the source has
    no words. It can be longer than one comment may be: see :func:`comment_parts`.

    ``site`` is the address of this Syna, without a slash at the end: a comment only takes whole
    addresses, so without it a link to a page or a file of Syna keeps its words alone.
    ``look`` gets the comment as a document of blocks, and may change it, before it becomes
    lines of words."""
    from syna.atlassian_import.text import convert

    return convert.to_comment(text, links, language=language, site=site, look=look)


def comment_parts(nodes: list[Json]) -> list[list[Json]]:
    """The nodes of a comment in bodies that ``comments.schemas.CommentBody`` accepts: one, or
    more when the text is longer than a comment of Syna may be (the writer posts them in a row)."""
    from syna.atlassian_import.text import convert

    return convert.parts(nodes)


__all__ = [
    "Converted",
    "File",
    "Json",
    "Links",
    "Loss",
    "Outgoing",
    "Person",
    "comment_parts",
    "to_comment",
    "to_page",
]
