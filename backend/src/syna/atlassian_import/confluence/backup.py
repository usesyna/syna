"""Reading the XML backup of Confluence Server or Data Center, of a whole site or of one space.

The archive has ``entities.xml``, a dump of the tables of Confluence: one ``<object>`` for each
row, in any order, that names the others by class and id. ``exportDescriptor.properties`` says
what was exported and when, and ``attachments/<page>/<attachment>/<version>`` has the files.
Versions differ in what they write: up to 8.2 collections and an empty tag for no value, from
8.3 almost no collections and nothing for no value, before 5.2 user names where the others have
keys, before 5.7 another class for attachments. All are read by the same code: a link is taken
from the side that has it.

:func:`open_backup` reads the XML once, puts the rows in the index (``archive.Index``) and puts
them in order: the versions under their page, the tree of each space, who is in each group, who
a page is kept for. Everything after is a query.

Who may read is never widened: what the backup does not say opens nothing, and is told. Where
it says less than Confluence knew:

* somebody or something the reader does not understand is a holder of kind ``unknown``;
* a page under one that is not carried (in the trash, in another space) keeps the restrictions
  it had from there; under one that is not in the backup of a space it is kept for ``unknown``,
  because that page may have been restricted and left out for this;
* a page that does not say whether it is published, a draft or in the trash is kept for
  ``unknown``;
* an account that could not come in (inactive, of a directory that is off, without the
  permission to use Confluence), or that is not said to be able to, is an inactive person;
* groups in groups count where their directory says so, or whoever opens the backup does.

One thing is read the other way, because the backup of a space never says it: its people are
active (``person.status_assumed``), and whoever brings it in is asked whether they were.

What is not carried is in :meth:`ConfluenceBackup.lost`. An entry stands for one thing, named by
its subject (``page:123``), or for many of a kind, and then its detail has a ``count``.
"""

import html
import itertools
import json
import os
import re
import zlib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta, tzinfo
from datetime import timezone as fixed_zone
from typing import IO, Any
from zoneinfo import ZoneInfo

from syna.atlassian_import.archive import (
    LIMITS,
    Archive,
    ArchiveRejected,
    Damaged,
    Element,
    Index,
    Limits,
    Progress,
    Source,
    elements,
    fingerprint,
    open_archive,
)
from syna.atlassian_import.model import (
    Attachment,
    Content,
    Grant,
    Group,
    Holder,
    HolderKind,
    Lost,
    PageComment,
    PageTemplate,
    Person,
    Restriction,
    Space,
    Text,
    Version,
)

__all__ = ["Aside", "ConfluenceBackup", "open_backup"]

# Columns without a type keep what they are given: an id is a number when it looks like one.
_SCHEMA = """
-- reader 5: change this number with anything that changes what is in the tables
CREATE TABLE person (key TEXT PRIMARY KEY, name TEXT, lower TEXT, email TEXT);
CREATE TABLE mention (mark TEXT PRIMARY KEY, name TEXT);
CREATE TABLE account (id PRIMARY KEY, name TEXT, lower TEXT, display TEXT, email TEXT,
    active INTEGER, directory);
CREATE TABLE crowd_group (id PRIMARY KEY, name TEXT, lower TEXT, active INTEGER, directory);
CREATE TABLE membership (parent, account, child);
CREATE TABLE space (id PRIMARY KEY, key TEXT, name TEXT, personal INTEGER, archived INTEGER,
    home, description, at TEXT, by TEXT);
CREATE TABLE permission (id PRIMARY KEY, space, type TEXT, kind TEXT, value TEXT);
CREATE TABLE content (id PRIMARY KEY, class TEXT, space, title TEXT, parent, position INTEGER,
    version INTEGER, status TEXT, original, container_class TEXT, container, at TEXT, by TEXT,
    changed_at TEXT, changed_by TEXT, note TEXT,
    -- "current", "version", "deleted_version", "draft", "trash", "unknown"; of a page and post
    -- the place in its space, and the page it stands under.
    state TEXT, place INTEGER, under);
CREATE TABLE body (id PRIMARY KEY, content, kind INTEGER, data);
CREATE TABLE property (id PRIMARY KEY, owner, name TEXT, value TEXT);
CREATE TABLE owned (owner_class TEXT, owner, list TEXT, id);
CREATE TABLE attachment (id PRIMARY KEY, name TEXT, container_class TEXT, container,
    version INTEGER, status TEXT, original, media_type TEXT, size INTEGER, at TEXT, by TEXT,
    note TEXT, state TEXT, path TEXT, apart INTEGER);
CREATE TABLE stored (attachment, version INTEGER, path TEXT, apart INTEGER, used INTEGER);
CREATE TABLE permission_set (id PRIMARY KEY, content, mode TEXT);
CREATE TABLE set_holder (id PRIMARY KEY, permission_set, mode TEXT, kind TEXT, value TEXT);
CREATE TABLE label (id PRIMARY KEY, name TEXT, prefix TEXT);
CREATE TABLE labelling (id PRIMARY KEY, label, class TEXT, content);
CREATE TABLE template (id PRIMARY KEY, space, name TEXT, description TEXT, kind INTEGER, data,
    original);
-- What is made of the rows above.
CREATE TABLE who (key TEXT PRIMARY KEY, username TEXT, name TEXT, email TEXT, active INTEGER);
CREATE TABLE barred (key TEXT PRIMARY KEY);
CREATE TABLE usable (account PRIMARY KEY, key TEXT);
CREATE TABLE closure (top, inner_group, followed INTEGER);
CREATE TABLE known_group (lower TEXT PRIMARY KEY, name TEXT, known INTEGER);
CREATE TABLE group_member (lower TEXT, key TEXT, PRIMARY KEY (lower, key)) WITHOUT ROWID;
CREATE TABLE kept (content, mode TEXT, permission_set);
CREATE TABLE lost (code TEXT, subject TEXT, detail TEXT, severity TEXT);
"""
# Made when everything is in: it is faster, and putting in order needs them.
_INDEXES = """
CREATE INDEX content_original ON content (original) WHERE original IS NOT NULL;
CREATE INDEX content_container ON content (container) WHERE container IS NOT NULL;
CREATE INDEX content_space ON content (space, class);
CREATE INDEX body_content ON body (content);
CREATE INDEX property_owner ON property (owner, name);
CREATE INDEX attachment_container ON attachment (container);
CREATE INDEX attachment_original ON attachment (original) WHERE original IS NOT NULL;
CREATE INDEX stored_attachment ON stored (attachment, version, apart);
CREATE INDEX stored_path ON stored (path);
CREATE INDEX set_content ON permission_set (content);
CREATE INDEX holder_set ON set_holder (permission_set);
CREATE INDEX holder_value ON set_holder (kind, value);
CREATE INDEX labelling_content ON labelling (content);
CREATE INDEX membership_parent ON membership (parent);
CREATE INDEX permission_space ON permission (space);
CREATE INDEX permission_value ON permission (kind, value);
CREATE INDEX kept_content ON kept (content);
CREATE INDEX owned_id ON owned (list, id)
"""

# The properties of a content that say something here; the others are counted by name.
_PROPERTIES = frozenset(
    {
        "FILESIZE",
        "MEDIA_TYPE",
        "FILESTORE_ID",
        "inline-marker-ref",
        "inline-original-selection",
        "status",
    }
)
# Of what does not name its owner itself: the table, the column, the collection the owner has,
# and which owners. Templates, and attachments before 5.7, have a numbering of their own: their
# ids are those of pages too.
_ANY = "owner_class IS NOT NULL"
_NO_FILE = "owner_class != 'Attachment'"
_OWNED = (
    ("property", "owner", "contentProperties", _ANY),
    ("body", "content", "bodyContents", _ANY),
    ("content", "parent", "children", _ANY),
    ("content", "parent", "childrens", _ANY),
    ("content", "original", "historicalVersions", _NO_FILE),
    ("content", "container", "comments", _ANY),
    ("attachment", "container", "attachments", _ANY),
    ("attachment", "original", "historicalVersions", "owner_class = 'Attachment'"),
    ("permission_set", "content", "contentPermissionSets", _NO_FILE),
    ("set_holder", "permission_set", "contentPermissions", _ANY),
    ("permission", "space", "permissions", _ANY),
    ("labelling", "content", "labellings", "owner_class NOT IN ('PageTemplate', 'Attachment')"),
)
_LISTS = frozenset(name for _, _, name, _ in _OWNED)
# In place of the id of something that is named in a way that is not understood. It is of nothing,
# and it is not the same as naming nothing.
_NOT_CLEAR = "?"
# Classes that are read and not carried, with the code of each. Any other is "class.unknown".
_NOT_CARRIED: dict[str, tuple[str, str]] = {
    # The pages are read for their links again.
    "OutgoingLink": ("link.derived", "changed"),
    "ReferralLink": ("link.referral", "missing"),
    "TrackbackLink": ("link.referral", "missing"),
    "Notification": ("watch", "missing"),
    "LikeEntity": ("like", "missing"),
    "FavouriteEntity": ("favourite", "missing"),
    "PersonalInformation": ("person.profile", "missing"),
    "GlobalDescription": ("settings", "missing"),
    "BucketPropertySetItem": ("settings", "missing"),
    "InternalUserAttribute": ("person.attribute", "missing"),
    "InternalGroupAttribute": ("group.attribute", "missing"),
    "UserLoginInfo": ("system", "missing"),
    "ConfluenceRememberMeToken": ("system", "missing"),
    "SchedulerClusteredJob": ("system", "missing"),
    "SchedulerRunDetails": ("system", "missing"),
    "AliasedKey": ("system", "missing"),
    "ClusterSafety": ("system", "missing"),
    "JournalEntry": ("system", "missing"),
}
# The permission of the site that lets an account in, and those to administer it, which are not
# documented to: who has only those is told apart.
_CAN_USE = "USECONFLUENCE"
_ADMINISTERS = ("ADMINISTRATECONFLUENCE", "SYSTEMADMINISTRATOR")
# What a permission has besides who holds it.
_PERMISSION_FIELDS = frozenset(
    {
        "type",
        "space",
        "spaceId",
        "owningSet",
        "creator",
        "creatorName",
        "creationDate",
        "lastModifier",
        "lastModifierName",
        "lastModificationDate",
        "hibernateVersion",
        "active",
    }
)
_EVERYONE = {
    "anonymous-users": HolderKind.ANONYMOUS,
    "authenticated-users": HolderKind.LOGGED_IN,
}

# How the text of a body is written, by its number; 1 is what an app kept there.
_FORMATS = {0: "wiki", 1: "plain", 2: "storage"}

# The zones a server writes by their short name. A short name may be of several places: the
# choice is told in ``lost``.
_ZONES = {
    "CET": "Europe/Berlin",
    "CEST": "Europe/Berlin",
    "MET": "Europe/Berlin",
    "MEST": "Europe/Berlin",
    "WET": "Europe/Lisbon",
    "WEST": "Europe/Lisbon",
    "BST": "Europe/London",
    "EET": "Europe/Helsinki",
    "EEST": "Europe/Helsinki",
    "MSK": "Europe/Moscow",
    "TRT": "Europe/Istanbul",
    "EST": "America/New_York",
    "EDT": "America/New_York",
    "CST": "America/Chicago",
    "CDT": "America/Chicago",
    "MST": "America/Denver",
    "MDT": "America/Denver",
    "PST": "America/Los_Angeles",
    "PDT": "America/Los_Angeles",
    "BRT": "America/Sao_Paulo",
    "IST": "Asia/Kolkata",
    "SGT": "Asia/Singapore",
    "HKT": "Asia/Hong_Kong",
    "JST": "Asia/Tokyo",
    "KST": "Asia/Seoul",
    "AEST": "Australia/Sydney",
    "AEDT": "Australia/Sydney",
    "NZST": "Pacific/Auckland",
    "NZDT": "Pacific/Auckland",
}
_MONTHS = "JanFebMarAprMayJunJulAugSepOctNovDec"
# The first line of the descriptor: "#Tue May 10 17:04:43 CEST 2016".
_WRITTEN = re.compile(
    r"#\w{3} (?P<month>\w{3}) (?P<day>\d\d) (?P<time>\d\d:\d\d:\d\d) (?P<zone>\S+) (?P<year>\d{4})"
)
_OFFSET = re.compile(r"(?:GMT|UTC)?([+-])(\d\d):?(\d\d)")
_DATE = re.compile(r"(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d):(\d\d)(?:\.(\d{1,9}))?")

