"""What each page of a wiki becomes here, worked out from the backup alone.

Pure over a backup and a :class:`Context`, the little it needs to know of the workspace: no
database. The writer calls :func:`plan` in other processes and writes what comes back; the
analysis calls it with an invented context and says what would happen.

Every element of a page gets its outcome here: the page, its versions, comments, files, labels,
links, macros and restrictions.
"""

import functools
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from syna.atlassian_import import access
from syna.atlassian_import.access import EVERYONE, VIEW_SPACE, Kept, PlaceAccess, Readers
from syna.atlassian_import.confluence.backup import Aside
from syna.atlassian_import.confluence.reports import (
    Labelled,
    ReportPlan,
    plan_report,
    source_of,
    without_names,
)
from syna.atlassian_import.ids import object_id
from syna.atlassian_import.model import (
    Attachment,
    ConfluenceBackup,
    Content,
    Holder,
    HolderKind,
    PageComment,
    PageTemplate,
    Space,
    Text,
)
from syna.atlassian_import.people import People, barred, entrance_of, status_assumed
from syna.atlassian_import.rows import (
    MAX_NAME,
    MAX_TITLE,
    FilePlan,
    Outcome,
    attachment_source,
    attachment_url,
    counted,
    folded,
    mentioned,
    refused,
    stored,
    with_blocks,
)
from syna.atlassian_import.text import (
    Converted,
    File,
    Json,
    Person,
    Unsaid,
    comment_parts,
    to_comment,
    to_page,
)
from syna.atlassian_import.text.blocks import Ids, container, content_node, media_node, text_node
from syna.atlassian_import.text.macros import hides
from syna.config import get_settings

MAX_LABEL = 120
MAX_QUOTE = 1000

# A link to a page or a file that shows its name to who may open it, and to the others only the
# words after it: that there is one.
HIDDEN = "link.hidden_from_some"
# Of a list of pages: those that not every reader of the page it is in may read.
UNREAD = "report.pages_left_out"
# And those after the longest list there is here.
CUT = "report.too_long"
_WORDS = {
    "en": {
        "files": "Attachments",
        "earlier": "Earlier versions",
        "labels": "Labels",
        "blog": "Blog",
        "templates": "Templates",
        "hidden": "(a page not everybody here can open)",
        "hidden_file": "(a file not everybody here can open)",
    },
    "it": {
        "files": "Allegati",
        "earlier": "Versioni precedenti",
        "labels": "Etichette",
        "blog": "Blog",
        "templates": "Modelli",
        "hidden": "(una pagina che non tutti qui possono aprire)",
        "hidden_file": "(un file che non tutti qui possono aprire)",
    },
}


@dataclass(frozen=True, slots=True)
class Context:
    """What of the workspace decides how the backup is written. It can be pickled."""

    workspace_id: uuid.UUID
    site: str
    # The level of each space that is brought in, by its id.
    levels: Mapping[str, int]
    # The accounts by address, and who the admin said wrote as each person: :class:`People`.
    by_address: Mapping[str, uuid.UUID] = field(default_factory=dict)
    authors: Mapping[str, uuid.UUID] = field(default_factory=dict)
    max_file_bytes: int = 1024 * 2**20
    language: str = "en"
    # The spaces the admin opens to the whole workspace, when everybody read them there. Where
    # the backup does not tell who did, it says that too.
    opened: frozenset[str] = frozenset()
    # The spaces an earlier import brought in: their pages have the ids they would have now.
    earlier: frozenset[str] = frozenset()
    # The groups the backup only names, with the members the admin said they are, by address.
    groups: Mapping[str, Mapping[str, uuid.UUID]] = field(default_factory=dict)
    # That who the backup names could still log in, said by the admin where it does not.
    people_active: bool = False
    # The issues of the Jira of the same company that are here, by key.
    issues: Mapping[str, uuid.UUID] = field(default_factory=dict)
    # The address of this Syna: the links of a comment are whole addresses.
    here: str = field(default_factory=lambda: get_settings().public_base_url.rstrip("/"))

    def id_of(self, kind: str, source_id: str) -> uuid.UUID:
        return object_id(self.workspace_id, self.site, kind, source_id)


# --- The wiki ---------------------------------------------------------------

# How many characters of other pages a text may always take in, how many all the texts may when
# they are few, and how many times what the whole backup says when they are many. Else a page of
# a few words that takes in a long one, many times over, is an import without end.
INCLUDED_ANYWAY = 50_000
INCLUDED_BY_ALL = 200_000_000
INCLUDED_TIMES = 50


