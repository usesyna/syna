"""An invented backup of Confluence, made in code.

:class:`FakeConfluence` writes what the export of a real one looks like, in the three shapes it
had over the years, so that a test says what is in the wiki and not how the XML is made::

    wiki = FakeConfluence()
    anna = wiki.user("anna", email="owner@example.com")
    wiki.group("staff", "anna", "bruno")
    space = wiki.space("DEV", view=["group:staff"])
    page = wiki.page(space, "Plans", "<p>one</p>", by="anna")
    wiki.edit(page, "<p>two</p>", by="bruno", note="better")
    wiki.restrict(page, "view", "user:anna", "group:board")
    backup = open_backup(io.BytesIO(wiki.zip()), tmp_path)

Everything returns the id of what it made, as text. Somebody who holds a permission is written
``"user:anna"``, ``"group:staff"``, ``"anonymous"`` or ``"logged_in"``. Dates are in UTC and go
on by a minute with each call, unless ``at`` says one.
"""

import io
import random
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr
from zoneinfo import ZoneInfo

START = datetime(2024, 1, 8, 9, 0, tzinfo=UTC)

_PACKAGES = {
    "Page": "com.atlassian.confluence.pages",
    "BlogPost": "com.atlassian.confluence.pages",
    "Comment": "com.atlassian.confluence.pages",
    "Attachment": "com.atlassian.confluence.pages",
    "Draft": "com.atlassian.confluence.pages",
    "PageTemplate": "com.atlassian.confluence.pages.templates",
    "Space": "com.atlassian.confluence.spaces",
    "SpaceDescription": "com.atlassian.confluence.spaces",
    "BodyContent": "com.atlassian.confluence.core",
    "ContentProperty": "com.atlassian.confluence.content",
    "CustomContentEntityObject": "com.atlassian.confluence.content",
    "ConfluenceUserImpl": "com.atlassian.confluence.user",
    "SpacePermission": "com.atlassian.confluence.security",
    "ContentPermission": "com.atlassian.confluence.security",
    "ContentPermissionSet": "com.atlassian.confluence.security",
    "Label": "com.atlassian.confluence.labels",
    "Labelling": "com.atlassian.confluence.labels",
    "OutgoingLink": "com.atlassian.confluence.links",
    "Notification": "com.atlassian.confluence.mail.notification",
    "LikeEntity": "com.atlassian.confluence.like",
    "ConfluenceBandanaRecord": "com.atlassian.confluence.setup.bandana",
    "InternalUser": "com.atlassian.crowd.model.user",
    "InternalGroup": "com.atlassian.crowd.model.group",
    "HibernateMembership": "com.atlassian.crowd.embedded.hibernate2",
    "DirectoryImpl": "com.atlassian.crowd.model.directory",
    "DirectoryMapping": "com.atlassian.crowd.model.application",
    "ApplicationImpl": "com.atlassian.crowd.model.application",
}


@dataclass(frozen=True)
class Ref:
    """Another object, by its class and its id."""

    cls: str
    id: str


@dataclass(frozen=True)
class Enum:
    cls: str
    value: str


@dataclass(frozen=True)
class Raw:
    """Text written as it is, for what no writer of XML would do."""

    xml: str


@dataclass
class Obj:
    cls: str
    id: str
    # None is a value the source does not have; a list is a collection; a dict is a map.
    fields: dict[str, Any] = field(default_factory=dict)


def cdata(text: str) -> str:
    """As Confluence writes it: the end of a CDATA inside gets a space."""
    return f"<![CDATA[{text.replace(']]>', ']] >')}]]>"