_FILE = re.compile(r"(?:^|/)(\d{1,18})/(\d{1,18})/(\d{1,9})$")
# As a server from 8.1 keeps them on its own disk.
_FILE_V4 = re.compile(r"(?:^|/)(\d{1,18})/\1\.(\d{1,9})$")
_BASE_URL = re.compile(r"<baseUrl>\s*([^<\s]+)\s*</baseUrl>")
# Marks a user name where a key belongs, until it is known whose it is. No key starts so.
_MARK = "\x01"
_DIGITS = re.compile(r"(\d+)")
_WORD = re.compile(r"[A-Za-z_]+(?:-[A-Za-z_]+)*")
# Names of one kind of thing are counted apart up to here, the others together.
_MAX_NAMES, _LONGEST_NAME = 300, 200
# A small backup can be made to ask for a lot: what is held whole in memory has a limit, and so
# has what one row multiplies. Past these the backup is refused, whole: read in part, it could
# open something to more people than it was open to.
#
# Characters of an id, and of any text that is not one somebody wrote on a page.
_LONGEST_ID, _LONGEST_TEXT = 1_000, 2**16
# Rows of a kind that are held together, those of one page or one space, and all their text.
_MOST_ROWS, _MOST_TEXT = 1_000_000, 2**28
_MOST_LABELS = 100_000
_MOST_DIRECTORIES, _MOST_MAPPINGS = 1_000, 10_000
# Groups in groups may name who is in them this many times more than the backup does.
_NESTED_TIMES = 20
# What the holders of restrictions may weigh that are kept at hand, as many pages share them.
_SHARED = 200_000
# Of a title, for the order of the pages: Confluence has no longer ones. And how many of the
# numbers in it count as numbers.
_TITLE, _NUMBERS = 255, 10


def _too_much() -> ArchiveRejected:
    return ArchiveRejected(
        "atlassian_import.xml_too_complex", "The backup declares more than any Confluence can hold"
    )


def _id(value: str | None) -> int | str | None:
    """An id as the index has it: a number, or the text when it is something else."""
    if value is None:
        return None
    value = value.strip()
    if len(value) > _LONGEST_ID:
        raise _too_much()
    if value.isascii() and value.isdigit() and len(value) <= 18 and str(int(value)) == value:
        return int(value)
    return value or None


def _yes(value: str | None) -> bool | None:
    """None when it is not said, which is never a yes."""
    return {"true": True, "false": False}.get((value or "").strip().lower())


def _int(value: str | None) -> int | None:
    try:
        number = int(value) if value is not None and len(value) < 20 else None
    except ValueError:
        return None
    return number if number is None or abs(number) < 2**62 else None


def _pack(text: str) -> str | bytes:
    # The end of a CDATA in a text has a space in the XML, to stay in the CDATA around it.
    text = text.replace("]] >", "]]>")
    return text if len(text) < 200 else zlib.compress(text.encode(), 1)


def _unpack(data: str | bytes) -> str:
    return data if isinstance(data, str) else zlib.decompress(data).decode()


def _by_title(title: str | None) -> tuple[Any, ...]:
    """Titles as people order them: "Step 9" before "Step 10", whatever the case."""
    parts = _DIGITS.split((title or "")[:_TITLE].casefold(), _NUMBERS)
    # Words and numbers take turns, so a word is only ever compared with a word.
    return tuple(int(part) if place % 2 else part for place, part in enumerate(parts))


class _Object:
    """A row of the source: its properties by name, and its collections."""

    __slots__ = ("cls", "fields", "id", "lists")

    def __init__(self, element: Element) -> None:
        self.cls = element.get("class") or ""
        self.id: str | None = None
        self.fields: dict[str, Element] = {}
        self.lists: dict[str, Element] = {}
        for child in element.children:
            name = child.get("name") or ""
            if child.name == "property":
                self.fields[name] = child
            elif child.name == "collection":
                self.lists[name] = child
            elif child.name == "id":
                self.id = child.text

    def text(self, name: str) -> str | None:
        text = self.whole(name)
        if text is not None and len(text) > _LONGEST_TEXT:
            raise _too_much()
        return text

    def whole(self, name: str) -> str | None:
        """A text that may be of any length."""
        field = self.fields.get(name)
        return None if field is None else field.text

    def first(self, *names: str) -> str | None:
        """The first of these that has a text: two versions call the same thing differently."""
        for name in names:
            if text := self.text(name):
                return text
        return None

    def says(self, name: str) -> bool:
        """Whether there is a value at all, also one that is not understood."""
        field = self.fields.get(name)
        return field is not None and (field.text is not None or bool(field.children))

    def ref(self, name: str) -> tuple[str, int | str] | None:
        """The class and the id of another object."""
        field = self.fields.get(name)
        found = None if field is None else _id(field.text_in("id"))
        return None if found is None else (field.get("class") or "", found)

    def ref_id(self, name: str) -> int | str | None:
        found = self.ref(name)
        return None if found is None else found[1]

    def link(self, name: str) -> int | str | None:
        """As :meth:`ref_id`, for what being without it would open: a page without the page
        above, a version without its page."""
        found = self.ref_id(name)
        return _NOT_CLEAR if found is None and self.says(name) else found

    def map(self, name: str) -> dict[str, str]:
        found = self.lists.get(name)
        children = found.children if found is not None else ()
        return {child.get("name") or "": child.text or "" for child in children}


# The one directory of a server that had none.
_OLD = "old"


class _Directory:
    """Where accounts are: a list of the server itself, an LDAP, a Crowd."""

    def __init__(self, active: bool | None, attributes: dict[str, str]) -> None:
        self.active = active
        # Whether groups in groups count; None when the backup does not say.
        self.nested = _yes(attributes.get("useNestedGroups"))
        off = _yes(attributes.get("ldap.nestedgroups.disabled"))
        if self.nested is None and off is not None:
            self.nested = not off