class Wiki:
    """The backup and what of it is asked again and again."""

    def __init__(self, backup: ConfluenceBackup, context: Context) -> None:
        self.backup = backup
        self.context = context
        # Whether nobody said who could still log in: none of those it names comes in.
        self.unsaid = not context.people_active and status_assumed(backup)
        self.people = People(
            backup.people(),
            backup.groups(),
            context.by_address,
            context.authors,
            context.groups,
            entrance_of(backup),
            barred=barred(backup),
            unsaid=self.unsaid,
        )
        self.spaces: dict[str, Space] = {space.id: space for space in backup.spaces()}
        self._by_key = {space.key.casefold(): space for space in self.spaces.values()}
        self._anonymous = access.without_account(backup.site_grants())
        self._access: dict[str, PlaceAccess] = {}
        self._readers: dict[str, Readers] = {}
        self._titles: dict[str, dict[str, str]] = {}
        self._former: dict[str, dict[str, list[str]]] = {}
        self._asides: dict[tuple[str, str], list[str]] | None = None
        self._labelled: Labelled | None = None

    def access(self, space_id: str) -> PlaceAccess:
        """Who does what in a space, as the backup tells it."""
        found = self._access.get(space_id)
        if found is None:
            found = self._told(space_id)
            if self.chosen(space_id):
                found = PlaceAccess(EVERYONE, found.editors, found.admins, told=False)
            self._access[space_id] = found
        return found

    @functools.cached_property
    def room(self) -> int:
        """How many characters of other pages one text may take in: the same share for each, and
        not what others left of it. What a page says may not hang on which came first, nor on
        where an import was stopped. It reads all there is: asked only of a text that takes in
        more than :data:`INCLUDED_ANYWAY`."""
        letters = texts = 0
        for space_id in self.spaces:
            for page in self.backup.contents(space_id):
                for id in (page.id, *(one.id for one in self.backup.versions(page.id))):
                    body = self.backup.body(id)
                    letters += len(body.text) if body is not None else 0
                    texts += 1
        by_all = max(INCLUDED_BY_ALL, INCLUDED_TIMES * letters)
        return max(INCLUDED_ANYWAY, by_all // max(texts, 1))

    def _told(self, space_id: str) -> PlaceAccess:
        return access.of_space(self.spaces[space_id], self.people.groups, anonymous=self._anonymous)

    def untold(self, space_id: str) -> bool:
        """Whether who read a space cannot be told from the backup, as in the export of one
        space: it names only groups without saying who is in them, who comes without an account,
        and not whether the site let them in, or people who may have left."""
        holders = [
            grant.holder for grant in self.spaces[space_id].grants if grant.permission == VIEW_SPACE
        ]
        # A group the admin said by hand tells who read it, be it nobody.
        if any(
            one.kind is HolderKind.GROUP and one.value in self.context.groups for one in holders
        ):
            return False
        told = self._told(space_id).viewers
        if told.everyone or (told and not self.unsaid):
            return False
        if self.unsaid:
            return bool(holders)
        return any(
            holder.kind is HolderKind.GROUP and holder.value not in self.people.groups
            for holder in holders
        ) or (
            self.backup.scope == "space"
            and any(holder.kind is HolderKind.ANONYMOUS for holder in holders)
        )

    def chosen(self, space_id: str) -> bool:
        """Whether the admin said that such a space was for everybody."""
        return space_id in self.context.opened and self.untold(space_id)

    def readers(self, content: Content) -> Readers:
        """Who reads a page: the readers of its space, narrowed by each restriction from the
        top of the tree down to it. A draft was for who wrote it alone; what is in the trash is
        for who could open it if it were not."""
        found = self._readers.get(content.id)
        if found is not None:
            return found
        if isinstance(content, Aside):
            if content.draft:
                return Readers(frozenset([content.by] if content.by else ()))
            if content.space_id not in self.spaces:
                return access.NOBODY
        chain, seen = [content], {content.id}
        above = None
        while (parent_id := chain[-1].parent_id) is not None and parent_id not in seen:
            above = self._readers.get(parent_id)
            if above is not None:
                break
            parent = self.anything(parent_id)
            if parent is None:
                if isinstance(content, Aside):
                    # It may have been for some, and nothing says for whom.
                    above = access.NOBODY
                break
            chain.append(parent)
            seen.add(parent_id)
        readers = above if above is not None else self.access(content.space_id).viewers
        for one in reversed(chain):
            readers = access.of_page(one, readers, self.people.groups)
            self._readers[one.id] = readers
        return readers

    def opens(self, content: Content) -> bool:
        """Whether everybody of the workspace reads a page here, be they in the source or not:
        everybody did there, and the admin opened its space (``places.is_open``)."""
        return content.space_id in self.context.opened and self.readers(content).everyone

    def anybody(self, readers: Readers, space_id: str) -> bool:
        """Whether somebody of them has an account here, or could be known by their address the
        day they have one. A page of nobody would stay where nobody can open or delete it."""
        if readers.everyone:
            # Those it names, or everybody here when the admin opened the space.
            return not self.unsaid or space_id in self.context.opened or bool(self.people.entering)
        return any(self.people.address(key) is not None for key in readers.keys)

    def comes(self, content: Content | None) -> bool:
        """Whether this page is brought in by this run."""
        return (
            content is not None
            and not isinstance(content, Aside)
            and content.space_id in self.context.levels
            and self.anybody(self.readers(content), content.space_id)
        )

    def kept(self, content: Content) -> Kept:
        """The readers of a page, with the names of its restrictions and of those above it."""
        readers = self.readers(content)
        if readers == self.access(content.space_id).viewers:
            return self.kept_space(content.space_id)
        holders, at, seen = [], content, set()
        while at is not None and at.id not in seen:
            seen.add(at.id)
            for restriction in at.restrictions:
                if restriction.mode == "view":
                    holders += restriction.holders
            at = self.backup.content(at.parent_id) if at.parent_id else None
        return Kept(readers, *self._names(holders), owners=(content.by, content.changed_by))

    def kept_space(self, space_id: str) -> Kept:
        """The readers of a whole space, with their names."""
        grants = self.spaces[space_id].grants
        holders = [grant.holder for grant in grants if grant.permission == VIEW_SPACE]
        return Kept(self.access(space_id).viewers, *self._names(holders))

    def viewers(self, space_id: str) -> dict[str, Any]:
        """Who the backup says that reads a space, for :func:`service.survey`."""
        found: dict[str, list[str]] = {"people": [], "groups": []}
        for grant in self.spaces[space_id].grants:
            if grant.permission == VIEW_SPACE and grant.holder.value:
                if grant.holder.kind is HolderKind.USER:
                    found["people"].append(grant.holder.value)
                elif grant.holder.kind is HolderKind.GROUP:
                    found["groups"].append(grant.holder.value)
        return {
            "everyone": self.access(space_id).viewers.everyone,
            "untold": self.untold(space_id),
            **found,
        }

    def _names(self, holders: Iterable[Holder]) -> tuple[tuple[str, ...], tuple[str, ...]]:
        people: dict[str, None] = {}
        groups: dict[str, None] = {}
        for holder in holders:
            if holder.kind is HolderKind.GROUP and holder.value:
                groups[holder.value] = None
            elif holder.kind is HolderKind.USER and holder.value:
                person = self.people.person(holder.value)
                people[person.name if person else holder.value] = None
        return tuple(people), tuple(groups)

    def locked(self, content: Content) -> bool:
        """Whether some who write in the space may not write in this page. Who writes and who
        only reads is said of a whole project here: the page is locked, for all."""
        kept = access.restricted_to(content, "edit", self.people.groups)
        if kept is None:
            return False
        return not (self.access(content.space_id).editors & self.readers(content)) <= kept

    def space_of(self, key: str) -> Space | None:
        return self._by_key.get(key.casefold())

    def labelled(self) -> Labelled:
        if self._labelled is None:
            self._labelled = Labelled(self)
        return self._labelled

    def titled(self, space: Space, title: str) -> str | None:
        """The page of a space with this title; the newest post when only posts have it."""
        titles = self._titles.get(space.id)
        if titles is None:
            titles, posts = {}, {}
            for content in self.backup.contents(space.id):
                (titles if content.kind == "page" else posts)[content.title.casefold()] = content.id
            titles = self._titles[space.id] = posts | titles
        return titles.get(title.casefold())

    def once_titled(self, space: Space, title: str) -> Iterator[Content]:
        """The pages of a space that had this title before the one they have."""
        titles = self._former.get(space.id)
        if titles is None:
            titles = self._former[space.id] = {}
            for content in self.backup.contents(space.id):
                for version in self.backup.versions(content.id):
                    found = titles.setdefault(version.title.casefold(), [])
                    if content.id not in found:
                        found.append(content.id)
        for content_id in titles.get(title.casefold(), ()):
            content = self.backup.content(content_id)
            if content is not None:
                yield content

    def anything(self, content_id: str) -> Content | None:
        """A page, be it a draft or in the trash (:class:`Aside`)."""
        return self.backup.content(content_id) or self.backup.aside(content_id)

    def aside(self, space: Space | None, title: str) -> Iterator[Aside]:
        """What does not come and has this title, or had it: of this space, or of one the backup
        does not have."""
        if self._asides is None:
            self._asides = {}
            for space_id, named, content_id in self.backup.asides():
                found = self._asides.setdefault((space_id, named.casefold()), [])
                if content_id not in found:
                    found.append(content_id)
        for space_id in ("",) if space is None else (space.id, ""):
            for content_id in self._asides.get((space_id, title.casefold()), ()):
                content = self.backup.aside(content_id)
                if content is not None:
                    yield content

    def href(self, content: Content | None) -> str | None:
        if content is None or isinstance(content, Aside):
            return None
        if self.comes(content) or content.space_id in self.context.earlier:
            return f"/pages/{self.context.id_of('page', content.id)}"
        return None


class Links:
    """What the texts of one page point to (``text.Links``)."""

    def __init__(self, wiki: Wiki, content: Content, threads: Mapping[str, str]) -> None:
        self.base_url = wiki.backup.base_url
        self._wiki = wiki
        self._content = content
        self._threads = threads
        self._files: dict[str, dict[str, File]] = {}
        # What it points to on a page that not everybody who reads this one reads, by its
        # address here, with the names it may be shown by: they are no words of this page.
        self.hidden: dict[str, set[str]] = {}
        # Those of them that do not come: there is nothing to go to.
        self.absent: set[str] = set()
        # The reports of the page as it is now, by where they come from. While it is None no
        # text gets one; once ``closed``, one of an earlier version only when it is the same.
        self.reports: dict[str, ReportPlan] | None = None
        self.closed = False
        self._included = 0

    def _href(self, other: Content | None, *asked: str) -> str | None:
        """Where a page is here. ``asked``: how the text names it."""
        if other is None:
            return None
        if self._may_be_named(other):
            return self._wiki.href(other)
        # An address also when it does not come, or the text would show how it names it.
        href = f"/pages/{self._wiki.context.id_of('page', other.id)}"
        self._hide(href, self._wiki.href(other) is not None, other.title, *asked)
        return self._unsaid(href) if isinstance(other, Aside) else href

    def _unsaid(self, address: str) -> Unsaid:
        """Words of its own that went to what is :attr:`absent` stay as they are."""
        worded = f"{address}?worded"
        self._hide(worded, False)
        return Unsaid(address, worded)

    def _may_be_named(self, other: Content) -> bool:
        """Whether everybody who reads this page may know the title of that one, and its files:
        here when it is here, else there."""
        here = self._wiki.href(other) is not None
        return self._read_by_all(other) if here else self._known_to_all(other)

    def _hide(self, href: str, here: bool, *names: str) -> None:
        self.hidden.setdefault(href, set()).update(map(_plain, names))
        if not here:
            self.absent.add(href)

    def without_hidden(self, text: str) -> str:
        """Words that lost what they went to, without the names of what is :attr:`hidden`."""
        words = _WORDS.get(self._wiki.context.language, _WORDS["en"])
        return _nameless(text, self.hidden, words)

    def tell_hidden(self, content: Json) -> list[str]:
        """Put words where something :attr:`hidden` is shown by its name. What is here is still
        gone to: a link that said only the title of its page becomes a mention, which tells it to
        who may open the page and to nobody else. Returns their addresses, once for each time."""
        words = _WORDS.get(self._wiki.context.language, _WORDS["en"])
        return list(_without_names(content, self.hidden, self.absent, words))

    def _titled(self, space_key: str | None, title: str | None) -> Content | None:
        wiki = self._wiki
        space = wiki.space_of(space_key) if space_key else wiki.spaces.get(self._content.space_id)
        if space is None or title is None:
            return None
        found = wiki.titled(space, title) if title else space.home_page_id
        return wiki.backup.content(found) if found else None

    def _named(self, space_key: str | None, title: str) -> Content | None:
        """The page a text names. An earlier version may name one by a title it had then, which
        goes nowhere, as there; unless the page is closed, since that title is told no more than
        the one it has. So is one of what does not come, unless who reads this page could open
        another of the same title."""
        found = self._titled(space_key, title)
        if found is not None or not title:
            return found
        wiki = self._wiki
        space = wiki.space_of(space_key) if space_key else wiki.spaces.get(self._content.space_id)
        before = list(wiki.once_titled(space, title)) if space is not None else []
        if before:
            return next((one for one in before if not self._may_be_named(one)), None)
        aside = list(wiki.aside(space, title))
        return aside[0] if aside and not any(map(self._may_be_named, aside)) else None

    def page(self, space_key: str | None, title: str) -> str | None:
        return self._href(self._named(space_key, title), title)

    def content(self, content_id: str) -> str | None:
        return self._href(self._wiki.anything(content_id))

    def _files_of(self, content: Content | None) -> Mapping[str, File]:
        if content is None or not self._wiki.comes(content):
            return {}
        found = self._files.get(content.id)
        if found is None:
            context = self._wiki.context
            found = self._files[content.id] = {
                one.name.casefold(): File(
                    attachment_url(context.id_of("attachment", attachment_source(one.id))),
                    one.name,
                    one.media_type,
                )
                for one in self._wiki.backup.attachments(content.id)
                if refused(one, context.max_file_bytes) is None
            }
        return found

    def attachment(
        self,
        name: str,
        *,
        space_key: str | None = None,
        page_title: str | None = None,
        content_id: str | None = None,
    ) -> File | None:
        content: Content | None = self._content
        if content_id is not None:
            content = self._wiki.anything(content_id)
        elif page_title is not None:
            content = self._named(space_key, page_title)
        found = self._files_of(content).get(name.casefold())
        if content is None or content.id == self._content.id or self._read_by_all(content):
            return found
        if found is None and self._known_to_all(content):
            return None
        # As a page is: also where it does not come, or is not a file of that page.
        context = self._wiki.context
        url = attachment_url(context.id_of("attachment", f"{content.id}/{_plain(name)}"))
        shown = File(found.url if found else url, name, found.media_type if found else None)
        self._hide(shown.url, found is not None, name)
        return replace(shown, url=self._unsaid(url)) if isinstance(content, Aside) else shown

    def files(
        self, *, space_key: str | None = None, page_title: str | None = None
    ) -> Sequence[File]:
        """The names of these files become words of this page: as for :meth:`include`."""
        if page_title is None:
            return tuple(self._files_of(self._content).values())
        other = self._titled(space_key, page_title)
        if other is None or not self._read_by_all(other):
            return ()
        return tuple(self._files_of(other).values())

    def _read_by_all(self, other: Content) -> bool:
        """Whether everybody who reads this page reads that one, there and here."""
        levels = self._wiki.context.levels
        return (
            self._wiki.comes(other)
            and levels[other.space_id] <= levels[self._content.space_id]
            and self._known_to_all(other)
        )

    def _known_to_all(self, other: Content) -> bool:
        """Whether everybody who reads this page read that one there: also who reads this one
        because the admin opened its space."""
        wiki = self._wiki
        return wiki.readers(self._content) <= wiki.readers(other) and (
            wiki.opens(other) or not wiki.opens(self._content)
        )

    def person(self, key_or_username: str) -> Person | None:
        person = self._wiki.people.person(key_or_username)
        if person is None:
            return None
        account = self._wiki.people.author(person.key).user_id
        return Person(str(account) if account else None, person.name)

    def issue(self, key: str) -> str | None:
        row_id = self._wiki.context.issues.get(key.upper())
        return f"/pages/{row_id}" if row_id else None

    def include(self, space_key: str | None, title: str, excerpt: str | None) -> Text | None:
        """The words of another page become words of this one: only when everybody who reads
        this one reads that one, and while there is room (:attr:`Wiki.room`)."""
        other = self._titled(space_key, title)
        if other is None or not self._read_by_all(other) or self._is_full():
            return None
        body = self._wiki.backup.body(other.id)
        self._included += len(body.text) if body is not None else 0
        return None if self._is_full() else body

    def _is_full(self) -> bool:
        return self._included > INCLUDED_ANYWAY and self._included > self._wiki.room

    def begin(self) -> None:
        """Another text of the page: it has taken nothing in."""
        self._included = 0

    def thread(self, marker: str) -> str | None:
        return self._threads.get(marker)

    def database(self, kind: str, params: Mapping[str, str]) -> str | None:
        if self.reports is None:
            return None
        found = self.reports.get(source_of(self._content, kind, params))
        if found is None and not self.closed:
            found = plan_report(
                self._wiki,
                self._content,
                kind,
                params,
                reads=self._read_by_all,
                # What everybody who reads this page may know, so may everybody who reads that
                # one: the names it may not say are at least those this one may not.
                links_of=lambda one: Links(self._wiki, one, {}),
            )
            if found is not None:
                self.reports[found.source_id] = found
        return str(found.id) if found else None


def _plain(name: str) -> str:
    return " ".join(name.split()).casefold()


# The marks a mention may have.
_OF_A_MENTION = ("bold", "italic", "strike")


def _nameless(text: str, hidden: Mapping[str, set[str]], words: Mapping[str, str]) -> str:
    pages = {name for href, names in hidden.items() if href.startswith("/pages/") for name in names}
    files = {name for names in hidden.values() for name in names} - pages
    text, _ = without_names(text, pages, words["hidden"])
    return without_names(text, files, words["hidden_file"])[0]


def _without_names(
    content: Json,
    hidden: Mapping[str, set[str]],
    absent: set[str],
    words: Mapping[str, str],
) -> Iterator[str]:
    waiting: list[Any] = [[content]]
    while waiting:
        nodes = waiting.pop()
        for at in range(len(nodes) - 1, -1, -1):
            node = nodes[at]
            kind, attrs = node.get("type"), node.get("attrs") or {}
            if attrs.get("caption"):
                # Words alone: what they went to is a link under the picture.
                attrs["caption"] = _nameless(attrs["caption"], hidden, words)
            if kind == "pageMention":
                href = f"/pages/{attrs['pageId']}"
                if href in absent:
                    nodes[at] = text_node(words["hidden"], {})
                elif href in hidden:
                    nodes.insert(at + 1, text_node(f" {words['hidden']}", {}))
                if href in hidden:
                    yield href
            elif kind == "text":
                href = _goes_to(node)
                if href not in hidden:
                    continue
                page = href.startswith("/pages/")
                other = words["hidden" if page else "hidden_file"]
                title = page and _plain(node["text"]) in hidden[href]
                node["text"], named = without_names(node["text"], hidden[href], other)
                if named:
                    yield href
                if href in absent or title:
                    node["marks"] = [one for one in node["marks"] if one["type"] != "link"]
                if title and href not in absent:
                    mention: Json = {
                        "type": "pageMention",
                        "attrs": {"pageId": href.removeprefix("/pages/")},
                    }
                    styles = [one for one in node["marks"] if one["type"] in _OF_A_MENTION]
                    if styles:
                        mention["marks"] = styles
                    node["text"] = f" {node['text']}"
                    nodes.insert(at, mention)
            elif attrs.get("url") in hidden:
                # A picture or a file, as a block of its own.
                yield attrs["url"]
                if attrs["url"] in absent:
                    nodes[at] = content_node("paragraph", [text_node(words["hidden_file"], {})])
                else:
                    attrs["name"] = words["hidden_file"]
            elif node.get("content"):
                waiting.append(node["content"])


def _goes_to(node: Json) -> str:
    """The address the words of a text are a link to."""
    links = (one["attrs"]["href"] for one in node.get("marks") or () if one["type"] == "link")
    return next(links, "").partition("#")[0]


# --- What comes back --------------------------------------------------------


@dataclass(slots=True)
class PagePlan:
    """The rows of a page, without where it goes and who reads it."""

    content_id: str
    # Empty when the page does not come: then there are only outcomes.
    page: dict[str, Any] = field(default_factory=dict)
    revisions: list[dict[str, Any]] = field(default_factory=list)
    threads: list[dict[str, Any]] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)
    files: list[FilePlan] = field(default_factory=list)
    contributors: list[uuid.UUID] = field(default_factory=list)
    reports: list[ReportPlan] = field(default_factory=list)
    outcomes: list[Outcome] = field(default_factory=list)


