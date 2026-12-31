"""What is in Syna now against what is in the backup, counted a second time.

The import says what became of each element (``AtlassianOutcome``). Nothing here believes it:
the backup is read again, the database is read as it is at this moment, and the two are put
side by side, element by element. The text of the source is read by ``recount_words``, not by
the converter of the import; who could read there is worked out here, not by ``access``; who
reads here is asked to the permissions of Syna, for every person of the workspace. A mistake
of the import, and anything somebody changed since, comes out as a difference.

:func:`confluence` and :func:`recount_jira.jira` give the elements of a backup, :class:`Here`
finds them in the workspace.
"""

import hashlib
import itertools
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, Literal, NamedTuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.atlassian_import import recount_traits
from syna.atlassian_import.model import (
    Attachment as SourceFile,
)
from syna.atlassian_import.model import (
    Backup,
    ConfluenceBackup,
    Content,
    Grant,
    Holder,
    HolderKind,
    Issue,
    Person,
    Space,
    Text,
)
from syna.atlassian_import.models import AtlassianObject, AtlassianReader
from syna.atlassian_import.recount_traits import uuids
from syna.atlassian_import.recount_words import words, words_of
from syna.audiences.models import AudienceMember
from syna.auth.models import User
from syna.comments.models import Comment, CommentThread
from syna.databases.models import Database, DatabaseRow, DatabaseRowChange, DatabaseView
from syna.databases.properties import PropertyType
from syna.db import matches_ids
from syna.grants.models import PageGrant
from syna.imports.models import ImportAsset
from syna.pages.models import Page, PageRevision
from syna.sharing.models import PublicLink, PublicLinkStatus
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.models import Attachment
from syna.workspaces.models import Project, Role

_CHUNK = 1024 * 1024
# "Can use", of the whole site: without it nobody logs in to Confluence, who runs it included.
_USE_SITE = "USECONFLUENCE"


# --- Who could read in the source -------------------------------------------


type Everyone = Literal["accounts", "workspace", "anyone"]
# The narrowest first.
_WIDTH = ("accounts", "workspace", "anyone")


@dataclass(frozen=True, slots=True)
class Who:
    """People who may read something. ``accounts``: whoever had an account in the source;
    ``anyone``: whoever came, with or without one; ``workspace``: everybody who is in the
    workspace, because the admin of the import said so of the whole space."""

    keys: frozenset[str] = frozenset()
    everyone: Everyone | None = None

    def narrowed(self, other: "Who") -> "Who":
        if self.everyone is None:
            if other.everyone is None:
                return Who(self.keys & other.keys)
            return self
        if other.everyone is None:
            return other
        return min(self, other, key=lambda who: _WIDTH.index(who.everyone))


NOBODY = Who()
WORKSPACE = Who(everyone="workspace")