class _Loader:
    """Puts the objects in the index, as they come."""

    def __init__(self, index: Index) -> None:
        self.index = index
        self.add = index.add
        # What is read and not carried: code to subject and severity to how many.
        self.counts: dict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
        self.base_url: str | None = None
        self.unnamed = 0
        # A server has a few of these.
        self.directories: dict[Any, _Directory] = {}
        self.mappings: dict[Any, Any] = {}
        # The directories of Confluence itself, in order, and whether their groups count together.
        self.application: tuple[bool, list[Any]] = (False, [])
        self.readers: dict[str, Callable[[_Object], None]] = {
            "ConfluenceUserImpl": self._person,
            "InternalUser": self._account,
            "InternalGroup": self._group,
            "HibernateMembership": self._membership,
            "DirectoryImpl": self._directory,
            "DirectoryMapping": self._mapping,
            "ApplicationImpl": self._application,
            "DefaultHibernateUser": self._old_account,
            "DefaultHibernateGroup": self._old_group,
            "Space": self._space,
            "SpacePermission": self._permission,
            "Page": self._content,
            "BlogPost": self._content,
            "Comment": self._content,
            "Draft": self._content,
            "SpaceDescription": self._content,
            "CustomContentEntityObject": self._content,
            "BodyContent": self._body,
            "ContentProperty": self._property,
            "Attachment": self._attachment,
            "ContentPermissionSet": self._set,
            "ContentPermission": self._set_holder,
            "Label": self._label,
            "Labelling": self._labelling,
            "PageTemplate": self._template,
            "ConfluenceBandanaRecord": self._setting,
            "User2ContentRelationEntity": self._relation,
        }

    def lose(self, code: str, subject: str, severity: str = "missing", /, **detail: Any) -> None:
        self.add("lost", (code, subject, json.dumps(detail), severity))

    def count(self, code: str, subject: str, severity: str = "missing", number: int = 1) -> None:
        counts = self.counts[code]
        subject = subject[:_LONGEST_NAME]
        if (subject, severity) not in counts and len(counts) >= _MAX_NAMES:
            subject = "other"
        counts[subject, severity] += number

    def skim(self, _: str, attributes: dict[str, str], __: tuple[Element, ...]) -> bool:
        return attributes.get("class") not in self.readers

    def read(self, element: Element) -> None:
        cls = element.get("class") or ""
        reader = self.readers.get(cls) if element.name == "object" else None
        if reader is None:
            code, severity = _NOT_CARRIED.get(cls, ("class.unknown", "missing"))
            if code == "class.unknown" and ("Permission" in cls or "Restriction" in cls):
                # It may keep somebody out of something.
                code = "permission.unknown_class"
            self.count(code, f"class:{cls or element.name}", severity)
            return
        found = _Object(element)
        if found.id is None and cls == "ContentPermissionSet":
            # Without it the page would be open to everybody.
            self.unnamed += 1
            found.id = f"no-id:{self.unnamed}"
        if found.id is None:
            self.count("object.unreadable", f"class:{cls}")
            return
        reader(found)
        for name, collection in found.lists.items():
            if name in _LISTS:
                for child in collection.children:
                    if (inner := _id(child.text_in("id"))) is not None:
                        self.add("owned", (cls, _id(found.id), name, inner))

    # --- People ---

    def _user(self, found: _Object, name: str) -> str | None:
        """The key of who did something, or a mark with their name."""
        if (key := found.ref_id(name)) is not None:
            return str(key)
        return self._named(found.text(f"{name}Name"))

    def _named(self, username: str | None) -> str | None:
        if not username:
            return None
        mark = _MARK + username.lower()
        self.add("mention", (mark, username))
        return mark

    def _person(self, found: _Object) -> None:
        name = found.text("name")
        lower = found.text("lowerName") or (name.lower() if name else None)
        self.add("person", (found.id, name, lower, found.text("email")))

    def _account(self, found: _Object) -> None:
        name = found.first("name", "lowerName")
        if name is None:
            self.count("object.unreadable", "class:InternalUser")
            return
        row = (_id(found.id), name, name.lower(), found.text("displayName"))
        active = _yes(found.text("active"))
        directory = found.ref_id("directory")
        self.add("account", (*row, found.text("emailAddress"), active, directory))

    def _group(self, found: _Object) -> None:
        name = found.first("name", "lowerName")
        kind = found.text("type")
        if name is None or (kind and kind != "GROUP"):
            self.count("group.role", "class:InternalGroup")
            return
        active = _yes(found.text("active")) if kind else None
        row = (_id(found.id), name, name.lower(), active, found.ref_id("directory"))
        self.add("crowd_group", row)

    def _membership(self, found: _Object) -> None:
        parent = found.ref_id("parentGroup")
        account, child = found.ref_id("userMember"), found.ref_id("groupMember")
        if parent is None or (account is None and child is None):
            self.count("object.unreadable", "class:HibernateMembership")
            return
        self.add("membership", (parent, account, child))

    def _directory(self, found: _Object) -> None:
        active = _yes(found.text("active"))
        self.directories[_id(found.id)] = _Directory(active, found.map("attributes"))
        if len(self.directories) > _MOST_DIRECTORIES:
            raise _too_much()

    def _mapping(self, found: _Object) -> None:
        self.mappings[_id(found.id)] = found.ref_id("directory")
        if len(self.mappings) > _MOST_MAPPINGS:
            raise _too_much()

    def _application(self, found: _Object) -> None:
        if found.text("name") != "crowd-embedded":
            return
        listed = found.lists.get("directoryMappings")
        order = [_id(child.text_in("id")) for child in listed.children] if listed else []
        together = _yes(found.map("attributes").get("aggregateMemberships")) is True
        self.application = (together, order)

    def _old_account(self, found: _Object) -> None:
        # Before 3.5, when the server kept its accounts by itself: no directories, no groups in
        # groups, and an account could not be turned off.
        self.directories[_OLD] = _Directory(True, {})
        if name := found.text("name"):
            row = (f"old:{found.id}", name, name.lower(), found.text("fullName"))
            self.add("account", (*row, found.text("email"), True, _OLD))

    def _old_group(self, found: _Object) -> None:
        if name := found.text("name"):
            self.add("crowd_group", (f"old:{found.id}", name, name.lower(), True, _OLD))
            members = found.lists.get("localMembers")
            for child in members.children if members is not None else ():
                if (member := child.text_in("id")) is not None:
                    self.add("membership", (f"old:{found.id}", f"old:{member}", None))

    # --- Permissions ---

    def _holder(self, found: _Object, group: str, nobody: HolderKind) -> tuple[str, str | None]:
        """Who holds a permission. ``nobody``: what it means when no one is named."""
        holders = (group, "userSubject", "userName", "allUsersSubject")
        named = [name for name in holders if found.says(name)]
        if len(named) != 1:
            strange = any(
                found.says(name)
                for name in found.fields
                if name not in _PERMISSION_FIELDS and name not in holders
            )
            return (HolderKind.UNKNOWN if named or strange else nobody), None
        if named[0] == "userSubject":
            key = found.ref_id("userSubject")
            return (HolderKind.UNKNOWN, None) if key is None else (HolderKind.USER, str(key))
        value = found.text(named[0])
        if not value:
            return HolderKind.UNKNOWN, None
        if named[0] == "userName":
            return HolderKind.USER, self._named(value)
        if named[0] == "allUsersSubject":
            kind = _EVERYONE.get(value, HolderKind.UNKNOWN)
            return kind, value if kind is HolderKind.UNKNOWN else None
        return HolderKind.GROUP, value

    def _permission(self, found: _Object) -> None:
        if found.says("active") and not _yes(found.text("active")):
            self.count("permission.off", "class:SpacePermission")
            return
        kind, value = self._holder(found, "group", HolderKind.ANONYMOUS)
        if kind == HolderKind.ANONYMOUS and not found.says("allUsersSubject"):
            # Naming nobody means everybody. A backup that writes what is empty writes it here
            # too: when it is not there, something is missing, and it may be who.
            writes_empty = any(
                one.text is None and not one.children for one in found.fields.values()
            )
            if writes_empty and "group" not in found.fields:
                kind = HolderKind.UNKNOWN
        space = found.link("space")
        if space is None:
            space = _id(found.text("spaceId"))
        self.add("permission", (_id(found.id), space, found.text("type") or "", kind, value))

    def _set(self, found: _Object) -> None:
        mode = (found.text("type") or "").lower()
        self.add("permission_set", (_id(found.id), found.ref_id("owningContent"), mode))

    def _set_holder(self, found: _Object) -> None:
        kind, value = self._holder(found, "groupName", HolderKind.UNKNOWN)
        mode = (found.text("type") or "").lower()
        self.add("set_holder", (_id(found.id), found.ref_id("owningSet"), mode, kind, value))

    # --- Contents ---

    def _space(self, found: _Object) -> None:
        key = found.first("key", "lowerKey")
        if key is None:
            self.lose("space.unreadable", f"space:{found.id}")
            return
        personal = found.text("spaceType") == "personal" or key.startswith("~")
        archived = (found.text("spaceStatus") or "").upper() == "ARCHIVED"
        self.add(
            "space",
            (
                _id(found.id),
                key,
                found.text("name") or key,
                personal,
                archived,
                found.ref_id("homePage"),
                found.ref_id("description"),
                found.text("creationDate"),
                self._user(found, "creator"),
            ),
        )

    @staticmethod
    def _original(found: _Object) -> int | str | None:
        """The current one, of what is an earlier version or a draft of something."""
        original = found.link("originalVersion")
        if original is None:
            original = _id(found.text("originalVersionId"))
        return None if original == _id(found.id) else original

    def _content(self, found: _Object) -> None:
        container = found.ref("containerContent") or found.ref("owner") or (None, None)
        original = self._original(found)
        note = found.whole("versionComment")
        if note is not None and len(note) > _LONGEST_TEXT:
            note = note[:_LONGEST_TEXT]
            self.lose("body.cut", f"content:{_id(found.id)}")
        if found.cls == "CustomContentEntityObject" and original is None:
            self.count("content.of_app", f"app:{found.text('pluginModuleKey') or '?'}")
        space = found.link("space")
        parent = found.link("parent")
        if parent is None and (above := found.lists.get("ancestors")) and above.children:
            # It has pages above and does not say which one is the nearest.
            self.add("owned", (found.cls, _id(found.id), "ancestors", None))
        self.add(
            "content",
            (
                _id(found.id),
                found.cls,
                _id(found.text("spaceId")) if space is None else space,
                found.text("title"),
                parent,
                _int(found.text("position")),
                _int(found.text("version")),
                found.text("contentStatus"),
                original,
                *container,
                found.text("creationDate"),
                self._user(found, "creator"),
                found.text("lastModificationDate"),
                self._user(found, "lastModifier"),
                note,
                *(None, None, None),
            ),
        )

    def _body(self, found: _Object) -> None:
        field = found.fields.get("body")
        content = found.ref_id("content")
        if field is not None and field.cut:
            self.lose("body.cut", f"content:{content}")
        text = field.text if field is not None else None
        kind = _int(found.text("bodyType"))
        self.add("body", (_id(found.id), content, kind, _pack(text or "")))

    def _property(self, found: _Object) -> None:
        name = found.text("name") or ""
        if name not in _PROPERTIES:
            word = _WORD.match(name)
            self.count("property", f"property:{word[0] if word else '?'}", "changed")
            return
        value = found.first("stringValue", "longValue")
        self.add("property", (_id(found.id), found.ref_id("content"), name, value))

    def _attachment(self, found: _Object) -> None:
        container = found.ref("containerContent") or found.ref("content") or (None, None)
        self.add(
            "attachment",
            (
                _id(found.id),
                found.first("fileName", "title"),
                *container,
                _int(found.first("attachmentVersion", "version")),
                found.text("contentStatus"),
                self._original(found),
                found.text("contentType"),
                _int(found.text("fileSize")),
                found.first("lastModificationDate", "creationDate"),
                self._user(found, "lastModifier") or self._user(found, "creator"),
                found.first("comment", "versionComment"),
                *(None, None, None),
            ),
        )

    def _label(self, found: _Object) -> None:
        prefix = found.text("namespace") or "global"
        self.add("label", (_id(found.id), found.text("name"), prefix))

    def _labelling(self, found: _Object) -> None:
        cls, content = found.ref("content") or (None, None)
        of_page = not found.says("pageTemplate") and cls not in ("PageTemplate", "Attachment")
        if content is None and (found.text("labelableType") or "CONTENT") == "CONTENT":
            content = _id(found.text("labelableId"))
        if not of_page:
            content = None
        self.add("labelling", (_id(found.id), found.ref_id("label"), cls, content))

    def _template(self, found: _Object) -> None:
        text = found.whole("content") or ""
        # One that is of no space is of the whole site.
        row = (_id(found.id), found.link("space"), found.text("name") or "")
        kind = _int(found.text("bodyType"))
        original = found.ref_id("originalVersionPageTemplate")
        self.add("template", (*row, found.text("description"), kind, _pack(text), original))

    def _setting(self, found: _Object) -> None:
        if (found.text("context"), found.text("key")) == (
            "_GLOBAL",
            "atlassian.confluence.settings",
        ):
            # XML in a text of the XML. One value is taken by its place: the rest is not parsed.
            match = _BASE_URL.search((found.whole("value") or "")[: 2**20])
            url = html.unescape(match[1]).rstrip("/") if match else ""
            self.base_url = url if url.startswith(("http://", "https://")) else None
        self.count("settings", "class:ConfluenceBandanaRecord")

    def _relation(self, found: _Object) -> None:
        name = found.text("relationName") or "?"
        self.count("favourite" if name == "favourite" else "relation", f"relation:{name}")


# How the name of a restriction begins that stands for what the backup does not say.
_NOT_THERE = "not-there:"