def plan(wiki: Wiki, content_id: str) -> PagePlan:
    """Everything of a page. ``content_id`` is of a page or a post of a space that comes."""
    content = wiki.backup.content(content_id)
    assert content is not None
    if not wiki.comes(content):
        return _left_out(wiki, content)
    return _Page(wiki, content).made()


def plan_template(
    wiki: Wiki, space_id: str, template: PageTemplate
) -> tuple[dict[str, Any], dict[str, int]]:
    """The page a template is kept as (``syna.templates``), read by who reads its space, and
    what its text lost."""
    context = wiki.context
    # The template as a page of its space, for what it points to.
    at = wiki.backup.created_at or datetime.now(UTC)
    page = Content(
        id=f"template:{template.id}",
        space_id=space_id,
        kind="page",
        title=template.name,
        parent_id=None,
        position=None,
        version=1,
        at=at,
        by=None,
        changed_at=None,
        changed_by=None,
    )
    links = Links(wiki, page, {})
    converted = to_page(template.body, links, seed=page.id, language=context.language)
    hidden = links.tell_hidden(converted.content)
    row = bare(context.id_of("template", template.id), template.name, converted.content, at)
    return row, counted([*(loss.code for loss in converted.lost), *(HIDDEN for _ in hidden)])


def plan_extra(wiki: Wiki, page_id: uuid.UUID, name: str) -> dict[str, Any]:
    """An empty page of the import itself, that others hang from."""
    words = _WORDS.get(wiki.context.language, _WORDS["en"])
    at = wiki.backup.created_at or datetime.now(UTC)
    return bare(page_id, words[name], {"type": "doc", "content": []}, at)