class Directory:
    """The people of the source, which of them could log in, and which account of the workspace
    each one is, told by the address alone: an address two people share is nobody's.

    The rules are those of the documentation of the two products, written here a second time and
    not taken from the import: where the two do not agree, the document has to say it."""

    def __init__(
        self,
        backup: Backup,
        accounts: Mapping[str, uuid.UUID],
        matched: Mapping[str, Iterable[str]] = MappingProxyType({}),
        *,
        people_active: bool = False,
    ) -> None:
        """``matched``: of the groups the backup names without saying who is in them, the ids of
        the members the admin of the import said they are. ``people_active``: where the backup
        does not say who had left, that the admin said nobody had."""
        self.accounts = accounts
        self.people: dict[str, Person] = {person.key: person for person in backup.people()}
        self.groups = {group.name: group.members for group in backup.groups() if group.known}
        # Who it names may have left, and it does not say who: nobody is known by an address.
        self.unsaid = not people_active and any(
            one.code == "person.status_assumed" for one in backup.lost()
        )
        # Not known to have left, nor to have been let in: only an admin may say that they were.
        self.barred = frozenset(getattr(backup, "barred", tuple)())
        by_address: dict[str, list[str]] = {}
        doubtful: dict[str, list[str]] = {}
        gone: set[str] = set()
        for person in self.people.values():
            email = (person.email or "").strip().lower()
            if "@" not in email or self.unsaid:
                continue
            if person.active:
                by_address.setdefault(email, []).append(person.key)
            elif person.key in self.barred:
                doubtful.setdefault(email, []).append(person.key)
            else:
                gone.add(email)
        # An address is first of who is active.
        by_address = {**doubtful, **by_address}
        # Of who was shut out there, no group lets the account in.
        shut = {str(accounts[one]) for one in gone - by_address.keys() if one in accounts}
        self.matched = {
            name: frozenset(map(str, members)) - shut
            for name, members in matched.items()
            if name not in self.groups
        }
        self.at_address = {email: keys[0] for email, keys in by_address.items() if len(keys) == 1}
        self.key_of: dict[uuid.UUID, str] = {
            accounts[email]: key for email, key in self.at_address.items() if email in accounts
        }
        # Whether the site let in who has no account: a space open to them was not, where it did
        # not. The backup of a space does not say it.
        self.whole_site = getattr(backup, "scope", "site") == "site"
        site = getattr(backup, "site_grants", tuple)()
        self.lets_anyone_in = any(
            grant.holder.kind is HolderKind.ANONYMOUS and grant.permission == _USE_SITE
            for grant in site
        )
        self.entering = self._entering(backup, site)
        self._coming: dict[Who, frozenset[str]] = {}

    def _entering(self, backup: Backup, site: Iterable[Grant]) -> frozenset[str] | None:
        """Who could log in at all, as :meth:`holds` has them: nobody else reads what asks for an
        account, whoever a space or a project names. In Jira who is in a group with access to
        one of its applications, in Confluence who "can use" it: who runs either of the two
        needs it as well. None: whoever has an account, or the backup is of one space and does
        not say it."""
        # Not told, by a backup of Jira: nobody is known to have been let in.
        self.entrance_told = True
        if backup.product == "jira":
            groups = backup.entrance()  # type: ignore[attr-defined]
            self.entrance_told = any(n in self.groups or n in self.matched for n in groups)
            return self.holds(Holder(HolderKind.GROUP, name) for name in groups).keys
        holders = [one.holder for one in site if one.permission == _USE_SITE]
        if not holders and self.whole_site:
            # Whoever an admin put in a group by hand, and nobody else.
            holders = [Holder(HolderKind.GROUP, name) for name in self.matched]
        elif not holders:
            return None
        who = self.holds(one for one in holders if one.kind is not HolderKind.ANONYMOUS)
        return None if who.everyone else who.keys

    def _enters(self, key: str | None, account: str | None) -> bool:
        """Whether somebody could log in: by their key, or as a member of a group matched by
        hand."""
        if key in self.barred:
            by_hand = self.matched.values() if self.entering is None else [self.entering]
            return any(account in one or f"account:{account}" in one for one in by_hand)
        if self.entering is None:
            return True
        return key in self.entering or f"account:{account}" in self.entering

    def anybody(self, who: Who) -> bool:
        """Whether there is somebody among them, with or without an account here."""
        if who.everyone in ("anyone", "workspace"):
            return True
        if who.everyone:
            return self.entering is None or bool(self.entering)
        account_of = {key: str(id) for id, key in self.key_of.items()}
        for one in who.keys:
            if one.startswith("account:"):
                account = one.partition(":")[2]
                key = self.key_of.get(uuid.UUID(account))
            else:
                key, account = one, account_of.get(one)
                person = self.people.get(key)
                if self.unsaid or person is None or not (person.active or key in self.barred):
                    continue
            if self._enters(key, account):
                return True
        return False

    def holds(self, holders: Iterable[Holder]) -> Who:
        """The people one list of holders lets in: any of them is enough."""
        keys: set[str] = set()
        everyone: Everyone | None = None
        for holder in holders:
            match holder.kind:
                case HolderKind.ANONYMOUS:
                    everyone = "anyone"
                case HolderKind.LOGGED_IN:
                    everyone = everyone or "accounts"
                case HolderKind.USER if holder.value:
                    keys.add(holder.value)
                case HolderKind.GROUP if holder.value:
                    keys |= self.groups.get(holder.value, frozenset())
                    keys |= {f"account:{id}" for id in self.matched.get(holder.value, ())}
        return Who(everyone=everyone) if everyone else Who(frozenset(keys))

    def may(self, who: Who, user_id: uuid.UUID) -> bool:
        if who.everyone in ("anyone", "workspace"):
            return True
        key = self.key_of.get(user_id)
        if not self._enters(key, str(user_id)):
            return False
        if self._may(who, key):
            return True
        if who.everyone:
            # The admin said that they are in a group of the source: they had an account there.
            return any(str(user_id) in members for members in self.matched.values())
        return f"account:{user_id}" in who.keys

    def may_come(self, who: Who, email: str) -> bool:
        """The same of somebody with this address who is not in the workspace yet."""
        if who.everyone in ("anyone", "workspace"):
            return True
        key = self.at_address.get(email)
        return self._enters(key, None) and self._may(who, key)

    def awaited(self, who: Who) -> frozenset[str]:
        """The addresses of those among them who have no account here: each is let in the day
        they have one, and nobody else is."""
        if who not in self._coming:
            self._coming[who] = frozenset(
                email
                for email, key in self.at_address.items()
                if email not in self.accounts
                and self._enters(key, None)
                and (who.everyone is not None or key in who.keys)
            )
        return self._coming[who]

    def _may(self, who: Who, key: str | None) -> bool:
        return key is not None and (who.everyone == "accounts" or key in who.keys)

    def name_of(self, key: str) -> str:
        """As an import signs what somebody without an account wrote."""
        person = self.people.get(key)
        return (person.name if person is not None else key)[:120]


# --- What is in the source --------------------------------------------------


class At(NamedTuple):
    """Where something is: inside another element, by its kind and its id in the source."""

    kind: str
    id: str


# A page inside no other.
TOP = At("", "")