class _Settler:
    """Puts in order what is in the index, and writes what is not carried."""

    def __init__(
        self,
        loader: _Loader,
        archive: Archive,
        apart: Archive | None,
        nested_groups: bool | None,
    ) -> None:
        self.loader = loader
        self.nested_groups = nested_groups
        self.index = loader.index
        self.archive = archive
        self.apart = apart
        self.lose = loader.lose
        self.count = loader.count
        self.root = ""
        self.spent = self.most = 0

    def settle(self, scope: str, root: str, *, whole: bool) -> None:
        """``whole``: the backup says that it is of all the site."""
        self.root = root
        self._list_files(root)
        self.index.script(_INDEXES)
        self._find_owners()
        self._refuse_too_much()
        self._settle_people(scope)
        self._settle_versions()
        self._settle_restrictions()
        self._settle_trees(whole)
        self._settle_attachments()
        self._tell_pages()
        self._tell_comments()
        self._tell_attachments()
        self._tell_labels()
        self._tell_spaces()
        self._tell_people()
        self._tell_files(root)
        for code, counts in sorted(self.loader.counts.items()):
            for (subject, severity), number in sorted(counts.items()):
                self.lose(code, subject, severity, count=number)
        for table in ("owned", "mention", "account", "crowd_group", "membership", "usable"):
            self.index.run(f"DROP TABLE {table}")
        self.index.run("CREATE INDEX content_place ON content (space, place) WHERE place NOT NULL")

    def _list_files(self, root: str) -> None:
        for apart, archive in enumerate((self.archive, self.apart)):
            if archive is None:
                continue
            for path, _ in archive.paths("" if apart else f"{root}attachments/"):
                if match := _FILE.search(path):
                    found = (int(match[2]), int(match[3]))
                elif match := _FILE_V4.search(path):
                    found = (int(match[1]), int(match[2]))
                else:
                    continue
                self.index.add("stored", (*found, path, apart, 0))

    def _find_owners(self) -> None:
        """What does not say what it is of is found in the collections of what has it."""
        run = self.index.run
        for table, column, name, whose in _OWNED:
            also = ", container_class = owned.owner_class" if column == "container" else ""
            run(
                f"UPDATE {table} SET {column} = owned.owner{also} FROM owned"
                f" WHERE owned.list = '{name}' AND owned.id = {table}.id AND owned.{whose}"
                f" AND {table}.{column} IS NULL"
            )
        run(
            f"UPDATE content SET parent = '{_NOT_CLEAR}' WHERE parent IS NULL"
            " AND id IN (SELECT owner FROM owned WHERE list = 'ancestors')"
        )
        for table in ("content", "attachment"):
            run(f"UPDATE {table} SET original = NULL WHERE original = id")
            # A version of a version is one of the page.
            for _ in range(10):
                moved = run(
                    f"UPDATE {table} SET original = above.original FROM {table} AS above"
                    f" WHERE above.id = {table}.original AND above.original IS NOT NULL"
                    f" AND above.original != {table}.id"
                )
                if not moved:
                    break
        # An answer that names only the comment it answers. Each time it looks twice as far up:
        # those that answer each other in a ring would go on for ever.
        run("CREATE TABLE answer (id PRIMARY KEY, above)")
        run(
            "INSERT INTO answer SELECT id, parent FROM content"
            " WHERE class = 'Comment' AND container IS NULL AND parent IS NOT NULL"
        )
        for _ in range(30):
            moved = run(
                "UPDATE answer SET above = further.above FROM answer AS further"
                " WHERE further.id = answer.above"
            )
            if not moved:
                break
        run(
            "UPDATE content SET container = above.container,"
            " container_class = above.container_class FROM answer"
            " JOIN content AS above ON above.id = answer.above"
            " WHERE content.id = answer.id AND above.container IS NOT NULL"
        )
        run("DROP TABLE answer")
        # What names an earlier version of a page is of the page.
        for table in ("content", "attachment"):
            run(
                f"UPDATE {table} SET container = above.original FROM content AS above"
                f" WHERE above.id = {table}.container AND above.original IS NOT NULL"
                " AND lower(coalesce(above.status, '')) != 'draft'"
                f" AND {table}.container_class IS NOT 'Attachment'"
            )

    def _refuse_too_much(self) -> None:
        """Before anything is held in memory: how much of it there is."""
        # Those on the files of a page come with its own, with the name of the file.
        comments = (
            "content AS one LEFT JOIN attachment"
            " ON one.container_class = 'Attachment' AND attachment.id = one.container"
            " WHERE one.class = 'Comment' AND one.container IS NOT NULL"
            " GROUP BY coalesce(attachment.container, one.container)"
        )
        labels = (
            "labelling JOIN label ON label.id = labelling.label WHERE content IS NOT NULL"
            " GROUP BY content"
        )
        for columns, held, most in (
            ("id name lower display email", "account", _MOST_ROWS),
            ("key name lower email", "person", _MOST_ROWS),
            ("mark name", "mention", _MOST_ROWS),
            ("id name lower", "crowd_group", _MOST_ROWS),
            ("parent child", "membership WHERE child IS NOT NULL", _MOST_ROWS),
            ("type value", "permission GROUP BY space", _MOST_ROWS),
            ("value", "set_holder GROUP BY permission_set", _MOST_ROWS),
            ("label.name", labels, _MOST_LABELS),
            ("one.at one.by one.changed_at attachment.name", comments, _MOST_ROWS),
        ):
            text = " + ".join(f"total(length({column}))" for column in columns.split())
            if self.index.one(
                f"SELECT 1 FROM (SELECT count(*) AS number, {text} AS size FROM {held})"
                " WHERE number > ? OR size > ? LIMIT 1",
                (most, _MOST_TEXT),
            ):
                raise _too_much()

    def spend(self, number: int) -> None:
        """Counts what pages that are not carried give to those below them: the sets, and the
        pages gone through."""
        self.spent += number
        if self.spent > self.most:
            raise _too_much()

    # --- People and groups ---

    def _asked(self) -> tuple[dict[Any, int], bool, bool]:
        """The directories that are asked for an account, in order; whether the groups of all of
        them count together; whether the backup says the order."""
        mappings = self.loader.mappings
        together, order = self.loader.application
        said = bool(order) and all(one in mappings for one in order)
        asked = [mappings[one] for one in order if one in mappings]
        asked = asked or list(mappings.values()) or list(self.loader.directories)
        on = {one for one, directory in self.loader.directories.items() if directory.active}
        asked = [one for one in dict.fromkeys(asked) if one in on]
        return {one: rank for rank, one in enumerate(asked)}, together, said or len(asked) < 2

    def _settle_people(self, scope: str) -> None:
        index = self.index
        asked, together, in_order = self._asked()
        clear = {one for one, known in self.loader.directories.items() if known.active is not None}
        not_said: Counter[str] = Counter()
        # Of accounts with the same name the first directory that has it decides.
        accounts: dict[str, tuple[int, Any, str, str | None, str | None, bool]] = {}
        usable: list[tuple[Any, str]] = []
        same_name = 0
        unclear: set[str] = set()
        for account, name, lower, display, email, active, directory in index.rows(
            "SELECT id, name, lower, display, email, active, directory FROM account ORDER BY id"
        ):
            rank = asked.get(directory)
            if rank is not None:
                usable.append((account, lower))
                not_said["reason:active"] += active is None
            else:
                # Of no directory, of one the backup does not have, or that may be off.
                not_said["reason:directory"] += directory not in clear
            on = bool(active) and rank is not None
            found = accounts.get(lower)
            place = len(asked) if rank is None else rank
            if found is not None:
                same_name += 1
                if not in_order and max(place, found[0]) < len(asked):
                    # In two directories, and nobody says which one is asked first: active if it
                    # is in both, and in no group.
                    unclear.add(lower)
                    on = on and found[5]
                    accounts[lower] = (*found[:5], on)
            if found is None or place < found[0]:
                accounts[lower] = (place, account, name, display, email, on)
        # The backup of a space has no accounts: it never says who left.
        assumed = scope == "space" and not accounts
        keys: dict[str, str] = {}
        taken: set[str] = set()
        for key, name, lower, email in index.rows(
            "SELECT key, name, lower, email FROM person ORDER BY key"
        ):
            taken.add(key)
            # An account is of one person.
            known = accounts.get(lower) if lower and lower not in keys else None
            if lower:
                keys.setdefault(lower, key)
            if known is not None:
                _, _, own_name, display, own_email, active = known
                username = name or own_name
                index.add("who", (key, username, display or username, own_email or email, active))
            else:
                index.add("who", (key, name or key, name or key, email, assumed))

        def key_for(lower: str) -> str:
            """Of who has no key: the name, unless somebody else has that for a key."""
            keys[lower] = f"name:{lower}" if lower in taken else lower
            return keys[lower]

        for lower, (_, _, name, display, email, active) in accounts.items():
            if lower not in keys:
                index.add("who", (key_for(lower), name, display or name, email, active))
        for mark, name in index.rows("SELECT mark, name FROM mention"):
            if (lower := mark[1:]) not in keys:
                index.add("who", (key_for(lower), name, name, None, assumed))
        self._names_to_keys(keys)
        for account, lower in usable:
            if together or (accounts[lower][1] == account and lower not in unclear):
                index.add("usable", (account, keys[lower]))
        if same_name:
            self.count("person.several_directories", "class:InternalUser", "changed", same_name)
        self._settle_groups()
        not_said["reason:directory_order"] += len(unclear)
        if scope == "site" and accounts:
            self._shut_out(not_said)
        elif not accounts:
            (number,) = index.one("SELECT count(*) FROM who")
            if assumed and number:
                self.count("person.status_assumed", "reason:no_accounts", "changed", number)
            elif number:
                not_said["reason:no_accounts"] += number
                index.run("INSERT INTO barred SELECT key FROM who")
        for reason, number in sorted(not_said.items()):
            if number:
                self.count("person.status_unknown", reason, "changed", number)

    def _names_to_keys(self, keys: dict[str, str]) -> None:
        index = self.index
        if index.one("SELECT 1 FROM mention") is None:
            return
        index.run("CREATE TABLE alias (mark TEXT PRIMARY KEY, key TEXT)")
        for lower, key in keys.items():
            index.add("alias", (_MARK + lower, key))
        for table, column in (
            ("content", "by"),
            ("content", "changed_by"),
            ("attachment", "by"),
            ("space", "by"),
            ("permission", "value"),
            ("set_holder", "value"),
        ):
            index.run(
                f"UPDATE {table} SET {column} = (SELECT alias.key FROM alias"
                f" WHERE alias.mark = {table}.{column})"
                f" WHERE {column} >= char(1) AND {column} < char(2)"
            )
        index.run("DROP TABLE alias")

    def _settle_groups(self) -> None:
        index, run = self.index, self.index.run
        directories = self.loader.directories
        run("INSERT OR IGNORE INTO known_group SELECT lower, name, 1 FROM crowd_group ORDER BY id")
        off = [one for one, directory in directories.items() if not directory.active]
        run(
            f"UPDATE crowd_group SET active = 0 WHERE directory IN ({','.join('?' * len(off))})",
            off,
        )
        self._count_rows(
            "group.status_unknown",
            "class:InternalGroup",
            "crowd_group WHERE active IS NULL",
            "changed",
        )
        inside: dict[Any, list[Any]] = defaultdict(list)
        for parent, child in index.rows(
            "SELECT DISTINCT parent, child FROM membership WHERE child NOT NULL"
        ):
            inside[parent].append(child)
        groups: dict[Any, Any] = {}
        people_in: dict[Any, int] = {}
        if inside:
            groups = dict(index.rows("SELECT id, directory FROM crowd_group WHERE active"))
            people_in = dict(
                index.rows(
                    "SELECT parent, count(*) FROM membership WHERE account NOT NULL GROUP BY parent"
                )
            )
        # One inside the other, each group has the people of all those below: a few rows would
        # say a great many.
        (left,) = index.one("SELECT count(*) FROM membership")
        left = _MOST_ROWS + _NESTED_TIMES * left
        for top, children in inside.items():
            if top not in groups:
                continue
            directory = directories.get(groups[top])
            nested = None if directory is None else directory.nested
            if nested is None:
                # Only who knows that server can say it.
                nested = self.nested_groups
            if nested is False:
                # The rows are there and the server does not follow them.
                self.count(
                    "group.nested_off", "class:HibernateMembership", "changed", len(children)
                )
                continue
            seen, waiting = {top}, list(children)
            left -= len(children)
            while waiting:
                group = waiting.pop()
                if group in seen or group not in groups or groups[group] != groups[top]:
                    continue
                seen.add(group)
                index.add("closure", (top, group, nested is True))
                further = inside.get(group, ())
                waiting += further
                left -= 1 + len(further) + people_in.get(group, 0)
                if left < 0:
                    raise _too_much()
        members = (
            "SELECT top.lower, usable.key FROM membership"
            " JOIN crowd_group AS own ON own.id = membership.parent AND own.active"
            " JOIN account ON account.id = membership.account"
            "  AND account.directory IS own.directory"
            " JOIN usable ON usable.account = account.id"
        )
        inner = (
            f"{members} JOIN closure ON closure.inner_group = own.id"
            " JOIN crowd_group AS top ON top.id = closure.top WHERE followed"
        )
        into = "INSERT OR IGNORE INTO group_member"
        run(f"{into} {members} JOIN crowd_group AS top ON top.id = own.id")
        run(f"{into} {inner} = 1")
        # Who would be in a group if groups in groups counted there.
        people, tops = index.one(
            "SELECT count(DISTINCT key), count(DISTINCT lower)"
            f" FROM (SELECT * FROM ({inner} = 0) EXCEPT SELECT lower, key FROM group_member)"
        )
        if people:
            detail = {"count": people, "groups": tops}
            self.lose("group.nested_unknown", "class:HibernateMembership", "changed", **detail)
        (unused,) = index.one(
            "SELECT count(*) FROM membership WHERE account IS NOT NULL"
            " AND account NOT IN (SELECT account FROM usable)"
        )
        if unused:
            self.count("group.member_not_used", "class:HibernateMembership", "changed", unused)
        # A permission names a group whatever its case: from here on as the group is called.
        # Not with lower() of SQLite, which knows only the letters of English.
        tables = ("permission", "set_holder")
        named = " UNION ".join(f"SELECT value FROM {one} WHERE kind = 'group'" for one in tables)
        run("CREATE TABLE called (value TEXT PRIMARY KEY, lower TEXT)")
        for (value,) in index.rows(named):
            index.add("called", (value, value.lower()))
        run("INSERT OR IGNORE INTO known_group SELECT lower, value, 0 FROM called ORDER BY value")
        for one in tables:
            run(
                f"UPDATE {one} SET value = known_group.name FROM called"
                " JOIN known_group ON known_group.lower = called.lower"
                f" WHERE {one}.kind = 'group' AND called.value = {one}.value"
                f" AND known_group.name != {one}.value"
            )
        run("DROP TABLE called")

    def _shut_out(self, not_said: Counter[str]) -> None:
        """Who has an account and not the permission to use Confluence reads nothing in it."""
        kinds = {
            kind
            for (kind,) in self.index.rows(
                "SELECT DISTINCT kind FROM permission WHERE space IS NULL AND type = ?",
                (_CAN_USE,),
            )
        }
        if HolderKind.LOGGED_IN in kinds:
            return

        def holding(*permissions: str) -> str:
            """Who has one of these permissions of the site, by themselves or by a group."""
            of_site = f"space IS NULL AND type IN ({','.join('?' * len(permissions))})"
            return (
                f"SELECT value FROM permission WHERE kind = 'user' AND {of_site}"
                " UNION SELECT key FROM group_member JOIN known_group"
                " ON known_group.lower = group_member.lower WHERE known_group.name IN"
                f" (SELECT value FROM permission WHERE kind = 'group' AND {of_site})"
            )

        shut_out = f"active AND key NOT IN ({holding(_CAN_USE)})"
        (administer,) = self.index.one(
            f"SELECT count(*) FROM who WHERE {shut_out} AND key IN ({holding(*_ADMINISTERS)})",
            (_CAN_USE, _CAN_USE, *_ADMINISTERS, *_ADMINISTERS),
        )
        shut = self.index.run(
            f"INSERT INTO barred SELECT key FROM who WHERE {shut_out}", (_CAN_USE, _CAN_USE)
        )
        self.index.run("UPDATE who SET active = 0 WHERE key IN (SELECT key FROM barred)")
        if shut and kinds:
            if administer:
                self.count("person.only_admin", "class:InternalUser", "changed", administer)
            if shut > administer:
                self.count(
                    "person.without_access", "class:InternalUser", "changed", shut - administer
                )
        elif shut:
            # Every site has these permissions: the backup does not have them.
            not_said["reason:site_permissions"] += shut

    # --- Pages ---

    def _settle_versions(self) -> None:
        for table in ("content", "attachment"):
            self.index.run(
                f"UPDATE {table} SET state = CASE"
                " WHEN lower(status) = 'draft' THEN 'draft'"
                " WHEN original IS NOT NULL AND lower(status) = 'deleted' THEN 'deleted_version'"
                " WHEN original IS NOT NULL THEN 'version'"
                " WHEN lower(coalesce(status, '')) IN ('', 'current', 'archived') THEN 'current'"
                " WHEN lower(status) = 'deleted' THEN 'trash'"
                " ELSE 'unknown' END"
            )
        self.index.run("UPDATE content SET state = 'draft' WHERE class = 'Draft'")

    def _settle_restrictions(self) -> None:
        index, run = self.index, self.index.run
        # Sets that a page names and that are not in the backup: somebody is kept out, and the
        # holders, when they are there, say who may.
        named: dict[Any, Any] = {}
        for owner, missing, page in list(
            index.rows(
                "SELECT owner, owned.id, coalesce(content.original, owner) FROM owned"
                " LEFT JOIN content ON content.id = owner WHERE list = 'contentPermissionSets'"
                " AND owned.id NOT IN (SELECT id FROM permission_set) ORDER BY owned.rowid"
            )
        ):
            if named.setdefault(missing, page) != page:
                # Of one page only: another that names it is kept too, and nobody says for whom.
                missing = f"{missing}:{page}"
            index.add("permission_set", (missing, owner, ""))
            if index.one("SELECT 1 FROM set_holder WHERE permission_set = ?", (missing,)) is None:
                row = (f"missing:{missing}", missing, "view", HolderKind.UNKNOWN, None)
                index.add("set_holder", row)
            self.lose("restriction.incomplete", f"page:{owner}", "changed")
        run(
            "UPDATE permission_set SET mode = coalesce((SELECT mode FROM set_holder"
            " WHERE permission_set = permission_set.id LIMIT 1), '') WHERE mode = ''"
        )
        # A set with a holder of another kind: it may be of either.
        run(
            "UPDATE permission_set SET mode = 'mixed' WHERE EXISTS (SELECT 1 FROM set_holder"
            " WHERE permission_set = permission_set.id AND set_holder.mode NOT IN ('', "
            "permission_set.mode))"
        )
        # One that is of an earlier version may still hold: it is of the page.
        moved = run(
            "UPDATE permission_set SET content = above.original FROM content AS above"
            " WHERE above.id = permission_set.content"
            " AND above.state IN ('version', 'deleted_version')"
        )
        if moved:
            self.count("restriction.of_version", "class:ContentPermissionSet", "changed", moved)
        # A kind of set nobody knows here keeps the page for nobody.
        for one, mode, content in list(
            index.rows(
                "SELECT id, mode, content FROM permission_set WHERE mode NOT IN ('view', 'edit')"
            )
        ):
            run("UPDATE permission_set SET mode = 'view' WHERE id = ?", (one,))
            sql = "UPDATE set_holder SET kind = 'unknown', value = NULL WHERE permission_set = ?"
            run(sql, (one,))
            self.lose("restriction.unknown_mode", f"page:{content}", "changed", mode=mode[:40])
        run(
            "INSERT INTO kept SELECT permission_set.content, permission_set.mode,"
            " permission_set.id FROM permission_set JOIN content"
            " ON content.id = permission_set.content"
            " WHERE class IN ('Page', 'BlogPost') AND state NOT IN ('version', 'deleted_version')"
            " ORDER BY permission_set.id"
        )
        # A page that may be a draft of somebody, or in the trash.
        for (page,) in list(
            index.rows(
                "SELECT id FROM content WHERE class IN ('Page', 'BlogPost')"
                " AND state = 'current' AND coalesce(status, '') = ''"
            )
        ):
            self.keep_for_unknown(page, "status")
            self.lose("page.status_unknown", f"page:{page}", "changed")

    def keep_for_unknown(self, page: Any, why: str) -> None:
        name = f"{_NOT_THERE}{why}:{page}"
        self.index.add("set_holder", (name, name, "view", HolderKind.UNKNOWN, None))
        self.index.add("kept", (page, "view", name))

    def _settle_trees(self, whole: bool) -> None:
        self._find_spaces()
        (contents,) = self.index.one("SELECT count(*) FROM content")
        self.most = _MOST_ROWS + contents
        for space, key in list(self.index.rows("SELECT id, key FROM space ORDER BY id")):
            _Tree(self, space, key, whole).plant()
        for space, page, number in self.index.rows(
            "SELECT space.key, min(content.id), count(*) FROM content"
            " JOIN space ON space.id = content.space WHERE place IS NOT NULL AND class = 'Page'"
            " GROUP BY content.space, title HAVING count(*) > 1"
        ):
            self.lose("page.same_title", f"page:{page}", "changed", count=number, space=space)

    def _find_spaces(self) -> None:
        """A page that names no space is in that of the page above it. One that names a space the
        backup does not have is not: it had the readers of that one."""
        index = self.index
        spaces = {row[0] for row in index.rows("SELECT id FROM space")}
        # Of each page gone through, so that those below do not go through it again.
        found: dict[Any, Any] = {}
        moved = []
        for (page,) in index.rows(
            "SELECT id FROM content WHERE class IN ('Page', 'BlogPost')"
            " AND state NOT IN ('version', 'deleted_version') AND space IS NULL"
        ):
            path, at, space = [], page, None
            while at is not None and at not in found:
                # Until it is known, also for those that stand under each other.
                found[at] = None
                path.append(at)
                row = index.one("SELECT space, parent FROM content WHERE id = ?", (at,))
                space, at = row or (None, None)
                if space is not None:
                    # Also when the backup does not have it: then it is not known.
                    space, at = space if space in spaces else None, None
            if at is not None:
                space = found[at]
            if space is not None:
                found.update(dict.fromkeys(path, space))
                moved.append((space, page))
        index.run_many("UPDATE content SET space = ? WHERE id = ?", moved)

    # --- Files ---

    def _settle_attachments(self) -> None:
        index, run = self.index, self.index.run
        run("UPDATE attachment SET version = 1 WHERE version IS NULL OR version < 1")
        for column, name in (("size", "FILESIZE"), ("media_type", "MEDIA_TYPE")):
            run(
                f"UPDATE attachment SET {column} = (SELECT value FROM property"
                f" WHERE owner = attachment.id AND name = '{name}') WHERE {column} IS NULL"
            )
        run("UPDATE attachment SET size = NULL WHERE typeof(size) != 'integer' OR size < 0")
        # The files are under the id of the current one, with the number of the version; some
        # exports have each version under its own.
        for owner in ("coalesce(original, id)", "id"):
            run(
                "UPDATE attachment SET (path, apart) = (SELECT path, apart FROM stored"
                f" WHERE stored.attachment = {owner} AND stored.version = attachment.version"
                " ORDER BY apart LIMIT 1) WHERE path IS NULL"
            )
        named = []
        for attachment, name in index.rows(
            "SELECT attachment.id, value FROM attachment JOIN property"
            " ON owner = attachment.id AND property.name = 'FILESTORE_ID' WHERE path IS NULL"
        ):
            path = f"{self.root}attachments/{name}"
            if self.archive.size(path) is not None:
                named.append((path, attachment))
        index.run_many("UPDATE attachment SET path = ?, apart = 0 WHERE id = ?", named)
        run(
            "UPDATE stored SET used = 1 FROM attachment"
            " WHERE attachment.path = stored.path AND attachment.apart = stored.apart"
        )

    # --- What is told ---

    def _tell_pages(self) -> None:
        rows = self.index.rows
        # With what goes with each: its versions, its comments, its files.
        parts = (
            "(SELECT count(*) FROM content AS one WHERE one.original = content.id"
            " AND one.state = 'version'),"
            "(SELECT count(*) FROM content AS one WHERE one.container = content.id"
            " AND one.class = 'Comment' AND one.state = 'current'),"
            "(SELECT count(*) FROM attachment AS one WHERE one.container = content.id"
            " AND one.state = 'current')"
        )
        codes = {"draft": "draft", "trash": "trash", "unknown": "unknown_status"}
        for page, cls, state, space, original, *numbers in rows(
            f"SELECT content.id, class, state, space.key, original, {parts} FROM content"
            " LEFT JOIN space ON space.id = content.space"
            " WHERE class IN ('Page', 'BlogPost', 'Draft') AND place IS NULL"
            " AND state NOT IN ('version', 'deleted_version') ORDER BY content.id"
        ):
            detail: dict[str, Any] = {"space": space}
            for name, number in zip(("versions", "comments", "files"), numbers, strict=True):
                if number:
                    detail[name] = number
            code = codes.get(state, "space_missing")
            if state == "draft" and original is not None:
                # What somebody was writing on a page that is carried.
                code, detail["of"] = "unpublished_changes", str(original)
            self.lose(f"{'blog' if cls == 'BlogPost' else 'page'}.{code}", f"page:{page}", **detail)
        for (page,) in rows(
            "SELECT id FROM content WHERE place IS NOT NULL AND lower(status) = 'archived'"
        ):
            self.lose("page.archived", f"page:{page}", "changed")
        # A page names a version that is not in the backup.
        for page, number in rows(
            "SELECT owner, count(*) FROM owned WHERE list = 'historicalVersions'"
            " AND owner IN (SELECT id FROM content WHERE place IS NOT NULL)"
            " AND id NOT IN (SELECT id FROM content) GROUP BY owner"
        ):
            self.lose("version.missing", f"page:{page}", count=number)
        for version, original, state in rows(
            "SELECT id, original, state FROM content WHERE class IN ('Page', 'BlogPost')"
            " AND (state = 'deleted_version' OR (state = 'version'"
            " AND original NOT IN (SELECT id FROM content))) ORDER BY id"
        ):
            code = "version.deleted" if state == "deleted_version" else "version.page_missing"
            self.lose(code, f"version:{version}", page=str(original))
        carried = "SELECT id FROM content WHERE place IS NOT NULL"
        version = f"state = 'version' AND class IN ('Page', 'BlogPost') AND original IN ({carried})"
        for page, original in rows(
            f"SELECT id, original FROM content WHERE (place IS NOT NULL OR ({version}))"
            " AND NOT EXISTS (SELECT 1 FROM body WHERE body.content = content.id) ORDER BY id"
        ):
            self.lose("body.missing", f"{'page' if original is None else 'version'}:{page}")
        for page, number in rows(
            f"SELECT content, count(*) FROM body WHERE content IN ({carried})"
            " GROUP BY content HAVING count(*) > 1"
        ):
            self.lose("body.several", f"page:{page}", "changed", count=number)
        self._count_rows(
            "body.unplaced",
            "class:BodyContent",
            "body WHERE content IS NULL OR content NOT IN (SELECT id FROM content)",
        )

    def _count_rows(self, code: str, subject: str, where: str, severity: str = "missing") -> None:
        (number,) = self.index.one(f"SELECT count(*) FROM {where}")
        if number:
            self.count(code, subject, severity, number)

    def _tell_comments(self) -> None:
        rows = self.index.rows
        page = (
            "CASE WHEN one.container_class = 'Attachment' THEN (SELECT attachment.container"
            " FROM attachment WHERE attachment.id = one.container AND attachment.state = 'current')"
            " ELSE one.container END"
        )
        for comment, state, original, above, cls, place, container in rows(
            "SELECT one.id, one.state, one.original, page.id, page.class, page.place,"
            f" one.container FROM content AS one LEFT JOIN content AS page ON page.id = {page}"
            " WHERE one.class = 'Comment' AND (one.state != 'current' OR page.place IS NULL"
            " OR one.container_class = 'Attachment') ORDER BY one.id"
        ):
            subject = f"comment:{comment}"
            if state in ("version", "deleted_version"):
                self.lose("comment.earlier_version", subject, of=str(original))
            elif state != "current":
                self.lose(f"comment.{'unknown_status' if state == 'unknown' else state}", subject)
            elif above is None:
                self.lose("comment.page_missing", subject, page=str(container or ""))
            elif place is not None:
                # Among those of the page, with the name of the file.
                self.lose("comment.on_attachment", subject, "changed", page=str(above))
            elif cls not in ("Page", "BlogPost", "Draft"):
                self.lose("comment.elsewhere", subject, on=cls)
        for (comment,) in rows(
            "SELECT id FROM content AS one WHERE class = 'Comment' AND state = 'current'"
            " AND parent IS NOT NULL AND NOT EXISTS (SELECT 1 FROM content AS up"
            " WHERE up.id = one.parent AND up.class = 'Comment' AND up.state = 'current')"
        ):
            self.lose("comment.parent_missing", f"comment:{comment}", "changed")

    def _tell_attachments(self) -> None:
        for attachment, state, container, page, cls in self.index.rows(
            "SELECT one.id, one.state, one.container, page.id, page.class"
            " FROM attachment AS one LEFT JOIN content AS page ON page.id = one.container"
            " WHERE one.original IS NULL AND (one.state != 'current' OR page.place IS NULL)"
            " ORDER BY one.id"
        ):
            subject = f"attachment:{attachment}"
            if state != "current":
                code = "unknown_status" if state == "unknown" else state
                self.lose(f"attachment.{code}", subject, page=str(container or ""))
            elif page is None:
                self.lose("attachment.page_missing", subject, page=str(container or ""))
            elif cls == "SpaceDescription":
                self.lose("space.logo", subject)
            elif cls not in ("Page", "BlogPost", "Draft"):
                self.lose("attachment.elsewhere", subject, on=cls)
        for attachment, original, state in self.index.rows(
            "SELECT id, original, state FROM attachment WHERE original IS NOT NULL"
            " AND (state != 'version' OR original NOT IN (SELECT id FROM attachment)) ORDER BY id"
        ):
            code = "attachment.page_missing" if state == "version" else "attachment.version_deleted"
            self.lose(code, f"attachment:{attachment}", of=str(original))
        self._count_rows(
            "attachment.missing",
            "class:Attachment",
            "attachment WHERE path IS NULL AND state IN ('current', 'version')",
        )

    def _tell_labels(self) -> None:
        rows = self.index.rows
        carried = "('SpaceDescription', 'Page', 'BlogPost')"
        for prefix, placed, number in rows(
            f"SELECT label.prefix, content.class IN {carried} AND (content.place IS NOT NULL"
            " OR content.class = 'SpaceDescription'), count(*) FROM labelling"
            " LEFT JOIN label ON label.id = labelling.label"
            " LEFT JOIN content ON content.id = labelling.content GROUP BY 1, 2"
        ):
            if prefix is None:
                self.count("label.unreadable", "class:Labelling", number=number)
            elif prefix == "my":
                # Of one person, for them alone: no name here.
                self.count("label.personal", "label:my", number=number)
            elif prefix not in ("global", "team"):
                self.count("label.system", f"label:{prefix}", number=number)
            elif not placed:
                self.count("label.elsewhere", f"label:{prefix}", number=number)
        # The categories of a space.
        for space, names in rows(
            "SELECT space.key, json_group_array(DISTINCT label.name) FROM labelling"
            " JOIN label ON label.id = labelling.label AND prefix IN ('global', 'team')"
            " JOIN content ON content.id = labelling.content AND content.class = 'SpaceDescription'"
            " JOIN space ON space.id = content.space OR space.description = content.id"
            " WHERE content.original IS NULL GROUP BY space.id"
        ):
            self.lose("space.labels", f"space:{space}", names=sorted(json.loads(names)))

    def _tell_spaces(self) -> None:
        rows = self.index.rows
        for space, page in rows(
            "SELECT key, home FROM space WHERE home IS NOT NULL AND NOT EXISTS (SELECT 1"
            " FROM content WHERE content.id = home AND place IS NOT NULL"
            " AND content.space = space.id)"
        ):
            self.lose("space.home_missing", f"space:{space}", "changed", page=str(page))
        for space, number, types in rows(
            "SELECT space.key, count(*), json_group_array(DISTINCT type) FROM permission"
            " JOIN space ON space.id = permission.space WHERE kind = 'unknown' GROUP BY space.id"
        ):
            detail = {"count": number, "permissions": sorted(json.loads(types))}
            self.lose("permission.unknown_holder", f"space:{space}", "changed", **detail)
        for name, number in rows(
            "SELECT type, count(*) FROM permission WHERE space IS NULL GROUP BY type"
        ):
            self.count("permission.of_site", f"permission:{name}", number=number)
        self._count_rows(
            "permission.space_missing",
            "class:SpacePermission",
            "permission WHERE space IS NOT NULL AND space NOT IN (SELECT id FROM space)",
        )
        self._count_rows(
            "template.earlier_version", "class:PageTemplate", "template WHERE original IS NOT NULL"
        )
        self._count_rows(
            "template.space_missing",
            "class:PageTemplate",
            "template WHERE original IS NULL AND space IS NOT NULL"
            " AND space NOT IN (SELECT id FROM space)",
        )

    def _tell_people(self) -> None:
        rows = self.index.rows
        for page, mode, number in rows(
            "SELECT kept.content, kept.mode, sum(number) FROM kept JOIN"
            " (SELECT permission_set, count(*) AS number FROM set_holder WHERE kind = 'unknown'"
            f" AND permission_set NOT LIKE '{_NOT_THERE}%' GROUP BY permission_set) AS unknown"
            " ON unknown.permission_set = kept.permission_set"
            " GROUP BY kept.content, kept.mode"
        ):
            detail = {"mode": mode, "count": number}
            self.lose("restriction.unknown_holder", f"page:{page}", "changed", **detail)
        for page, mode in rows(
            "SELECT content, mode FROM kept WHERE NOT EXISTS (SELECT 1 FROM set_holder"
            " WHERE set_holder.permission_set = kept.permission_set)"
        ):
            self.lose("restriction.empty", f"page:{page}", "changed", mode=mode)
        # Of a page that is not here either. It is told, and it held for what was under it.
        self._count_rows(
            "restriction.unplaced",
            "class:ContentPermissionSet",
            "permission_set WHERE content IS NOT NULL AND content NOT IN (SELECT id FROM content)",
        )
        # Of a page, and nobody says which one: that page is open to more people than it was.
        self._count_rows(
            "restriction.unknown_page",
            "class:ContentPermissionSet",
            "(SELECT id FROM permission_set WHERE content IS NULL UNION"
            " SELECT coalesce(permission_set, id) FROM set_holder WHERE (permission_set IS NULL"
            f" OR permission_set NOT LIKE '{_NOT_THERE}%')"
            " AND coalesce(permission_set, '') NOT IN (SELECT id FROM permission_set))",
        )
        for name, permissions, restrictions in rows(
            "SELECT name, (SELECT count(*) FROM permission WHERE kind = 'group' AND value = name),"
            " (SELECT count(*) FROM set_holder WHERE kind = 'group' AND value = name)"
            " FROM known_group WHERE NOT known ORDER BY name"
        ):
            detail = {"permissions": permissions, "restrictions": restrictions}
            self.lose("group.unknown", f"group:{name}", "changed", **detail)
        for (key,) in rows(
            "SELECT key FROM (SELECT by AS key FROM content UNION SELECT changed_by FROM content"
            " UNION SELECT by FROM attachment UNION SELECT by FROM space"
            " UNION SELECT value FROM permission WHERE kind = 'user'"
            " UNION SELECT value FROM set_holder WHERE kind = 'user')"
            " WHERE key IS NOT NULL AND key NOT IN (SELECT key FROM who) ORDER BY key"
        ):
            self.lose("person.unknown", f"person:{key}", "changed")

    def _tell_files(self, root: str) -> None:
        for archive in (self.archive, self.apart):
            for issue in archive.skipped() if archive is not None else ():
                self.lose("file.skipped", f"file:{issue.path}", reason=issue.reason)
        self._count_rows("attachment.unlisted", "folder:attachments", "stored WHERE NOT used")
        for path, _ in self.archive.paths(root):
            name = path[len(root) :]
            folder, slash, _ = name.partition("/")
            if folder not in ("entities.xml", "exportDescriptor.properties", "attachments"):
                self.count("file.not_read", f"{'folder' if slash else 'file'}:{folder}")