def bare(page_id: uuid.UUID, title: str, document: Json, at: datetime) -> dict[str, Any]:
    saved, text, snapshot = stored(document)
    return {
        "id": page_id,
        "title": title[:MAX_TITLE],
        "state": saved,
        "content_text": text,
        "content_json": snapshot,
        "version": 1,
        "content_author_id": None,
        "created_by_id": None,
        "updated_by_id": None,
        "created_at": at,
        "updated_at": at,
        "origin": None,
        "locked_at": None,
    }


def _left_out(wiki: Wiki, content: Content) -> PagePlan:
    """A page nobody could ever open here, with what is on it."""
    code, backup = "access.nobody", wiki.backup
    outcomes = [Outcome("page", content.id, code, missing=True)]
    outcomes += [Outcome("version", one.id, code, missing=True) for one in _states(wiki, content)]
    outcomes += [
        Outcome("comment", one.id, code, missing=True) for one in backup.comments(content.id)
    ]
    outcomes += [
        Outcome("label", f"{content.id}:{label}"[:255], code, missing=True)
        for label in content.labels
    ]
    for current, versions in _attachments(wiki, content):
        outcomes += [
            Outcome(
                "attachment",
                attachment_source(current.id, None if one is current else one.version),
                code,
                True,
            )
            for one in (*versions, current)
        ]
    return PagePlan(content.id, outcomes=outcomes)