@dataclass(slots=True)
class Element:
    kind: str
    id: str
    # The space or project it is in.
    place: str
    # What a reader saw written; None for what has no text.
    words: list[str] | None = None
    # Small things that are the same or not: a title, a date, the page above.
    facts: dict[str, Any] = field(default_factory=dict)
    # Of a file: the SHA-256 of its bytes; None when they are not in the backup.
    blob: str | None = None
    who: Who | None = None
    # Who may read it here, where an admin said more than the source.
    allowed: Who | None = None
    # The page or issue it is, or is on.
    page: Content | Issue | None = None
    # Of an issue: what each field says, as ``recount_jira.shown``.
    values: dict[str, frozenset[str]] = field(default_factory=dict)
    # Who made it, and who changed it last, by their key; None: the source does not know.
    by: dict[str, str | None] = field(default_factory=dict)
    # Where its links go, out of the site.
    addresses: list[str] = field(default_factory=list)
    # The words of its own, when its text may have in it something of another page or of a person;
    # None: it has not.
    among_others: list[str] | None = None


def _moment(at: datetime | None) -> int | None:
    """To the second: Syna keeps more, some backups less."""
    if at is None:
        return None
    return int((at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp())


def _title(title: str) -> str:
    return " ".join(title.split())[:255].strip()


def _digest(handle: Any) -> str:
    digest = hashlib.sha256()
    while chunk := handle.read(_CHUNK):
        digest.update(chunk)
    return digest.hexdigest()


def _blob(open_: Any, file: SourceFile) -> str | None:
    if not file.present:
        return None
    try:
        with open_() as handle:
            return _digest(handle)
    except (OSError, KeyError, LookupError, ValueError):
        return None


def told(directory: Directory, space: Space, opened: bool) -> tuple[Who, Who]:
    """Who could read a space in the source, and who may read it here. They are the same people
    unless an admin said that this space is for the whole workspace (``opened``): then whoever
    is in it may, and those who could not in the source are counted all the same."""
    holders = [g.holder for g in space.grants if g.permission == "VIEWSPACE"]
    known = [h for h in holders if h.kind is not HolderKind.ANONYMOUS or directory.lets_anyone_in]
    could = directory.holds(known)
    if not opened:
        return could, could
    if could.everyone is not None:
        return could, WORKSPACE
    groups = {h.value for h in holders if h.kind is HolderKind.GROUP}
    unsaid = groups - directory.groups.keys() - directory.matched.keys()
    shut = len(known) < len(holders) and not directory.whole_site
    if directory.unsaid and not groups & directory.matched.keys():
        # Nobody it names is known to have been there still.
        return could, WORKSPACE if holders else could
    # Of a space whose readers the backup does tell, no word of an admin makes it wider.
    return could, WORKSPACE if not directory.anybody(could) and (unsaid or shut) else could


class Titles:
    """What the pages of a backup are called or were, for the texts in the old markup: they name
    a page where they go to it. Nothing is read before one asks."""

    def __init__(self, backup: ConfluenceBackup) -> None:
        self._backup = backup
        self._all: set[str] | None = None

    def __contains__(self, title: object) -> bool:
        if self._all is None:
            self._all = {one.casefold() for one in self._backup.titles()}
        return isinstance(title, str) and title.casefold() in self._all


def confluence(
    backup: ConfluenceBackup,
    directory: Directory,
    places: Mapping[str, bool],
    *,
    files: bool = True,
) -> Iterator[Element]:
    """The elements of these spaces: the spaces, their pages and posts with the versions,
    comments and files. ``places``: with each, whether an admin said it is for the whole
    workspace. ``files``: whether to read the bytes of the files."""
    titles = Titles(backup)
    for space in backup.spaces():
        if space.id not in places:
            yield Element("space", space.id, space.id)
            continue
        could, may = told(directory, space, places[space.id])
        yield Element("space", space.id, space.id, who=could, allowed=may)
        # Who reads each page met so far: a restriction applies to all that is below it.
        readers: dict[str, tuple[Who, Who]] = {}
        # Of each page, how many are inside it so far: the next one comes after them.
        inside: dict[str | None, int] = {}
        for page in backup.contents(space.id):
            position = inside.get(page.parent_id, 0)
            inside[page.parent_id] = position + 1
            if page.kind == "blog":
                # The newest first.
                position = -int(page.at.timestamp() // 60) if page.at else 0
            who, allowed = readers.get(page.parent_id or "", (could, may))
            for restriction in page.restrictions:
                if restriction.mode == "view":
                    only = directory.holds(restriction.holders)
                    who, allowed = who.narrowed(only), allowed.narrowed(only)
            readers[page.id] = who, allowed
            yield from _page(backup, page, position, who, allowed, files, titles)


class PageReaders:
    """Who could read any page of a backup, and who may since an admin opened its space: as
    :func:`confluence` says it going down, asked of one page."""

    def __init__(
        self, backup: ConfluenceBackup, directory: Directory, places: Mapping[str, bool]
    ) -> None:
        self._backup, self._directory = backup, directory
        self._spaces = {
            space.id: told(directory, space, places.get(space.id, False))
            for space in backup.spaces()
        }
        self._found: dict[str, tuple[Who, Who]] = {}

    def of(self, page_id: str) -> tuple[Who, Who] | None:
        above: dict[str, Content] = {}
        at: str | None = page_id
        while at is not None and at not in self._found and at not in above:
            page = self._backup.content(at)
            if page is None:
                break
            above[at], at = page, page.parent_id
        if not above:
            return self._found.get(page_id)
        chain = list(above.values())
        readers = self._found.get(at or "") or self._spaces.get(chain[-1].space_id)
        if readers is None:
            return None
        for page in reversed(chain):
            who, allowed = readers
            for restriction in page.restrictions:
                if restriction.mode == "view":
                    only = self._directory.holds(restriction.holders)
                    who, allowed = who.narrowed(only), allowed.narrowed(only)
            readers = self._found[page.id] = who, allowed
        return readers


def _page(
    backup: ConfluenceBackup,
    page: Content,
    position: int,
    who: Who,
    allowed: Who,
    files: bool,
    titles: Titles,
) -> Iterator[Element]:
    place = page.space_id

    def element(
        kind: str, id: str, by: Mapping[str, str | None], text: Text | None = None, **facts: Any
    ) -> Element:
        said = words_of(text, titles) if text is not None else None
        found = Element(kind, id, place, said, facts, who=who, allowed=allowed, page=page)
        found.by = dict(by)
        found.addresses = recount_traits.addresses_of(text, backup.base_url)
        if recount_traits.shows_others(text):
            found.among_others = said
        return found

    of = At("page", page.id)
    parent = At("page", page.parent_id) if page.parent_id is not None else TOP
    if page.kind == "blog":
        # A post is in no page there: here the posts of a space are together.
        parent = At("extra_page", f"{place}:blog")
    editor = page.changed_by or page.by
    itself = element(
        "page",
        page.id,
        {"author": page.by, "editor": editor},
        backup.body(page.id) or Text("plain", ""),
        title=_title(page.title),
        at=_moment(page.at),
        parent=parent,
        position=position,
    )
    yield itself
    for version in backup.versions(page.id):
        yield element(
            "version", version.id, {"author": version.by},
            backup.body(version.id) or Text("plain", ""),
            title=_title(version.title), at=_moment(version.at), number=version.number, of=of,
        )  # fmt: skip
    # The version the page is at: its words are those of the page.
    current = element(
        "version", f"{page.id}@current", {"author": editor},
        title=_title(page.title), number=page.version, of=of,
    )  # fmt: skip
    current.among_others = itself.among_others
    yield current
    for comment in backup.comments(page.id):
        yield element(
            "comment", comment.id, {"author": comment.by}, comment.body,
            at=_moment(comment.at), of=of,
            # A discussion is over or not: in the source its first comment says it.
            over=comment.resolved if comment.parent_id is None else None,
        )  # fmt: skip
    for file in backup.attachments(page.id):
        for one in (*backup.attachment_versions(file.id), file):
            current = one.version == file.version
            found = element(
                "attachment", file.id if current else f"{file.id}@{one.version}",
                {"author": one.by}, at=_moment(one.at), name=words(own_name(one.name)), of=of,
            )  # fmt: skip
            if files:
                found.blob = _blob(
                    lambda id=file.id, f=one: backup.open_attachment(id, f.version), one
                )
            yield found


def own_name(name: str) -> str:
    """Of a file, without the folders that some browsers of old gave with it."""
    return name.replace("\\", "/").rpartition("/")[2]


# --- What is in Syna --------------------------------------------------------


@dataclass(slots=True)
class Found:
    """An element as it is in the workspace now."""

    words: list[str]
    # The text, to compare with what the import wrote.
    text: str = ""
    facts: dict[str, Any] = field(default_factory=dict)
    blob: str | None = None
    # In the trash: nobody finds it where it was.
    trashed: bool = False
    # What decides who reads it.
    door: "Door | None" = None
    # Who it says made it and changed it last: an account, or a name.
    by: dict[str, tuple[uuid.UUID | None, str | None]] = field(default_factory=dict)
    # Where its links go.
    addresses: list[str] = field(default_factory=list)
    # What else tells it from another (``recount_traits``).
    traits: recount_traits.Traits = field(default_factory=dict)
    # Of a row: its values as they are stored, and as somebody sees them, by property.
    stored: dict[str, Any] = field(default_factory=dict)
    values: dict[str, frozenset[str]] = field(default_factory=dict)
    # Of a page or a row: how many times somebody edited it, and its values.
    version: tuple[int, int | None] | None = None
    # The pages that the lists inside it name, by their ids here.
    listed: list[uuid.UUID] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Door:
    """All that who reads something hangs on: two things with the same are read by the same."""

    project_id: uuid.UUID
    level_rank: int
    audience_id: uuid.UUID | None
    # The page it is or is on: it may be shared by itself.
    page_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class Table:
    """Of a database, what its rows are read with."""

    # The names of the options of its properties.
    options: dict[str, str]
    # The properties people see: one that was deleted stays with its values.
    seen: frozenset[str]
    # Of those, the ones that hold files.
    files: frozenset[str]


class Here:
    """The workspace as it is in the transaction of ``session``."""

    def __init__(self, session: AsyncSession, workspace_id: uuid.UUID) -> None:
        self.session = session
        self.workspace_id = workspace_id
        # Of each project, who reaches it and up to which level.
        self._reach: dict[uuid.UUID, dict[uuid.UUID, int]] = {}
        # Of those, who reaches it only because they manage the workspace: see ``by_office``.
        self._office: dict[uuid.UUID, set[uuid.UUID]] = {}
        self._audiences: dict[uuid.UUID, frozenset[uuid.UUID]] = {}
        # Pages given one by one to somebody, or published: the page to the people, None: anyone.
        self._given: dict[uuid.UUID, set[uuid.UUID | None]] = {}
        self._cache: dict[tuple, frozenset[uuid.UUID | None]] = {}
        # Of a project or an audience, the addresses of who will read it once they are here.
        self._awaited: dict[uuid.UUID, set[str]] = {}
        self._tables: dict[uuid.UUID, Table] = {}

    async def load(self) -> None:
        for row in await self.session.execute(
            permissions.workspace_access_overview(self.workspace_id)
        ):
            self._reach.setdefault(row.project_id, {})[row.user_id] = row.clearance_rank
            if row.role.at_least(Role.ADMIN) and not row.added:
                self._office.setdefault(row.project_id, set()).add(row.user_id)
        for email, project_id, audience_id in await self.session.execute(
            select(
                AtlassianReader.email, AtlassianReader.project_id, AtlassianReader.audience_id
            ).where(AtlassianReader.workspace_id == self.workspace_id)
        ):
            self._awaited.setdefault(audience_id or project_id, set()).add(email)
        shared = (
            await self.session.execute(
                select(PageGrant.page_id, PageGrant.user_id, PageGrant.include_inside).where(
                    PageGrant.workspace_id == self.workspace_id,
                    PageGrant.expires_at.is_(None) | (PageGrant.expires_at > func.now()),
                )
            )
        ).all()
        published = (
            await self.session.execute(
                select(PublicLink.page_id, PublicLink.include_subpages).where(
                    PublicLink.workspace_id == self.workspace_id,
                    PublicLink.status == PublicLinkStatus.ACTIVE,
                    PublicLink.revoked_at.is_(None),
                    PublicLink.expires_at.is_(None) | (PublicLink.expires_at > func.now()),
                )
            )
        ).all()
        for page_id, whom, inside in [*shared, *((p, None, sub) for p, sub in published)]:
            covered = await self._inside(page_id) if inside else [page_id]
            for one in covered:
                self._given.setdefault(one, set()).add(whom)

    async def _inside(self, page_id: uuid.UUID) -> list[uuid.UUID]:
        tree = select(Page.id).where(Page.id == page_id).cte(recursive=True)
        tree = tree.union_all(select(Page.id).join(tree, Page.parent_id == tree.c.id))
        return list(await self.session.scalars(select(tree.c.id)))

    async def accounts(self) -> dict[str, uuid.UUID]:
        """The people of the workspace by their address."""
        members = permissions.workspace_members_with_access(self.workspace_id, guests=True)
        rows = await self.session.execute(
            select(User.email, User.id).where(
                User.id.in_(members.with_only_columns(members.selected_columns.user_id))
            )
        )
        return {row.email.lower(): row.id for row in rows}

    async def readers(self, door: Door) -> frozenset[uuid.UUID | None]:
        """Everybody who reads it now; None among them stands for anyone with a link."""
        given = self._given.get(door.page_id) if door.page_id else None
        key = (door.project_id, door.level_rank, door.audience_id, door.page_id if given else None)
        if key not in self._cache:
            reach = self._reach.get(door.project_id, {})
            readers = {user for user, clearance in reach.items() if clearance >= door.level_rank}
            if door.audience_id is not None:
                readers &= await self._audience(door.audience_id)
            self._cache[key] = frozenset(readers | (given or set()))
        return self._cache[key]

    def awaited(self, door: Door) -> Iterable[str]:
        """The addresses of those who will read it the day they have an account."""
        return self._awaited.get(door.audience_id or door.project_id, ())

    def by_office(self, project_id: uuid.UUID) -> frozenset[uuid.UUID]:
        """The admins nobody added to a project. They see that it exists, as they do of every
        project, and not the pages in it that are for others: each page has readers of its own."""
        return frozenset(self._office.get(project_id, ()))

    async def _audience(self, audience_id: uuid.UUID) -> frozenset[uuid.UUID]:
        if audience_id not in self._audiences:
            members = await self.session.scalars(
                select(AudienceMember.user_id).where(AudienceMember.audience_id == audience_id)
            )
            self._audiences[audience_id] = frozenset(members)
        return self._audiences[audience_id]

    # What each kind is now, by its id here. What is not there is not in the answer.

    async def find(
        self, kind: str, ids: Sequence[uuid.UUID], *, files: bool = True
    ) -> dict[uuid.UUID, Found]:
        if not ids:
            return {}
        match kind:
            case "space" | "project":
                return await self._projects(ids)
            case "page":
                return await self._pages(ids)
            case "version":
                return await self._versions(ids)
            case "issue":
                return await self._rows(ids)
            case "comment" | "issue_comment" | "worklog":
                return await self._comments(ids)
            case "change":
                return await self._changes(ids)
            case "attachment":
                return await self._files(ids, files)
        raise ValueError(kind)

    async def _projects(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Found]:
        rows = await self.session.execute(
            select(Project.id, Project.name, Project.trashed_at).where(
                Project.workspace_id == self.workspace_id, matches_ids(Project.id, ids)
            )
        )
        # Who reaches the project itself, whatever is in it: from the lowest level.
        return {
            row.id: Found([], trashed=row.trashed_at is not None, door=Door(row.id, 0, None))
            for row in rows
        }

    async def _pages(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Found]:
        rows = await self.session.execute(
            select(
                Page.id,
                Page.project_id,
                Page.level_rank,
                Page.audience_id,
                Page.title,
                Page.parent_id,
                Page.position,
                Page.created_at,
                Page.updated_at,
                Page.version,
                Page.created_by_id,
                Page.content_author_id,
                Page.updated_by_id,
                Page.origin,
                Page.locked_at,
                Page.trashed_at,
                Page.state,
                Page.content_text,
                Page.content_json,
            ).where(Page.workspace_id == self.workspace_id, matches_ids(Page.id, ids))
        )
        found = {}
        for row in rows:
            text, content = recount_traits.read(row.state)
            one = found[row.id] = Found(
                words(text),
                text,
                {
                    "title": _title(row.title),
                    "at": _moment(row.created_at),
                    "parent": row.parent_id or TOP,
                    "position": row.position,
                },
                trashed=row.trashed_at is not None,
                door=Door(row.project_id, row.level_rank, row.audience_id, row.id),
                by=_signed(row.origin, author=row.created_by_id, editor=row.content_author_id),
                addresses=list(recount_traits.addresses_in(content)),
                traits=recount_traits.page(row._mapping, content),
                version=(row.version, None),
            )
            # What people read and what search and export read are one text.
            one.facts["one_text"] = (
                text == row.content_text
                and recount_traits.digest(row.content_json) == one.traits["content"]
            )
            one.traits["lists"] = []
        await self._lists(found)
        return found

    async def _lists(self, found: Mapping[uuid.UUID, Found]) -> None:
        """The lists of pages that came in inside these pages, and which pages they name."""
        holders = (
            await self.session.execute(
                select(
                    Page.id,
                    Page.parent_id,
                    Page.title,
                    Page.level_rank,
                    Page.audience_id,
                    Database.properties,
                )
                .join(Database, Database.id == Page.id)
                .join(AtlassianObject, AtlassianObject.target_id == Page.id)
                .where(
                    Page.workspace_id == self.workspace_id,
                    AtlassianObject.kind == "report",
                    matches_ids(Page.parent_id, list(found)),
                    Page.trashed_at.is_(None),
                )
                .order_by(Page.position, Page.id)
            )
        ).all()
        if not holders:
            return
        ids = [one.id for one in holders]
        rows: dict[uuid.UUID, list[Any]] = {id: [] for id in ids}
        for row in await self.session.execute(
            select(
                Page.id,
                Page.parent_id,
                Page.title,
                Page.level_rank,
                Page.audience_id,
                DatabaseRow.values,
            )
            .join(DatabaseRow, DatabaseRow.id == Page.id)
            .where(matches_ids(Page.parent_id, ids), Page.trashed_at.is_(None))
            .order_by(DatabaseRow.position, Page.id)
        ):
            rows[row.parent_id].append(row)
        shown: dict[uuid.UUID, list[Any]] = {id: [] for id in ids}
        for view in await self.session.execute(
            select(
                DatabaseView.database_id,
                DatabaseView.name,
                DatabaseView.layout,
                DatabaseView.config,
            )
            .where(matches_ids(DatabaseView.database_id, ids), DatabaseView.deleted_at.is_(None))
            .order_by(DatabaseView.position, DatabaseView.id)
        ):
            shown[view.database_id].append((view.name, str(view.layout), view.config))
        for one in holders:
            page = found[one.parent_id]
            assert page.door is not None
            mine = rows[one.id]
            trait = recount_traits.listing(
                one.id,
                one.title,
                one.properties,
                [(row.id, row.title, row.values) for row in mine],
                shown[one.id],
            )
            # For who reads the page it is in, all of it.
            door = page.door.level_rank, page.door.audience_id
            if any((row.level_rank, row.audience_id) != door for row in (one, *mine)):
                trait = "apart"
            page.traits["lists"].append(trait)
            to = [prop["id"] for prop in one.properties if prop["type"] == "mention"]
            page.listed += [
                uuid.UUID(str(id)) for row in mine for key in to for id in row.values.get(key) or ()
            ]

    async def _rows(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Found]:
        """Rows of databases: each is a page, with values."""
        from syna.atlassian_import.recount_jira import shown

        found = await self._pages(ids)
        rows = await self.session.execute(
            select(
                DatabaseRow.id,
                DatabaseRow.database_id,
                DatabaseRow.values,
                DatabaseRow.number,
                DatabaseRow.position,
                DatabaseRow.version,
            ).where(matches_ids(DatabaseRow.id, list(found)))
        )
        there = {}
        for row in rows:
            table = await self._table(row.database_id)
            one = there[row.id] = found[row.id]
            one.facts["number"] = row.number
            one.traits["position"] = row.position
            one.stored = row.values
            assert one.version is not None
            one.version = (one.version[0], row.version)
            for key, value in row.values.items():
                if key not in table.seen:
                    continue
                several = value if isinstance(value, list) else [value]
                one.values[key] = shown(
                    [
                        table.options.get(item, item) if isinstance(item, str) else item
                        for item in several
                    ]
                )
        # A page that is not a row any more is not the issue.
        return there

    async def _table(self, id: uuid.UUID) -> Table:
        if id not in self._tables:
            properties = await self.session.scalar(
                select(Database.properties).where(Database.id == id)
            )
            seen = [one for one in properties or () if not one.get("deleted_at")]
            self._tables[id] = Table(
                {
                    option["id"]: option["name"]
                    for one in properties or ()
                    for option in (one.get("config") or {}).get("options") or ()
                },
                frozenset(one["id"] for one in seen),
                frozenset(one["id"] for one in seen if one["type"] == PropertyType.FILES),
            )
        return self._tables[id]

    async def _changes(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Found]:
        rows = await self.session.execute(
            select(
                DatabaseRowChange.id,
                DatabaseRowChange.row_id,
                DatabaseRowChange.items,
                DatabaseRowChange.changed_at,
                DatabaseRowChange.author_id,
                DatabaseRowChange.author_name,
                Page.id.label("page_id"),
                Page.project_id,
                Page.level_rank,
                Page.audience_id,
                Page.trashed_at,
            )
            .join(Page, Page.id == DatabaseRowChange.row_id)
            .where(Page.workspace_id == self.workspace_id, matches_ids(DatabaseRowChange.id, ids))
        )
        found = {}
        for row in rows:
            text = change_text(row.items)
            found[row.id] = Found(
                words(text),
                text,
                {"at": _moment(row.changed_at), "of": row.row_id},
                trashed=row.trashed_at is not None,
                door=Door(row.project_id, row.level_rank, row.audience_id, row.page_id),
                by={"author": (row.author_id, row.author_name)},
                traits=recount_traits.change(row._mapping),
            )
        return found

    async def _versions(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Found]:
        rows = await self.session.execute(
            select(
                PageRevision.id,
                PageRevision.title,
                PageRevision.created_at,
                PageRevision.state,
                PageRevision.level_rank,
                PageRevision.label,
                PageRevision.page_version,
                PageRevision.created_by_id,
                PageRevision.content_author_id,
                PageRevision.origin,
                Page.id.label("page_id"),
                Page.project_id,
                Page.audience_id,
                Page.level_rank.label("page_level"),
                Page.trashed_at,
            )
            .join(Page, Page.id == PageRevision.page_id)
            .where(Page.workspace_id == self.workspace_id, matches_ids(PageRevision.id, ids))
        )
        found = {}
        for row in rows:
            text, content = recount_traits.read(row.state)
            level = max(row.level_rank, row.page_level)
            found[row.id] = Found(
                words(text),
                text,
                {
                    "title": _title(row.title),
                    "at": _moment(row.created_at),
                    "number": row.page_version,
                    "of": row.page_id,
                },
                trashed=row.trashed_at is not None,
                door=Door(row.project_id, level, row.audience_id, row.page_id),
                by=_signed(row.origin, author=row.content_author_id),
                addresses=list(recount_traits.addresses_in(content)),
                traits=recount_traits.version(row._mapping, content),
            )
        return found

    async def _comments(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Found]:
        rows = await self.session.execute(
            select(
                Comment.id,
                Comment.thread_id,
                Comment.body,
                Comment.created_at,
                Comment.edited_at,
                Comment.author_id,
                Comment.origin,
                CommentThread.target_id,
                CommentThread.anchored,
                CommentThread.quote,
                CommentThread.resolved_at,
                Page.id.label("page_id"),
                Page.parent_id,
                Page.project_id,
                Page.level_rank,
                Page.audience_id,
                Page.trashed_at,
            )
            .join(CommentThread, CommentThread.id == Comment.thread_id)
            .join(Page, Page.id == CommentThread.target_id)
            .where(
                CommentThread.workspace_id == self.workspace_id,
                CommentThread.target_type == "page",
                # What is left of a deleted comment is not the comment.
                Comment.deleted_at.is_(None),
                matches_ids(Comment.id, ids),
            )
        )
        found = {}
        for row in rows:
            text = comment_text(row.body)
            found[row.id] = Found(
                words(text),
                text,
                {
                    "at": _moment(row.created_at),
                    "of": row.page_id,
                    "above": row.parent_id,
                    "over": row.resolved_at is not None,
                },
                trashed=row.trashed_at is not None,
                door=Door(row.project_id, row.level_rank, row.audience_id, row.page_id),
                by=_signed(row.origin, author=row.author_id),
                addresses=list(recount_traits.addresses_in(row.body)),
                traits=recount_traits.comment(row._mapping, row._mapping),
            )
        return found

    async def _files(self, ids: Sequence[uuid.UUID], bytes_: bool) -> dict[uuid.UUID, Found]:
        rows = await self.session.execute(
            select(
                Attachment.id,
                Attachment.project_id,
                Attachment.level_rank,
                Attachment.audience_id,
                Attachment.storage_key,
                Attachment.sha256,
                Attachment.trashed_at,
                Attachment.file_name,
                Attachment.content_type,
                Attachment.created_at,
                Attachment.created_by_id,
                ImportAsset.page_id,
                ImportAsset.origin,
            )
            .outerjoin(ImportAsset, ImportAsset.attachment_id == Attachment.id)
            .where(Attachment.workspace_id == self.workspace_id, matches_ids(Attachment.id, ids))
        )
        found = {}
        for row in rows:
            # The bytes themselves: that a row says they are there is not enough.
            blob = await _stored(row.storage_key) if bytes_ else row.sha256
            door = None
            if row.project_id is not None:
                door = Door(row.project_id, row.level_rank, row.audience_id)
            found[row.id] = Found(
                [],
                "",
                {
                    "at": _moment(row.created_at),
                    "name": words(row.file_name),
                    "of": row.page_id,
                },
                blob=blob,
                trashed=row.trashed_at is not None,
                door=door,
                by=_signed(row.origin, author=row.created_by_id),
                traits=recount_traits.file(row._mapping, row.origin, row.page_id),
            )
        return found

    async def look_for(
        self, files: Mapping[uuid.UUID, uuid.UUID]
    ) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
        """``files``: each with the page or the row it was on. Those that somebody who opens it
        does not find there, be it in a field, in the text or in a comment, and those whose page
        is in the trash. The import noted whose each file was: nobody sees that, and it is still
        so when the file was taken off."""
        waiting: dict[uuid.UUID, set[uuid.UUID]] = {}
        for id, page_id in files.items():
            waiting.setdefault(page_id, set()).add(id)
        in_trash: set[uuid.UUID] = set()
        trashed = select(Page.id).where(
            Page.workspace_id == self.workspace_id,
            matches_ids(Page.id, list(waiting)),
            Page.trashed_at.is_not(None),
        )
        for page_id in await self.session.scalars(trashed):
            in_trash |= waiting.pop(page_id)

        def there(page_id: uuid.UUID, seen: Iterable[uuid.UUID]) -> None:
            waiting[page_id].difference_update(seen)
            if not waiting[page_id]:
                del waiting[page_id]

        # From where it costs least to look: most are found before a text has to be opened.
        rows = await self.session.execute(
            select(DatabaseRow.id, DatabaseRow.database_id, DatabaseRow.values).where(
                matches_ids(DatabaseRow.id, list(waiting))
            )
        )
        for row in rows.all():
            table = await self._table(row.database_id)
            held = (row.values.get(key) or () for key in table.files)
            there(row.id, uuids(itertools.chain.from_iterable(held)))
        texts = select(Page.id, Page.state).where(
            Page.workspace_id == self.workspace_id, matches_ids(Page.id, list(waiting))
        )
        for row in await self.session.execute(texts):
            there(row.id, recount_traits.files_in(recount_traits.read(row.state)[1]))
        said: dict[uuid.UUID, set[uuid.UUID]] = {}
        comments = (
            select(CommentThread.target_id, Comment.body)
            .join(Comment, Comment.thread_id == CommentThread.id)
            .where(
                CommentThread.workspace_id == self.workspace_id,
                CommentThread.target_type == "page",
                matches_ids(CommentThread.target_id, list(waiting)),
                Comment.deleted_at.is_(None),
            )
        )
        for row in await self.session.execute(comments):
            said.setdefault(row.target_id, set()).update(recount_traits.files_in(row.body))
        for page_id, seen in said.items():
            there(page_id, seen)
        return set(itertools.chain.from_iterable(waiting.values())), in_trash


async def _stored(key: str) -> str | None:
    digest = hashlib.sha256()
    try:
        async for chunk in await get_storage().open(key):
            digest.update(chunk)
    except BlobNotFound:
        return None
    return digest.hexdigest()


def _signed(
    names: Mapping[str, Any] | None, **accounts: uuid.UUID | None
) -> dict[str, tuple[uuid.UUID | None, str | None]]:
    """Who something says it is of. ``names``: of those who have no account (``Page.origin``)."""
    return {role: (id, (names or {}).get(role)) for role, id in accounts.items()}


def text_of(state: bytes | None) -> str:
    return recount_traits.read(state)[0]


def comment_text(body: list[dict[str, Any]] | None) -> str:
    """The text of a comment as it is stored. A person or a page it mentions is only an id."""
    return "".join(
        node["text"] if node.get("type") == "text" else "\n" if node["type"] == "hardBreak" else " "
        for node in body or ()
    )


def change_text(items: Iterable[Mapping[str, Any]]) -> str:
    """What the history of a row says of one edit."""
    return "\n".join(
        " ".join(filter(None, (item["field"], item.get("old"), item.get("new")))) for item in items
    )


def joined(parts: Iterable[str]) -> str:
    """A comment that is in several, as one text."""
    return "\n".join(parts)


__all__ = [
    "TOP",
    "At",
    "Directory",
    "Door",
    "Element",
    "Found",
    "Here",
    "Who",
    "change_text",
    "comment_text",
    "confluence",
    "joined",
    "text_of",
    "told",
]