class _Tree:
    """The pages of a space, each under its parent and among its siblings."""

    def __init__(self, settler: _Settler, space: Any, key: str, whole: bool) -> None:
        self.settler = settler
        self.index = settler.index
        self.lose = settler.lose
        self.space = space
        self.key = key
        self.whole = whole
        # Of each page its parent as written, its position and its title.
        self.pages: dict[Any, tuple[Any, int | None, str | None]] = {}
        # And the page it stands under here.
        self.parents: dict[Any, Any] = {}
        self.under: dict[Any, list[Any]] = defaultdict(list)
        # What is above each page that is not carried, see _beyond.
        self.passed: dict[Any, tuple[Any, Any, Any]] = {}
        self.places: list[tuple[int, Any, Any]] = []
        self.placed: set[Any] = set()
        # Pages whose parent is not in the backup, and the parents.
        self.cut_off: list[Any] = []
        self.not_there: set[Any] = set()

    def plant(self) -> None:
        for page, parent, position, title in self.index.rows(
            f"SELECT id, parent, position, substr(title, 1, {_TITLE}) FROM content"
            " WHERE space = ? AND state = 'current' AND class = 'Page'",
            (self.space,),
        ):
            self.pages[page] = (parent, position, title)
            if len(self.pages) > _MOST_ROWS:
                raise _too_much()
        for page, (parent, _, _) in self.pages.items():
            if parent is not None and (parent not in self.pages or parent == page):
                parent = self._above(page, parent)
            self.parents[page] = parent
            self.under[parent].append(page)
        for top in self._ordered(self.under.get(None, ())):
            self._walk(top)
        if len(self.placed) < len(self.pages):
            self._break_rings()
        self._tell_cut_off()
        for (post,) in self.index.rows(
            "SELECT id FROM content WHERE space = ? AND state = 'current' AND class = 'BlogPost'"
            " ORDER BY at, id",
            (self.space,),
        ):
            self.places.append((len(self.places), None, post))
        self.index.run_many("UPDATE content SET place = ?, under = ? WHERE id = ?", self.places)

    def _ordered(self, siblings: Any) -> list[Any]:
        def key(page: Any) -> tuple[Any, ...]:
            _, position, title = self.pages[page]
            # Where somebody moved a page by hand, those nobody moved come after, by title.
            return position is None, position or 0, _by_title(title), str(page)

        return sorted(siblings, key=key)

    def _walk(self, top: Any) -> None:
        waiting = [(top, None)]
        while waiting:
            page, above = waiting.pop()
            if page in self.placed:
                continue
            self.placed.add(page)
            self.places.append((len(self.places), above, page))
            if page in self.under:
                children = self._ordered(self.under[page])
                waiting += [(child, page) for child in reversed(children)]

    def _break_rings(self) -> None:
        """Pages that stand under each other: one of each ring comes to the top."""
        for page in self._ordered(page for page in self.pages if page not in self.placed):
            if page in self.placed:
                continue
            seen: dict[Any, int] = {}
            path = []
            while page not in seen:
                seen[page] = len(path)
                path.append(page)
                page = self.parents[page]
            ring = path[seen[page] :]
            top = self._ordered(ring)[0]
            self.lose("page.cycle", f"page:{top}", "changed", pages=len(ring))
            # One of all of them: it is kept for those the others are kept for too.
            given = set(self._sets(top))
            for other in ring:
                self._give(top, self._sets(other), given)
            self._walk(top)

    def _above(self, page: Any, parent: Any) -> Any:
        """The nearest page above that is carried, when the parent is not. What the page had from
        those in between stays with it."""
        between, above, missing = self._beyond(parent)
        # Its own may come back, from a page of another space that stands under this one.
        given = set(self._sets(page)) if between is not None else set()
        while between is not None:
            sets, between = between
            self._give(page, sets, given)
        reason = "page.parent_not_carried"
        if missing is not None:
            reason = "page.parent_missing"
            self.cut_off.append(page)
            self.not_there.add(missing)
            if not self.whole:
                # It may have been left out because it was not for everybody.
                self.settler.keep_for_unknown(page, "parent")
        if above == page:
            above = None
        under = None if above is None else str(above)
        self.lose(reason, f"page:{page}", "changed", space=self.key, now_under=under)
        return above

    def _beyond(self, page: Any) -> tuple[Any, Any, Any]:
        """What is above who stands under this page, which is not carried: the restrictions of
        those in between, the nearest page that is carried, and the one that is not in the
        backup, when the way ends there.

        The restrictions are a chain, ``(sets, the rest)``, of the pages that have some: those
        below share it, and a page is gone through once however many stand under it."""
        path: list[tuple[Any, list[Any]]] = []
        places: dict[Any, int] = {}
        at = page
        while True:
            if at is None or at in self.pages:
                way = (None, at, None)
                break
            if at in self.passed:
                way = self.passed[at]
                break
            if at in places:
                # They stand under each other: who is under one of them is under all.
                ring = path[places[at] :]
                del path[places[at] :]
                sets = [one for _, had in ring for one in had]
                way = ((sets, None) if sets else None, None, None)
                self.passed.update((one, way) for one, _ in ring)
                break
            self.settler.spend(1)
            row = self.index.one("SELECT parent, state, original FROM content WHERE id = ?", (at,))
            if row is None:
                # Its restrictions may be here without it.
                sets = [
                    one
                    for (one,) in self.index.rows(
                        "SELECT id FROM permission_set WHERE content = ? AND mode = 'view'", (at,)
                    )
                ]
                way = self.passed[at] = ((sets, None) if sets else None, None, at)
                break
            above, state, original = row
            places[at] = len(path)
            if state in ("version", "deleted_version"):
                # What it had is of the page it is a version of.
                path.append((at, []))
                at = original
            else:
                path.append((at, self._sets(at)))
                at = above
        for one, sets in reversed(path):
            if sets:
                way = ((sets, way[0]), *way[1:])
            self.passed[one] = way
        return way

    def _sets(self, page: Any) -> list[Any]:
        """Those that say who may read a page."""
        rows = self.index.rows(
            "SELECT permission_set FROM kept WHERE content = ? AND mode = 'view' ORDER BY rowid",
            (page,),
        )
        return [one for (one,) in rows]

    def _give(self, page: Any, sets: list[Any], given: set[Any]) -> None:
        """Keeps a page for those of these sets too, but the ones it was given."""
        self.settler.spend(len(sets))
        for one in sets:
            if one not in given:
                given.add(one)
                self.index.add("kept", (page, "view", one))

    def _tell_cut_off(self) -> None:
        """How much hangs from pages that are not in the backup, and what to do about it."""
        if not self.cut_off:
            return
        below, waiting = 0, list(self.cut_off)
        while waiting:
            page = waiting.pop()
            below += 1
            waiting += self.under.get(page, ())
        self.lose(
            "space.parents_missing",
            f"space:{self.key}",
            "changed",
            parents=len(self.not_there),
            pages=len(self.cut_off),
            pages_with_those_below=below,
            # In a site backup the parent is nowhere, so nothing more is to be known of it.
            readable=self.whole,
            remedy=None if self.whole else "export_whole_space_or_site",
        )