@dataclass(frozen=True, slots=True)
class _State:
    """A version of a page: an earlier one, or the current one (``id`` ends in "@current")."""

    id: str
    body_id: str
    number: int
    title: str
    at: datetime | None
    by: str | None
    note: str | None


def _states(wiki: Wiki, content: Content) -> list[_State]:
    """The versions of a page, the oldest first and the current one last."""
    states = [
        _State(one.id, one.id, one.number, one.title, one.at, one.by, one.note)
        for one in wiki.backup.versions(content.id)
    ]
    current = _State(
        f"{content.id}@current",
        content.id,
        content.version,
        content.title,
        content.changed_at or content.at,
        content.changed_by or content.by,
        content.note,
    )
    return [*states, current]


def _attachments(
    wiki: Wiki, content: Content
) -> Iterator[tuple[Attachment, tuple[Attachment, ...]]]:
    """Each file with its earlier versions, the oldest first."""
    for current in wiki.backup.attachments(content.id):
        yield current, tuple(wiki.backup.attachment_versions(current.id))


class _Page:
    def __init__(self, wiki: Wiki, content: Content) -> None:
        self.wiki, self.content, self.context = wiki, content, wiki.context
        self.id = self.context.id_of("page", content.id)
        self.plan = PagePlan(content.id)
        # A backup may not say when: never later than it was taken.
        self.began: datetime = content.at or wiki.backup.created_at or datetime.now(UTC)
        self._comments = list(wiki.backup.comments(content.id))
        self._roots = _roots(self._comments)
        self._threads = {
            one.marker: str(self.context.id_of("thread", one.id))
            for one in self._comments
            if one.marker and one.parent_id is None
        }
        self._words = _WORDS.get(self.context.language, _WORDS["en"])
        # Whether a version of it had words that not every reader was shown: they do not come.
        self._guarded = False

    def made(self) -> PagePlan:
        links = Links(self.wiki, self.content, self._threads)
        files = self._files()
        markers = self._states(links, files)
        self._discussion(links, markers)
        self._labels()
        self._restrictions()
        return self.plan

    def say(self, kind: str, source_id: str, code: str | None = None, **more: Any) -> None:
        if more.get("missing"):
            # What is not here has no place of its own to be looked for: the page it was on.
            more["detail"] = {**more.get("detail", {}), "on": self.content.id}
        self.plan.outcomes.append(Outcome(kind, source_id[:255], code, **more))

    def who(self, key: str | None) -> tuple[uuid.UUID | None, dict[str, str] | None]:
        """The account of who wrote something, and their name when they have none."""
        author = self.wiki.people.author(key)
        if author.user_id is not None or not author.name:
            return author.user_id, None
        return None, {"author": author.name[:MAX_NAME]}

    # The text and its versions.

    def _states(self, links: Links, files: list[Json]) -> set[str]:
        """The revisions and the page as it is now. Returns the markers in its text."""
        plan, states = self.plan, _states(self.wiki, self.content)
        before = None
        markers: set[str] = set()
        contributors: dict[uuid.UUID, None] = {}
        # First: an earlier version shows only the reports this one has.
        links.reports = {}
        last = self._converted(states[-1], links)
        links.closed = True
        plan.reports = list(links.reports.values())
        left_out = {
            UNREAD: sum(one.unread for one in plan.reports),
            HIDDEN: sum(one.unsaid for one in plan.reports),
            CUT: sum(one.cut for one in plan.reports),
        }
        for state in states:
            current = state is states[-1]
            body, converted = last if current else self._converted(state, links)
            document = converted.content
            hidden = links.tell_hidden(document)
            self._guarded |= any(hides(name) for name, _ in converted.macros)
            if current:
                markers = set(converted.markers)
                document = with_blocks(document, [*files, *self._label_line()])
            saved, text, snapshot = stored(document)
            author_id, origin = self.who(state.by)
            if author_id is not None:
                contributors[author_id] = None
            revision_id = self.context.id_of("version", state.id)
            # The history is read by date: two versions of one moment stay in order.
            at = state.at or self.began
            if before is not None and at <= before:
                at = before + timedelta(microseconds=1)
            before = at
            plan.revisions.append(
                {
                    "id": revision_id,
                    "page_id": self.id,
                    "kind": "manual",
                    "label": (state.note or "").strip()[:MAX_LABEL] or None,
                    "title": state.title[:MAX_TITLE],
                    "state": saved,
                    "page_version": state.number,
                    "created_by_id": author_id,
                    "content_author_id": author_id,
                    "origin": origin,
                    "created_at": at,
                }
            )
            lost = counted([*(loss.code for loss in converted.lost), *(HIDDEN for _ in hidden)])
            if current:
                lost |= {
                    code: lost.get(code, 0) + number for code, number in left_out.items() if number
                }
                self._page_row(state, saved, text, snapshot, author_id, origin)
                self._page_outcome(body, converted, lost, set(hidden), links.absent)
                lost = {}
            self._version_outcome(state, revision_id, body, lost, current=current)
        plan.contributors = list(contributors)
        links.reports = None
        return markers

    def _converted(self, state: _State, links: Links) -> tuple[Text | None, Converted]:
        body = self.wiki.backup.body(state.body_id)
        links.begin()
        return body, to_page(
            body or Text("plain", ""),
            links,
            seed=f"{self.content.id}/{state.number}",
            language=self.context.language,
        )

    def _page_row(
        self,
        state: _State,
        saved: bytes,
        text: str,
        snapshot: Json | None,
        author_id: uuid.UUID | None,
        origin: dict[str, str] | None,
    ) -> None:
        content = self.content
        creator_id, created = self.who(content.by)
        names = {**(created or {}), **({"editor": origin["author"]} if origin else {})}
        self.plan.page = {
            "id": self.id,
            "title": content.title[:MAX_TITLE],
            "state": saved,
            "content_text": text,
            "content_json": snapshot,
            "version": state.number,
            "content_author_id": author_id,
            "created_by_id": creator_id,
            "updated_by_id": author_id,
            "created_at": self.began,
            "updated_at": state.at or self.began,
            "origin": names or None,
            # When, is for who writes it to say.
            "locked": self.wiki.locked(content),
        }

    def _version_outcome(
        self,
        state: _State,
        target_id: uuid.UUID,
        body: Text | None,
        lost: dict[str, int],
        *,
        current: bool,
    ) -> None:
        """``lost``: of the text; that of the current version is said of the page."""
        note = (state.note or "").strip()
        if body is None and not current:
            self.say("version", state.id, "version.no_body", target_id=target_id)
        elif lost:
            self.say(
                "version",
                state.id,
                "version.text_changed",
                target_id=target_id,
                detail={"lost": lost},
            )
        elif len(note) > MAX_LABEL:
            self.say("version", state.id, "version.note_cut", target_id=target_id)
        else:
            self.say("version", state.id, target_id=target_id)

    def _page_outcome(
        self,
        body: Text | None,
        converted: Converted,
        lost: dict[str, int],
        hidden: set[str],
        absent: set[str],
    ) -> None:
        """``hidden``: what it showed by its name that some of its readers may not open;
        ``absent``: what of that does not come at all."""
        content = self.content
        if body is None:
            self.say("page", content.id, "page.no_body", target_id=self.id)
        elif lost:
            self.say(
                "page",
                content.id,
                "page.text_changed",
                target_id=self.id,
                detail={"lost": lost},
            )
        else:
            self.say("page", content.id, target_id=self.id)
        for number, link in enumerate(converted.links):
            gone = link.href is None or link.href in absent
            unseen = link.href in hidden
            self.say(
                "link",
                f"{content.id}:{number}",
                HIDDEN if unseen else "link.not_found" if gone else None,
                missing=gone,
                detail={"kind": link.kind},
            )
        for number, (name, state) in enumerate(converted.macros):
            self.say(
                "macro",
                f"{content.id}:{number}",
                None if state == "same" else f"macro.{state}",
                missing=state == "missing",
                detail={"name": name[:MAX_NAME]},
            )

    # The files.

    def _files(self) -> list[Json]:
        """The files of the page. Returns the blocks that show them all: also one nobody put in
        the text, and its earlier versions, can be found and opened."""
        shown: list[Json] = []
        earlier: list[Json] = []
        ids = Ids(f"{self.content.id}/files")
        for current, versions in _attachments(self.wiki, self.content):
            for one in (*versions, current):
                last = one is current
                source_id = attachment_source(current.id, None if last else one.version)
                code = refused(one, self.context.max_file_bytes)
                if code is not None:
                    self.say("attachment", source_id, code, missing=True)
                    continue
                id = self.context.id_of("attachment", source_id)
                self.plan.files.append(self._file(one, id, source_id))
                name = one.name if last else f"{one.name} (v{one.version})"
                block = container(ids, media_node("file", attachment_url(id), name))
                (shown if last else earlier).append(block)
        if earlier:
            shown.append(folded(ids, self._words["earlier"], earlier))
        return [folded(ids, self._words["files"], shown)] if shown else []

    def _file(self, one: Attachment, id: uuid.UUID, source_id: str) -> FilePlan:
        author_id, origin = self.who(one.by)
        return FilePlan(
            id=id,
            attachment_id=one.id,
            version=one.version,
            source_id=source_id,
            name=one.name,
            media_type=one.media_type,
            at=one.at or self.began,
            author_id=author_id,
            origin={**(origin or {}), "version": one.version},
        )

    # The comments.

    def _discussion(self, links: Links, markers: set[str]) -> None:
        """A thread for each comment on the page or on a passage, with all that was answered to
        it in the order it was written."""
        answers: dict[str, list[PageComment]] = {}
        for one in self._comments:
            answers.setdefault(self._roots[one.id], []).append(one)
        first = {one.id: one for one in self._comments}
        # What the comments take in is counted together.
        links.begin()
        for root_id, comments in answers.items():
            root = first[root_id]
            comments.sort(key=lambda one: (one is not root, one.at or self.began, one.id))
            self._thread(root, comments, links, markers)

    def _thread(
        self, root: PageComment, comments: list[PageComment], links: Links, markers: set[str]
    ) -> None:
        thread_id = self.context.id_of("thread", root.id)
        rows = []
        for one in comments:
            rows += self._comment(one, root, thread_id, links, markers)
        if not rows:
            return
        last = max((one.at for one in comments if one.at is not None), default=self.began)
        author_id, _ = self.who(root.by)
        self.plan.threads.append(
            {
                "id": thread_id,
                "target_type": "page",
                "target_id": self.id,
                "anchored": root.marker is not None,
                "quote": self._quote(root, links, markers),
                "anchor_version": self.content.version if root.marker else None,
                "created_by_id": author_id,
                "resolved_at": last if root.resolved else None,
                "last_activity_at": last,
                "created_at": root.at or self.began,
            }
        )
        self.plan.comments += rows

    def _hidden(self, one: PageComment, markers: set[str]) -> bool:
        """Whether the passage may be of the words that only some were shown."""
        return self._guarded and one.marker is not None and one.marker not in markers

    def _quote(self, root: PageComment, links: Links, markers: set[str]) -> str | None:
        if root.marker is None:
            return None
        if self._hidden(root, markers) or not root.quote:
            return "…"
        # The passage may be a link, by the name of what it goes to.
        return links.without_hidden(root.quote)[:MAX_QUOTE]

    def _comment(
        self,
        one: PageComment,
        root: PageComment,
        thread_id: uuid.UUID,
        links: Links,
        markers: set[str],
    ) -> list[dict[str, Any]]:
        hidden: list[str] = []
        converted = to_comment(
            one.body,
            links,
            language=self.context.language,
            site=self.context.here,
            look=lambda blocks: hidden.extend(links.tell_hidden(blocks)),
        )
        bodies = comment_parts(converted.content)
        lost = counted([*(loss.code for loss in converted.lost), *(HIDDEN for _ in hidden)])
        if not bodies:
            if one is not root or not any(
                other.id != one.id and self._roots[other.id] == root.id for other in self._comments
            ):
                self.say("comment", one.id, "comment.empty", missing=True)
                return []
            # Others answered it: it stays, as a comment without words.
            bodies = [[text_node("…", {})]]
        if on_file := one is root and not one.marker and one.quote:
            # Of a file of the page: what it is about goes before its words.
            bodies[0] = [text_node(f"{one.quote}: ", {"bold": {}}), *bodies[0]]
        author_id, origin = self.who(one.by)
        at = one.at or root.at or self.began
        edited = one.changed_at if one.changed_at and one.changed_at != one.at else None
        rows = [
            {
                "id": self.context.id_of("comment", one.id if not part else f"{one.id}@{part}"),
                "thread_id": thread_id,
                "author_id": author_id,
                "body": body,
                "mentioned_user_ids": mentioned(body),
                "edited_at": edited,
                "origin": origin,
                "created_at": at,
            }
            for part, body in enumerate(bodies)
        ]
        code, detail = None, {}
        if self._hidden(one, markers):
            code = "comment.passage_hidden"
        elif one.marker and one.marker not in markers:
            code = "comment.passage_gone"
        elif on_file:
            code = "comment.on_file"
        elif lost:
            code, detail = "comment.text_changed", {"lost": lost}
        elif len(bodies) > 1:
            code = "comment.in_parts"
        elif one.parent_id is not None and one.parent_id != root.id:
            code = "comment.answers_in_line"
        self.say("comment", one.id, code, target_id=rows[0]["id"], detail=detail)
        return rows

    # The rest.

    def _label_line(self) -> list[Json]:
        if not self.content.labels:
            return []
        words = f"{self._words['labels']}: {', '.join(self.content.labels)}"
        ids = Ids(f"{self.content.id}/labels")
        return [container(ids, content_node("paragraph", [text_node(words, {"italic": {}})]))]

    def _labels(self) -> None:
        for label in self.content.labels:
            self.say("label", f"{self.content.id}:{label}", "label.as_text", target_id=self.id)

    def _restrictions(self) -> None:
        for restriction in self.content.restrictions:
            holders = restriction.holders
            groups = [one.value for one in holders if one.kind is HolderKind.GROUP]
            unknown = sum(
                one.kind is HolderKind.UNKNOWN
                or (one.kind is HolderKind.GROUP and one.value not in self.wiki.people.groups)
                for one in holders
            )
            if restriction.mode == "edit":
                code = "restriction.edit_as_lock" if self.wiki.locked(self.content) else None
            elif unknown:
                code = "restriction.unknown_holder"
            elif groups:
                # Those who are in it now: who joins the group later is not told to anybody.
                code = "restriction.group_as_people"
            else:
                code = None
            self.say(
                "restriction",
                f"{self.content.id}:{restriction.mode}",
                code,
                target_id=self.id,
                detail={"holders": len(holders), **({"unknown": unknown} if unknown else {})},
            )


def _roots(comments: Sequence[PageComment]) -> dict[str, str]:
    """The first comment of the discussion each one is in."""
    parents = {one.id: one.parent_id for one in comments}
    roots = {}
    for one in comments:
        at, seen = one.id, {one.id}
        while (above := parents.get(at)) in parents and above not in seen:
            at = above
            seen.add(at)
        roots[one.id] = at
    return roots