class FakeConfluence:
    """``style`` is how the backup is written:

    * ``"hibernate"``: the versions 5.2 to 8.2, with collections and empty tags for no value;
    * ``"stream"``: from 8.3, without most collections, and nothing for no value;
    * ``"names"``: before 5.2, where people are user names and not keys.

    ``scope`` is ``"site"`` (with the accounts, the groups and the settings) or ``"space"``.

    Everybody with an account may use the site, as long as no permission of the site (``permit``
    with None) says who may. ``open_site=False``: the backup does not say it at all.
    """

    def __init__(
        self,
        *,
        scope: str = "site",
        style: str = "hibernate",
        base_url: str | None = "https://wiki.example.com",
        timezone: str = "UTC",
        version: str | None = "8.5.6",
        open_site: bool = True,
    ) -> None:
        self.open_site = open_site
        self.scope, self.style, self.timezone, self.version = scope, style, timezone, version
        self.objects: list[Obj] = []
        self.files: dict[str, bytes] = {}
        # What is added to the XML as it is, after the objects.
        self.xml: list[str] = []
        self.descriptor: dict[str, str] = {}
        self.now = START
        self._next = 1000
        self._by_id: dict[tuple[str, str], Obj] = {}
        self._keys: dict[str, str] = {}
        self._bodies: dict[str, Obj] = {}
        self._sets: dict[tuple[str, str], Obj] = {}
        self._labels: dict[tuple[str, str, str | None], str] = {}
        self._groups: dict[tuple[str, str], str] = {}
        self._accounts: dict[tuple[str, str], str] = {}
        self._attached: dict[tuple[str, str], tuple[Obj, bytes]] = {}
        self._mappings: list[Ref] = []
        self._application: Obj | None = None
        self.main_directory: str | None = None
        if scope == "site" and base_url:
            settings = f"<settings>\n  <baseUrl>{escape(base_url)}</baseUrl>\n</settings>"
            self.add(
                "ConfluenceBandanaRecord",
                context="_GLOBAL",
                key="atlassian.confluence.settings",
                value=settings,
            )

    # --- Objects of any kind ---

    def id(self) -> str:
        self._next += 1
        return str(self._next)

    def add(self, cls: str, id: str | None = None, **fields: Any) -> str:
        """An object of any class, with its properties as they come."""
        obj = Obj(cls, id or self.id(), fields)
        self.objects.append(obj)
        self._by_id[cls, obj.id] = obj
        return obj.id

    def find(self, id: str) -> Obj:
        """A page, a post, a comment, a space... to change something of it by hand."""
        return next(obj for obj in self.objects if obj.id == str(id))

    def tick(self, at: datetime | None = None) -> datetime:
        self.now += timedelta(minutes=1)
        return at or self.now

    def _by(self, field: str, username: str | None) -> dict[str, Any]:
        """Who made or changed something, in the words of the style."""
        if self.style == "names":
            return {f"{field}Name": username}
        return {field: None if username is None else Ref("ConfluenceUserImpl", self.key(username))}

    def key(self, username: str) -> str:
        """The key of a user; one that nobody added is known only by it."""
        return self._keys.setdefault(username, f"{len(self._keys) + 1:032x}")

    # --- People ---

    def directory(
        self, name: str = "Internal", *, active: bool | None = True, nested: bool | None = True
    ) -> str:
        """A directory of accounts. They are asked in the order they are added. ``nested``:
        whether groups in groups count there; None: the directory does not say."""
        attributes = {} if nested is None else {"useNestedGroups": str(nested).lower()}
        directory = self.add(
            "DirectoryImpl",
            name=name,
            lowerName=name.lower(),
            active=active,
            type=Enum("DirectoryType", "INTERNAL"),
            attributes=attributes,
        )
        if self._application is None:
            application = self.add("ApplicationImpl", name="crowd-embedded", active=True)
            self._application = self._by_id["ApplicationImpl", application]
            self._application.fields["attributes"] = {}
            self._application.fields["directoryMappings"] = self._mappings
        self._mappings.append(
            Ref(
                "DirectoryMapping",
                self.add(
                    "DirectoryMapping",
                    application=Ref("ApplicationImpl", self._application.id),
                    directory=Ref("DirectoryImpl", directory),
                ),
            )
        )
        self.main_directory = self.main_directory or directory
        return directory

    def user(
        self,
        username: str,
        *,
        name: str | None = None,
        email: str | None = "",
        active: bool | None = True,
        directory: str | None = None,
        account: bool = True,
    ) -> str:
        """Somebody; their key. ``account=False``: who left, and is only on what they wrote."""
        email = f"{username}@example.com" if email == "" else email
        key = self.key(username)
        if self.style != "names" and ("ConfluenceUserImpl", key) not in self._by_id:
            self.add(
                "ConfluenceUserImpl", key, name=username, lowerName=username.lower(), email=email
            )
        if self.scope == "site" and account:
            directory = directory or self.main_directory or self.directory()
            self._accounts[directory, username.lower()] = self.add(
                "InternalUser",
                name=username,
                lowerName=username.lower(),
                active=active,
                displayName=name or username.title(),
                emailAddress=email,
                directory=Ref("DirectoryImpl", directory),
            )
        return key

    def group(
        self, name: str, *members: str, groups: Iterable[str] = (), directory: str | None = None
    ) -> None:
        """A group with these users, and with these other groups in it. Called again it adds to
        the same group. In the backup of a space nobody says who is in a group."""
        if self.scope != "site":
            return
        directory = directory or self.main_directory or self.directory()
        if (directory, name) not in self._groups:
            self._groups[directory, name] = self.add(
                "InternalGroup",
                name=name,
                lowerName=name.lower(),
                active=True,
                type=Enum("GroupType", "GROUP"),
                directory=Ref("DirectoryImpl", directory),
            )
        parent = Ref("InternalGroup", self._groups[directory, name])
        for member in members:
            if (directory, member.lower()) not in self._accounts:
                self.user(member, directory=directory)
            account = Ref("InternalUser", self._accounts[directory, member.lower()])
            self.add("HibernateMembership", parentGroup=parent, userMember=account)
        for child in groups:
            if (directory, child) not in self._groups:
                self.group(child, directory=directory)
            inner = Ref("InternalGroup", self._groups[directory, child])
            self.add("HibernateMembership", parentGroup=parent, groupMember=inner)

    # --- Permissions ---

    def _holder(self, holder: str, group: str, *, everyone: bool = True) -> dict[str, Any]:
        kind, _, value = holder.partition(":")
        fields: dict[str, Any] = {group: None}
        fields["userName" if self.style == "names" else "userSubject"] = None
        if everyone and self.style != "names":
            fields["allUsersSubject"] = None
        if kind == "group":
            fields[group] = value
        elif kind == "user" and self.style == "names":
            fields["userName"] = value
        elif kind == "user":
            fields["userSubject"] = Ref("ConfluenceUserImpl", self.key(value))
        elif kind == "logged_in":
            fields["allUsersSubject"] = "authenticated-users"
        elif kind != "anonymous":
            raise ValueError(holder)
        return fields

    def permit(self, space: str | None, permission: str, *holders: str) -> None:
        """A permission of a space, or of the whole site when ``space`` is None."""
        for holder in holders:
            at = self.tick()
            permission_id = self.add(
                "SpacePermission",
                type=permission,
                **self._holder(holder, "group"),
                space=None if space is None else Ref("Space", space),
                creationDate=at,
                lastModificationDate=at,
            )
            if space is not None:
                listed = self._by_id["Space", space].fields.setdefault("permissions", [])
                listed.append(Ref("SpacePermission", permission_id))

    def restrict(self, content: str, mode: str, *holders: str) -> str:
        """Keeps a page for some: ``mode`` is ``"view"`` or ``"edit"``."""
        owner = self.find(content)
        found = self._sets.get((content, mode))
        if found is None:
            set_id = self.add(
                "ContentPermissionSet",
                type=mode.title(),
                contentPermissions=[],
                owningContent=Ref(owner.cls, content),
                creationDate=self.tick(),
            )
            found = self._sets[content, mode] = self._by_id["ContentPermissionSet", set_id]
            owner.fields.setdefault("contentPermissionSets", []).append(
                Ref("ContentPermissionSet", set_id)
            )
        for holder in holders:
            permission = self.add(
                "ContentPermission",
                type=mode.title(),
                **self._holder(holder, "groupName", everyone=False),
                owningSet=Ref("ContentPermissionSet", found.id),
                creationDate=self.tick(),
            )
            found.fields["contentPermissions"].append(Ref("ContentPermission", permission))
        return found.id

    # --- Spaces and pages ---

    def space(
        self,
        key: str,
        name: str | None = None,
        *,
        view: Iterable[str] = ("group:confluence-users",),
        edit: Iterable[str] = (),
        personal: bool = False,
        archived: bool = False,
        description: str | None = None,
        by: str | None = None,
        at: datetime | None = None,
    ) -> str:
        at = self.tick(at)
        space = self.add(
            "Space",
            name=name or key,
            key=key,
            lowerKey=key.lower(),
            description=None,
            homePage=None,
            permissions=[],
            **self._by("creator", by),
            creationDate=at,
            **self._by("lastModifier", by),
            lastModificationDate=at,
            spaceType="personal" if personal else "global",
            spaceStatus=Enum("SpaceStatus", "ARCHIVED" if archived else "CURRENT"),
        )
        text = self.add(
            "SpaceDescription",
            space=Ref("Space", space),
            title=None,
            version=1,
            creationDate=at,
            contentStatus="current",
        )
        self._by_id["Space", space].fields["description"] = Ref("SpaceDescription", text)
        if description is not None:
            self._body(text, "SpaceDescription", description, 0)
        self.permit(space, "VIEWSPACE", *view)
        self.permit(space, "EDITSPACE", *edit)
        return space

    def home(self, space: str, page: str) -> None:
        self._by_id["Space", space].fields["homePage"] = Ref("Page", page)

    def _body(self, content: str, cls: str, text: str, kind: int) -> None:
        body = self.add("BodyContent", body=text, content=Ref(cls, content), bodyType=kind)
        self._bodies[content] = self._by_id["BodyContent", body]
        owner = self._by_id[cls, content].fields
        owner["bodyContents"] = [Ref("BodyContent", body)]

    def page(
        self,
        space: str,
        title: str,
        body: str | None = "<p>Hello</p>",
        *,
        parent: str | None = None,
        position: int | None = None,
        by: str | None = None,
        at: datetime | None = None,
        note: str = "",
        status: str = "current",
        wiki: bool = False,
        blog: bool = False,
        draft_of: str | None = None,
    ) -> str:
        """A page or a post. ``status`` may be ``"draft"`` or ``"deleted"`` (in the trash);
        ``draft_of``: what somebody is writing on a page and has not published."""
        cls = "BlogPost" if blog else "Page"
        at = self.tick(at)
        fields: dict[str, Any] = {
            "title": title,
            "lowerTitle": title.lower(),
            "bodyContents": [],
            "version": 1,
            **self._by("creator", by),
            "creationDate": at,
            **self._by("lastModifier", by),
            "lastModificationDate": at,
            "versionComment": note,
            "originalVersion": None if draft_of is None else Ref(cls, draft_of),
            "contentStatus": "draft" if draft_of is not None else status,
            "space": Ref("Space", space),
        }
        if not blog:
            fields["position"] = position
            fields["parent"] = None if parent is None else Ref("Page", parent)
        page = self.add(cls, **fields)
        if body is not None:
            self._body(page, cls, body, 0 if wiki else 2)
        return page

    def blog(self, space: str, title: str, body: str | None = "<p>News</p>", **more: Any) -> str:
        return self.page(space, title, body, blog=True, **more)

    def edit(
        self,
        content: str,
        body: str | None = None,
        *,
        title: str | None = None,
        by: str | None = None,
        note: str = "",
        at: datetime | None = None,
    ) -> str:
        """A new version of a page, of a post or of a comment; the id of the one before."""
        now = self.find(content)
        before = {
            name: value
            for name, value in now.fields.items()
            if name not in ("bodyContents", "contentPermissionSets", "contentProperties", "parent")
        }
        before["originalVersion"] = Ref(now.cls, content)
        old = self.add(now.cls, **before)
        current = self._bodies.get(content)
        if current is not None:
            fields = current.fields
            self._body(old, now.cls, fields["body"], fields["bodyType"])
            if body is not None:
                fields["body"] = body
        if title is not None:
            now.fields.update(title=title, lowerTitle=title.lower())
        now.fields.update(
            **self._by("lastModifier", by),
            version=now.fields["version"] + 1,
            lastModificationDate=self.tick(at),
            versionComment=note,
        )
        now.fields.setdefault("historicalVersions", []).append(Ref(now.cls, old))
        return old

    def property(self, content: str, name: str, value: str | int) -> str:
        """A property of a page, of a comment or of a file."""
        owner = self.find(content)
        prop = self.add(
            "ContentProperty",
            name=name,
            stringValue=value if isinstance(value, str) else None,
            longValue=value if isinstance(value, int) else None,
            dateValue=None,
            content=Ref(owner.cls, content),
        )
        owner.fields.setdefault("contentProperties", []).append(Ref("ContentProperty", prop))
        return prop

    def comment(
        self,
        page: str,
        body: str = "<p>Nice</p>",
        *,
        parent: str | None = None,
        by: str | None = None,
        at: datetime | None = None,
        marker: str | None = None,
        quote: str | None = None,
        resolved: bool = False,
        status: str = "current",
    ) -> str:
        """A comment, on a passage when it has a ``marker`` (the ``ac:ref`` in the body)."""
        at = self.tick(at)
        owner = "owner" if self.style == "names" else "containerContent"
        comment = self.add(
            "Comment",
            title=None,
            bodyContents=[],
            version=1,
            **self._by("creator", by),
            creationDate=at,
            **self._by("lastModifier", by),
            lastModificationDate=at,
            contentStatus=status,
            parent=None if parent is None else Ref("Comment", parent),
            **{owner: Ref(self.find(page).cls, page)},
        )
        self._body(comment, "Comment", body, 2)
        if marker is not None:
            self.property(comment, "inline-comment", "true")
            self.property(comment, "inline-marker-ref", marker)
            self.property(comment, "inline-original-selection", quote or "")
        if resolved:
            self.property(comment, "status", "resolved")
        return comment

    def attach(
        self,
        page: str,
        name: str,
        data: bytes | None = b"data",
        *,
        media_type: str = "text/plain",
        by: str | None = None,
        note: str = "",
        at: datetime | None = None,
    ) -> str:
        """A file on a page; the same name again is a new version of it. ``data=None``: the
        backup names the file and does not have it."""
        at = self.tick(at)
        found = self._attached.get((page, name))
        content = b"" if data is None else data
        if found is not None:
            now, before = found
            fields = {k: v for k, v in now.fields.items() if k != "contentProperties"}
            old = self.add("Attachment", **fields)
            self._by_id["Attachment", old].fields["originalVersion"] = Ref("Attachment", now.id)
            if self.style != "names":
                self.property(old, "FILESIZE", len(before))
                self.property(old, "MEDIA_TYPE", media_type)
                for prop in now.fields.get("contentProperties", ()):
                    values = self._by_id["ContentProperty", prop.id].fields
                    if values["name"] == "FILESIZE":
                        values["longValue"] = len(content)
        else:
            created = {"creationDate": at, **self._by("creator", by)}
            container = Ref(self.find(page).cls, page)
            if self.style == "names":
                fields = {"fileName": name, "contentType": media_type, "content": container}
                fields |= {"attachmentVersion": 0, **created}
            else:
                fields = {"title": name, "lowerTitle": name.lower(), "version": 0, **created}
                fields |= {"contentStatus": "current", "containerContent": container}
            now = self._by_id["Attachment", self.add("Attachment", **fields)]
            if self.style != "names":
                self.property(now.id, "FILESIZE", len(content))
                self.property(now.id, "MEDIA_TYPE", media_type)
        number, comment = "version", "versionComment"
        if self.style == "names":
            number, comment = "attachmentVersion", "comment"
            now.fields["fileSize"] = len(content)
        now.fields[number] += 1
        now.fields[comment] = note
        now.fields["lastModificationDate"] = at
        now.fields |= self._by("lastModifier", by)
        self._attached[page, name] = (now, content)
        if data is not None:
            self.files[f"attachments/{page}/{now.id}/{now.fields[number]}"] = data
        return now.id

    def label(
        self, content: str, name: str, *, prefix: str = "global", by: str | None = None
    ) -> None:
        """``prefix``: ``global``, ``my`` (of one person), ``team`` (of a space) or ``system``."""
        owner = by if prefix == "my" else None
        label = self._labels.get((prefix, name, owner))
        if label is None:
            label = self._labels[prefix, name, owner] = self.add(
                "Label", name=name, namespace=prefix, **self._by("owningUser", owner)
            )
        self.add(
            "Labelling",
            label=Ref("Label", label),
            content=Ref(self.find(content).cls, content),
            **self._by("owningUser", by),
            labelableId=int(content),
            labelableType="CONTENT",
        )

    def template(
        self, name: str, body: str, *, space: str | None = None, description: str | None = None
    ) -> str:
        return self.add(
            "PageTemplate",
            name=name,
            description=description,
            content=body,
            space=None if space is None else Ref("Space", space),
            version=1,
            bodyType=2,
        )

    # --- The backup ---

    def _date(self, value: datetime) -> str:
        local = value.astimezone(ZoneInfo(self.timezone))
        return f"{local:%Y-%m-%d %H:%M:%S}.{local.microsecond // 1000:03}"

    def _text(self, value: Any) -> str:
        if isinstance(value, Raw):
            return value.xml
        if isinstance(value, bool):
            return str(value).lower()
        if isinstance(value, int):
            return str(value)
        if isinstance(value, datetime):
            return self._date(value)
        if self.style == "stream" and "<" not in value and "\n" not in value:
            return escape(value)
        return cdata(value)

    def _property(self, name: str, value: Any) -> str:
        if value is None:
            return "" if self.style == "stream" else f'<property name="{name}"/>'
        if isinstance(value, Ref):
            id_name = "key" if value.cls == "ConfluenceUserImpl" else "id"
            return (
                f'<property name="{name}" class="{value.cls}" package="{_PACKAGES[value.cls]}">'
                f'<id name="{id_name}">{value.id}</id>\n</property>'
            )
        if isinstance(value, Enum):
            return (
                f'<property name="{name}" enum-class="{value.cls}" package="x">'
                f"{value.value}</property>"
            )
        if isinstance(value, list):
            # From 8.3 only these are written.
            if self.style == "stream" and name != "contentProperties":
                return ""
            inside = "".join(
                f'<element class="{ref.cls}" package="{_PACKAGES[ref.cls]}">'
                f'<id name="id">{ref.id}</id>\n</element>'
                for ref in value
            )
            return f'<collection name="{name}" class="java.util.Collection">{inside}</collection>'
        if isinstance(value, dict):
            inside = "".join(
                f'<element name={quoteattr(key)} type="string">{cdata(text)}</element>'
                for key, text in value.items()
            )
            return f'<collection name="{name}" class="java.util.Map">{inside}</collection>'
        return f'<property name="{name}">{self._text(value)}</property>'

    def _object(self, obj: Obj) -> str:
        id_name = "key" if obj.cls == "ConfluenceUserImpl" else "id"
        lines = [
            f'<object class="{obj.cls}" package="{_PACKAGES.get(obj.cls, "com.example")}">',
            f'<id name="{id_name}">{obj.id}</id>',
            *(self._property(name, value) for name, value in obj.fields.items()),
            "</object>",
        ]
        return "\n".join(line for line in lines if line)

    def _entrance(self) -> list[Obj]:
        said = any(
            obj.cls == "SpacePermission"
            and obj.fields.get("space") is None
            and obj.fields.get("type") in ("USECONFLUENCE", "SYSTEMADMINISTRATOR")
            for obj in self.objects
        )
        if self.scope != "site" or not self.open_site or said:
            return []
        fields = {"type": "USECONFLUENCE", **self._holder("logged_in", "group"), "space": None}
        return [Obj("SpacePermission", "999", fields)]

    def entities(self, *, shuffle: int | None = None) -> str:
        """The XML. ``shuffle``: with the objects in another order, the same for each number."""
        objects = [self._object(obj) for obj in [*self.objects, *self._entrance()]] + self.xml
        if shuffle is not None:
            random.Random(shuffle).shuffle(objects)
        inside = "\n".join(objects)
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<hibernate-generic datetime="{self._date(self.now)[:19]}">\n'
            f"{inside}\n</hibernate-generic>"
        )

    def contents(self, *, shuffle: int | None = None) -> dict[str, bytes]:
        """The files of the backup, by path."""
        local = self.now.astimezone(ZoneInfo(self.timezone))
        values = {
            "buildNumber": "9012",
            "createdByBuildNumber": "9012",
            "backupAttachments": "true",
        }
        values["exportType"] = "all" if self.scope == "site" else "space"
        if self.scope == "space":
            values["spaceKey"] = next(
                (obj.fields["key"] for obj in self.objects if obj.cls == "Space"), ""
            )
        if self.version is not None:
            values["createdByVersionNumber"] = self.version
        values |= self.descriptor
        lines = [f"#{local:%a %b %d %H:%M:%S %Z %Y}", *(f"{k}={v}" for k, v in values.items())]
        # A half of an emoji on its own is what some backups have.
        xml = self.entities(shuffle=shuffle).encode("utf-8", "surrogatepass")
        return {
            "entities.xml": xml,
            "exportDescriptor.properties": "\n".join(lines).encode(),
            **self.files,
        }

    def zip(self, *, shuffle: int | None = None) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path, data in self.contents(shuffle=shuffle).items():
                archive.writestr(path, data)
        return buffer.getvalue()

    def write(self, path: Path, *, shuffle: int | None = None) -> Path:
        """The backup as a ZIP on the disk."""
        path.write_bytes(self.zip(shuffle=shuffle))
        return path

    def folder(self, path: Path, *, shuffle: int | None = None) -> Path:
        """The backup unpacked."""
        for name, data in self.contents(shuffle=shuffle).items():
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            (path / name).write_bytes(data)
        return path