# --- The descriptor ---------------------------------------------------------


def _properties(archive: Archive, path: str) -> tuple[dict[str, str], str]:
    """The values of a ``.properties`` file, and the line that says when it was written."""
    size = archive.size(path)
    if size is None or size > 2**20:
        return {}, ""
    try:
        with archive.open(path) as handle:
            lines = handle.read().decode("latin-1").splitlines()
    except Damaged:
        return {}, ""
    values = {}
    for line in lines:
        name, equals, value = line.partition("=")
        if equals and not line.startswith(("#", "!")):
            values[name.strip()] = re.sub(r"\\(.)", r"\1", value.strip())
    return values, next((line for line in lines if _WRITTEN.match(line)), "")


def _zone(name: str) -> tzinfo | None:
    if match := _OFFSET.fullmatch(name):
        offset = timedelta(hours=int(match[2]), minutes=int(match[3]))
        return fixed_zone(-offset if match[1] == "-" else offset) if offset.days == 0 else None
    try:
        return UTC if name.upper() in ("UTC", "GMT", "Z") else ZoneInfo(name)
    except (KeyError, ValueError, OSError):  # Not a zone, or not a name at all.
        return None


def _zone_of(values: dict[str, str], dated: str) -> tuple[str, str]:
    """The zone the dates are written in, and how it is known: ``said``, ``guessed`` from its
    short name, or ``unknown``."""
    named = values.get("timezoneId")
    if named and _zone(named) is not None:
        return named, "said"
    match = _WRITTEN.match(dated)
    short = match["zone"] if match else ""
    if short in ("UTC", "GMT") or _OFFSET.fullmatch(short):
        return short, "said"
    return (_ZONES[short], "guessed") if short in _ZONES else ("UTC", "unknown")


# --- The backup -------------------------------------------------------------

_CONTENT = (
    "SELECT id, space, class, title, under, position, version, at, by, changed_at, changed_by,"
    " note FROM content WHERE place IS NOT NULL AND"
)
# What is not carried, with its space when that is here. A version of a page that is not in the
# backup is of nobody knows what: as one of no space.
_ASIDE = (
    "class IN ('Page', 'BlogPost', 'Draft') AND place IS NULL"
    " AND (state NOT IN ('version', 'deleted_version') OR original NOT IN (SELECT id FROM content))"
)
_SPACE_OF_ASIDE = (
    "coalesce((SELECT space.id FROM space WHERE space.id = one.space"
    " AND one.state NOT IN ('version', 'deleted_version')), '')"
)
_ATTACHMENT = (
    "SELECT id, name, version, media_type, size, at, by, note, path, apart FROM attachment WHERE"
)


@dataclass(frozen=True, slots=True, kw_only=True)
class Aside(Content):
    """What is not carried: a draft, in the trash, of a status not known, or of a space that is
    not in the backup, whose ``space_id`` is empty. A text may still name it."""

    draft: bool


class ConfluenceBackup:
    """What ``model.ConfluenceBackup`` promises, and :meth:`site_grants`."""

    product = "confluence"

    def __init__(self, index: Index, archive: Archive, apart: tuple[Index, Archive] | None) -> None:
        self._index = index
        self._archive = archive
        self._apart = apart
        about = index.get("about")
        self.product_version: str | None = about["version"]
        self.scope: str = about["scope"]
        self.base_url: str | None = about["base_url"]
        self._zone = _zone(about["timezone"]) or UTC
        # The holders of the last restrictions that were asked for, and how many they are.
        self._shared: dict[Any, tuple[Holder, ...]] = {}
        self._weight = 0
        self.created_at = self._moment(about["created_at"])

    def close(self) -> None:
        for one in (self._index, self._archive, *(self._apart or ())):
            one.close()

    def _moment(self, value: str | None) -> datetime | None:
        match = _DATE.match(value) if value else None
        if match is None:
            return None
        *whole, part = match.groups()
        micro = int((part or "").ljust(6, "0")[:6])
        try:
            return datetime(*map(int, whole), micro, tzinfo=self._zone).astimezone(UTC)
        except (ValueError, OverflowError):
            return None

    # --- People ---

    def people(self) -> Iterator[Person]:
        for key, username, name, email, active in self._index.rows(
            "SELECT key, username, name, email, active FROM who ORDER BY username, key"
        ):
            yield Person(key, username, name, email or None, bool(active))

    def barred(self) -> Iterator[str]:
        """Of who is not active, those nobody says had left: their account is on, or not in the
        backup at all, and they are not said to have the permission to use Confluence."""
        return (key for (key,) in self._index.rows("SELECT key FROM barred ORDER BY key"))

    def groups(self) -> Iterator[Group]:
        for lower, name, known in self._index.rows(
            "SELECT lower, name, known FROM known_group ORDER BY lower"
        ):
            members = self._index.rows("SELECT key FROM group_member WHERE lower = ?", (lower,))
            yield Group(name, frozenset(key for (key,) in members), bool(known))

    def site_grants(self) -> tuple[Grant, ...]:
        """The permissions of the whole site: who may come in, make spaces, administer."""
        return self._grants("space IS NULL")

    def _grants(self, where: str, *params: Any) -> tuple[Grant, ...]:
        rows = self._index.rows(
            f"SELECT type, kind, value FROM permission WHERE {where} ORDER BY id", params
        )
        return tuple(Grant(name, Holder(HolderKind(kind), value)) for name, kind, value in rows)

    # --- Spaces and pages ---

    def spaces(self) -> Iterator[Space]:
        for space, key, name, personal, archived, home, about, at, by in self._index.rows(
            "SELECT id, key, name, personal, archived, (SELECT content.id FROM content"
            " WHERE content.id = home AND place IS NOT NULL AND content.space = space.id),"
            " coalesce((SELECT content.id FROM content WHERE content.id = space.description"
            " AND class = 'SpaceDescription'), (SELECT content.id FROM content"
            " WHERE class = 'SpaceDescription' AND content.space = space.id"
            " AND state = 'current' LIMIT 1)), at, by FROM space ORDER BY key, id"
        ):
            description = None if about is None else self._text(about)
            yield Space(
                id=str(space),
                key=key,
                name=name,
                personal=bool(personal),
                archived=bool(archived),
                home_page_id=None if home is None else str(home),
                description=description if description and description.text.strip() else None,
                grants=self._grants("space = ?", space),
                at=self._moment(at),
                by=by,
            )

    def contents(self, space_id: str) -> Iterator[Content]:
        """The pages of a space from the top of the tree, then its posts, oldest first."""
        for row in self._index.rows(f"{_CONTENT} space = ? ORDER BY place", (_id(space_id),)):
            yield self._content(row)

    def content(self, content_id: str) -> Content | None:
        row = self._index.one(f"{_CONTENT} id = ?", (_id(content_id),))
        return None if row is None else self._content(row)

    def aside(self, content_id: str) -> Aside | None:
        """A page or a post that is not carried, for who may know its title."""
        row = self._index.one(
            f"SELECT id, {_SPACE_OF_ASIDE}, class, title,"
            # The page, where what is above is a version of it.
            " coalesce((SELECT above.original FROM content AS above WHERE above.id = one.parent"
            " AND above.state IN ('version', 'deleted_version')), parent),"
            " position, version, at, by, changed_at, changed_by, note, state = 'draft'"
            f" FROM content AS one WHERE id = ? AND {_ASIDE}",
            (_id(content_id),),
        )
        if row is None:
            return None
        found = self._content(row[:-1])
        said = {one.name: getattr(found, one.name) for one in fields(found)}
        return Aside(**said, draft=bool(row[-1]))

    def asides(self) -> Iterator[tuple[str, str, str]]:
        """Of each of them the space, a title it has or had before, and its id."""
        for space, title, page in self._index.rows(
            f"SELECT {_SPACE_OF_ASIDE}, title, id FROM content AS one WHERE {_ASIDE} UNION ALL"
            f" SELECT {_SPACE_OF_ASIDE}, before.title, one.id FROM content AS before"
            " JOIN content AS one ON one.id = before.original"
            " WHERE before.state IN ('version', 'deleted_version')"
            " AND one.class IN ('Page', 'BlogPost', 'Draft') AND one.place IS NULL ORDER BY id"
        ):
            yield str(space), title or "", str(page)

    def former_titles(self, space_id: str) -> Iterator[tuple[str, str]]:
        """The titles in the versions of the pages of a space, also in those that were deleted
        and are not carried, each with the id of its page."""
        for title, page in self._index.rows(
            "SELECT before.title, one.id FROM content AS one"
            " JOIN content AS before ON before.original = one.id"
            " WHERE one.space = ? AND one.place IS NOT NULL"
            " AND before.state IN ('version', 'deleted_version') ORDER BY one.id, before.id",
            (_id(space_id),),
        ):
            yield title or "", str(page)

    def titles(self) -> Iterator[str]:
        """Of every page and post, carried or not, the titles it has and had."""
        return (
            title
            for (title,) in self._index.rows(
                "SELECT DISTINCT title FROM content"
                " WHERE class IN ('Page', 'BlogPost', 'Draft') AND title != ''"
            )
        )

    def _content(self, row: tuple) -> Content:
        page, space, cls, title, under, position, version, *dates, note = row
        at, by, changed_at, changed_by = dates
        labels = self._index.rows(
            "SELECT name, prefix FROM labelling JOIN label ON label.id = labelling.label"
            " WHERE content = ? AND prefix IN ('global', 'team') AND name != ''"
            " GROUP BY name, prefix ORDER BY min(labelling.id)",
            (page,),
        )
        return Content(
            id=str(page),
            space_id=str(space),
            kind="blog" if cls == "BlogPost" else "page",
            title=title or "",
            parent_id=None if under is None else str(under),
            position=position,
            version=version or 1,
            at=self._moment(at),
            by=by,
            changed_at=self._moment(changed_at),
            changed_by=changed_by,
            note=note or None,
            labels=tuple(name if kind == "global" else f"{kind}:{name}" for name, kind in labels),
            restrictions=self._restrictions(page),
        )

    def _restrictions(self, page: Any) -> tuple[Restriction, ...]:
        """One for each set of the page. Of two of the same mode both apply."""
        rows = self._index.rows(
            "SELECT permission_set, mode FROM kept WHERE content = ? ORDER BY mode DESC, rowid",
            (page,),
        )
        sets = dict(rows)
        return tuple(Restriction(mode, self._holders(one)) for one, mode in sets.items())

    def _holders(self, permission_set: Any) -> tuple[Holder, ...]:
        """Of a set, read once for the pages one after the other that have it."""
        holders = self._shared.get(permission_set)
        if holders is None:
            rows = self._index.rows(
                "SELECT kind, value FROM set_holder WHERE permission_set = ? ORDER BY id",
                (permission_set,),
            )
            holders = tuple(Holder(HolderKind(kind), value) for kind, value in rows)
            # Several threads may do this together: at worst something is read again.
            if self._weight > _SHARED:
                self._shared, self._weight = {}, 0
            self._shared[permission_set] = holders
            self._weight += 1 + len(holders)
        return holders

    def body(self, content_or_version_id: str) -> Text | None:
        return self._text(_id(content_or_version_id))

    def _text(self, content: Any) -> Text | None:
        # The last one written, when the backup has several.
        row = self._index.one(
            "SELECT kind, data FROM body WHERE content = ? ORDER BY id DESC LIMIT 1", (content,)
        )
        return None if row is None else self._written(*row)

    @staticmethod
    def _written(kind: int | None, data: str | bytes) -> Text:
        text = _unpack(data)
        if kind is None:
            kind = 2 if text.lstrip().startswith("<") else 0
        return Text(_FORMATS.get(kind, "plain"), text)

    def versions(self, content_id: str) -> Iterator[Version]:
        for version, number, title, at, by, note in self._index.rows(
            "SELECT id, version, title, coalesce(changed_at, at), coalesce(changed_by, by), note"
            " FROM content WHERE original = ? AND state = 'version'"
            " AND class IN ('Page', 'BlogPost') ORDER BY version, coalesce(changed_at, at), id",
            (_id(content_id),),
        ):
            moment = self._moment(at)
            yield Version(str(version), number or 1, title or "", moment, by, note or None)

    # --- What is on a page ---

    def comments(self, content_id: str) -> Iterator[PageComment]:
        """The comments of a page, each after the one it answers, oldest first. Those on a file
        of the page are among them, with the name of the file as ``quote``."""
        page = _id(content_id)
        rows = {
            row[0]: row
            for row in self._index.rows(
                "SELECT id, parent, at, by, changed_at, NULL FROM content WHERE container = ?"
                " AND container_class IS NOT 'Attachment'"
                " AND class = 'Comment' AND state = 'current' UNION ALL"
                " SELECT one.id, one.parent, one.at, one.by, one.changed_at,"
                f" substr(attachment.name, 1, {_TITLE})"
                " FROM attachment JOIN content AS one ON one.container = attachment.id"
                " AND one.container_class = 'Attachment'"
                " AND one.class = 'Comment' AND one.state = 'current'"
                " WHERE attachment.container = ? AND attachment.state = 'current'"
                " ORDER BY 3, 1",
                (page, page),
            )
        }
        under: dict[Any, list[Any]] = defaultdict(list)
        for comment, (_, parent, *_) in rows.items():
            under[parent if parent in rows and parent != comment else None].append(comment)
        given: set[Any] = set()
        # Those that answer each other in a ring have no first one: the oldest is taken for it.
        for top in [*under[None], *rows]:
            waiting = [(top, None)]
            while waiting:
                comment, parent = waiting.pop()
                if comment in given:
                    continue
                given.add(comment)
                yield self._comment(rows[comment], parent)
                waiting += [(child, comment) for child in reversed(under.get(comment, ()))]

    def _comment(self, row: tuple, parent: Any) -> PageComment:
        comment, _, at, by, changed_at, file = row
        about = dict(
            self._index.rows("SELECT name, value FROM property WHERE owner = ?", (comment,))
        )
        return PageComment(
            id=str(comment),
            parent_id=None if parent is None else str(parent),
            at=self._moment(at),
            by=by,
            changed_at=self._moment(changed_at),
            body=self._text(comment) or Text("storage", ""),
            marker=about.get("inline-marker-ref") or None,
            quote=about.get("inline-original-selection") or file,
            # "dangling": its passage is gone, and Confluence shows it with the resolved ones.
            resolved=about.get("status") in ("resolved", "dangling"),
        )

    def attachments(self, content_id: str) -> Iterator[Attachment]:
        return self._attachments(
            "container = ? AND state = 'current' ORDER BY name, id", _id(content_id)
        )

    def attachment_versions(self, attachment_id: str) -> Iterator[Attachment]:
        return self._attachments(
            "original = ? AND state = 'version' ORDER BY version, id", _id(attachment_id)
        )

    def _files(self, apart: int) -> Archive:
        return self._apart[1] if apart and self._apart is not None else self._archive

    def _attachments(self, where: str, *params: Any) -> Iterator[Attachment]:
        for (
            attachment,
            name,
            version,
            media_type,
            size,
            at,
            by,
            note,
            path,
            apart,
        ) in self._index.rows(f"{_ATTACHMENT} {where}", params):
            yield Attachment(
                id=str(attachment),
                name=name or f"attachment-{attachment}",
                version=version,
                media_type=media_type or None,
                # What is there counts more than what is said of it.
                size=size if path is None else self._files(apart).size(path),
                at=self._moment(at),
                by=by,
                note=note or None,
                present=path is not None,
            )

    def open_attachment(self, attachment_id: str, version: int) -> IO[bytes]:
        """The bytes of a version of a file, by the id of the file or of that version.
        ``FileNotFoundError`` when the backup does not have it, ``archive.Damaged`` (here or while
        it is read) when it cannot be read."""
        attachment = _id(attachment_id)
        row = self._index.one(
            "SELECT path, apart FROM attachment WHERE (id = ? OR original = ?) AND version = ?"
            " AND state IN ('current', 'version') AND path IS NOT NULL"
            " ORDER BY id = ? DESC LIMIT 1",
            (attachment, attachment, version, attachment),
        )
        if row is None:
            raise FileNotFoundError(f"{attachment_id}/{version}")
        return self._files(row[1]).open(row[0])

    def templates(self) -> Iterator[PageTemplate]:
        # The texts one at a time: rows come many together.
        for template, space, name, description in self._index.rows(
            "SELECT id, space, name, description FROM template"
            " WHERE original IS NULL AND (space IS NULL OR space IN (SELECT id FROM space))"
            " ORDER BY space, name, id"
        ):
            yield PageTemplate(
                id=str(template),
                space_id=None if space is None else str(space),
                name=name,
                description=description or None,
                body=self._written(
                    *self._index.one("SELECT kind, data FROM template WHERE id = ?", (template,))
                ),
            )

    def lost(self) -> Iterator[Lost]:
        for code, subject, detail, severity in self._index.rows(
            "SELECT code, subject, detail, severity FROM lost ORDER BY rowid"
        ):
            yield Lost(code, subject, json.loads(detail), severity)


# --- Opening ----------------------------------------------------------------


def _not_a_backup(archive: Archive) -> ArchiveRejected:
    names = (path for path, _ in itertools.islice(archive.paths(), 100_000))
    if any(name.endswith((".csv", ".csv.gz")) for name in names):
        return ArchiveRejected(
            "atlassian_import.csv_backup",
            "This is a backup of Confluence Cloud in CSV: only one in XML can be read",
        )
    return ArchiveRejected(
        "atlassian_import.not_confluence", "This archive is not an XML backup of Confluence"
    )


def _load(
    index: Index,
    archive: Archive,
    apart: Archive | None,
    progress: Progress | None,
    timezone: str | None,
    nested_groups: bool | None,
) -> None:
    path = archive.find("entities.xml")
    if path is None:
        raise _not_a_backup(archive)
    root = path.removesuffix("entities.xml")
    values, dated = _properties(archive, f"{root}exportDescriptor.properties")
    loader = _Loader(index)
    written = None
    with archive.open(path) as xml:
        size = archive.size(path) or 0
        for element in elements(xml, skim=loader.skim, size=size, progress=progress):
            if written is None:
                around = element.inside[0]
                if around.name != "hibernate-generic":
                    raise _not_a_backup(archive)
                written = around.get("datetime") or ""
            loader.read(element)
    if written is None:
        raise _not_a_backup(archive)
    exported = values.get("exportType", "").lower()
    (spaces,) = index.one("SELECT count(*) FROM space")
    scope = "site" if exported == "all" or (not exported and spaces > 1) else "space"
    zone, known = (timezone, "said") if timezone else _zone_of(values, dated)
    if known != "said":
        loader.lose(f"dates.timezone_{known}", "backup", "changed", timezone=zone)
    if not written and (match := _WRITTEN.match(dated)):
        month = _MONTHS.find(match["month"]) // 3 + 1
        written = f"{match['year']}-{month:02}-{match['day']} {match['time']}"
    build = values.get("createdByBuildNumber") or values.get("buildNumber")
    index.set(
        "about",
        {
            "version": values.get("createdByVersionNumber")
            or (f"build {build}" if build else None),
            "scope": scope,
            "base_url": loader.base_url,
            "timezone": zone,
            "created_at": written,
        },
    )
    settler = _Settler(loader, archive, apart, nested_groups)
    settler.settle(scope, root, whole=exported == "all")


def open_backup(
    source: Source,
    index_dir: str | os.PathLike[str],
    limits: Limits = LIMITS,
    attachments: Source | None = None,
    *,
    progress: Progress | None = None,
    timezone: str | None = None,
    nested_groups: bool | None = None,
) -> ConfluenceBackup:
    """Opens a backup: the path of a ZIP or of the folder it was unpacked in, or an open file.

    The first time it reads the whole XML and leaves an index in ``index_dir``; after that it
    only opens the index. ``progress`` is told how many bytes of the XML are read and how many
    they are, and may raise to stop.

    ``attachments``: a folder or a ZIP with the files, when the backup was made without them: the
    ``attachments`` folder of the server itself will do.

    The dates in the XML are in the time of the server, and most backups say which that was only
    by its short name. ``timezone`` (``"Europe/Rome"``) says it when somebody knows it.

    ``nested_groups``: whether the people of a group inside another count as people of that one,
    for the directories of which the backup does not say it. None: nobody knows, and they do not.
    Only somebody who knows that server can say True: it lets people in.

    ``archive.ArchiveRejected`` when it is not a backup of Confluence, or not one that can be
    read. The backup may be asked from several threads.
    """
    if timezone and _zone(timezone) is None:
        raise ValueError(f"Not a time zone: {timezone}")
    apart_id = "" if attachments is None else fingerprint(attachments)
    # What is said here changes what is in the index: another index for another answer.
    identity = f"{fingerprint(source)}/{apart_id}/{timezone or ''}/{nested_groups}"
    opened: list[Index | Archive] = []
    try:
        index = Index.of(index_dir, "confluence", _SCHEMA, identity)
        opened.append(index)
        archive = open_archive(source, index, limits)
        opened.append(archive)
        apart = None
        if attachments is not None:
            files = Index.of(index_dir, "confluence-attachments", "", apart_id)
            opened.append(files)
            apart = (files, open_archive(attachments, files, limits))
            opened.append(apart[1])
            if not files.complete:
                files.finish()
        if not index.complete:
            files_of = apart[1] if apart else None
            _load(index, archive, files_of, progress, timezone, nested_groups)
            index.finish()
        return ConfluenceBackup(index, archive, apart)
    except BaseException:
        for one in reversed(opened):
            one.close()
        raise
