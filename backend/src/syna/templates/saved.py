"""Projects saved as templates: what a template keeps, who receives what, and how a project
is made from one.

Saving
------
A workspace admin, the person who can create projects, saves a project they read as a
template of the workspace. The snapshot keeps the tree of document pages and databases (with
their properties and views) as the saver reads it. Private pages, whiteboards and HTML pages
are left out. With ``include_content`` it also keeps the text of the pages, the rows with the
pages and databases under them, the files they show and the image covers. The templates of
the rows of a database come with it, whole or, from a private project and in another
workspace, by name and icon only: what a view or a rule starts rows from is there. With
``include_automations`` the rules of the project that refer to nothing but what the template
keeps (never webhooks or connection actions, nor the rules an agent wrote, which run within
the limits of its token).

References are settled when the template is saved. What points at a part of the template is
kept and points at its copy in each new project: mentions, relations, page values, embedded
views. Everything else is cut: a mention of another page of the project becomes its title when
that page is no more confidential than the text around it, and citations, people, files the
saver cannot read, embedded whiteboards and synced blocks are dropped.

Using
-----
Every part of the snapshot keeps its level, and follows its original: a part whose original
was raised comes at the new level, and one whose original was made private, purged or moved
to another workspace no longer comes. Who uses the template receives the parts at or
below their own clearance in the workspace of the template, at their own level or the new
project's, whichever is higher. An instance admin may make a template available to every
workspace: there only the parts at the lowest level of the template's workspace travel, they
take the new project's level, and they come as structure only, even from a template saved
with content: the page tree with empty pages, the databases with their properties and views,
the rules, and no text, rows or files. No content leaves its workspace through a template.
The text and rows of a private project never leave it: such a project is saved as structure
only, and a project made private later keeps them back. Text
built from other content, and the title of its page, keep the restrictions of the original
page: they are copied only in the template's workspace, while that page exists, where its
readers may read every source; elsewhere the page comes untitled and empty. Rules are created
paused, and a project being made holds the template and the originals as they were read.
"""

import copy
import io
import re
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Literal
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import HTTPException, status
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from syna import events, permissions, weblinks
from syna.automations import envelope
from syna.automations.models import AutomationRule
from syna.automations.schemas import RuleDefinition
from syna.databases import forms as database_forms
from syna.databases import pull_requests, status_rules
from syna.databases import rows as database_rows
from syna.databases import views as database_views
from syna.databases.access import get_database
from syna.databases.form_schemas import FormSettings
from syna.databases.models import (
    Database,
    DatabaseForm,
    DatabaseRow,
    DatabaseTemplate,
    DatabaseView,
    DatabaseViewLayout,
)
from syna.databases.properties import (
    AUTOMATIC,
    COMPUTED,
    OPTION_TYPES,
    PropertyType,
    Schema,
    clean_value,
    default_schema,
    fits,
    without_source,
)
from syna.errors import ApiError
from syna.pages import dependencies, document
from syna.pages import service as pages
from syna.pages.models import ContentDependency, Page, PageKind
from syna.pages.realtime import rooms
from syna.permissions import Principal, ProjectAccess, WorkspaceAccess
from syna.skills import service as skills
from syna.skills.models import Skill
from syna.skills.schemas import SkillCreate
from syna.storage import service as storage
from syna.storage.backend import BlobNotFound, get_storage
from syna.storage.models import Attachment, AttachmentPurpose
from syna.templates import project_catalog
from syna.templates.models import SavedProjectTemplate
from syna.workspaces.models import (
    ConfidentialityLevel,
    Project,
    ProjectVisibility,
    Role,
    RowPageLayout,
    Workspace,
)

type Json = dict[str, Any]

# A template never holds more pages and rows than this, nor more files.
MAX_PARTS = 1000
MAX_FILES = 200
# Actions that reach outside Syna stay with the project they were set up for.
_OUTGOING = frozenset({"webhook", "connection_action"})
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_DETACHED_BLOCKS = frozenset(
    {document.WHITEBOARD_BLOCK, document.HTML_PAGE_BLOCK, document.SYNCED_BLOCK}
)
_REFERENCES = frozenset(
    {PropertyType.RELATION, PropertyType.PAGE, PropertyType.MENTION, PropertyType.FILES}
)
# Blocks a reader's browser loads from their address (see "Attachments" in syna.pages.document).
_MEDIA = frozenset({"image", "video", "audio", "file"})

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class SaveProjectTemplate(BaseModel):
    name: Name
    description: str = Field(default="", max_length=500)
    include_content: bool = Field(
        default=False,
        description="Also keep the text of the pages, the rows and their files. Who uses the "
        "template receives only what their clearance reads.",
    )
    include_automations: bool = Field(
        default=False, description="Keep the project's rules; new projects get them paused."
    )
    include_skills: bool = Field(
        default=False,
        description="Bring the skills of the project: new projects get them as drafts to "
        "approve. Never those of a private project.",
    )


class UpdateProjectTemplate(BaseModel):
    """Only the fields present change."""

    name: Name | None = None
    description: str | None = Field(default=None, max_length=500)
    instance_wide: bool | None = Field(
        default=None,
        description="Offer the template to every workspace of the instance: only an instance "
        "admin turns it on.",
    )


class RefreshProjectTemplate(BaseModel):
    include_content: bool | None = Field(default=None, description="Null keeps the choice.")
    include_automations: bool | None = Field(default=None, description="Null keeps the choice.")
    include_skills: bool | None = Field(default=None, description="Null keeps the choice.")


class SavedProjectTemplateOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    icon: str | None
    include_content: bool
    include_automations: bool
    instance_wide: bool
    source_project_id: uuid.UUID | None
    pages: int
    databases: int
    rows: int
    files: int
    automations: int
    skills: int
    updated_at: datetime
    deleted_at: datetime | None


def _not_found() -> ApiError:
    return ApiError(404, "project_template.not_found", "Project template not found")


def _too_large(what: str, limit: int) -> ApiError:
    return ApiError(
        status.HTTP_409_CONFLICT,
        "project_template.too_large",
        f"This project has more {what} than a template keeps ({limit})",
        params={"limit": limit},
    )


class _Bytes:
    """A file already read, offered as an upload."""

    def __init__(self, data: bytes) -> None:
        self._data = io.BytesIO(data)

    async def read(self, size: int = -1) -> bytes:
        return self._data.read(size)


async def _read_blob(key: str) -> bytes | None:
    try:
        return b"".join([chunk async for chunk in await get_storage().open(key)])
    except BlobNotFound:
        return None


# --- Content ------------------------------------------------------------------


def _paragraph() -> Json:
    return {"type": "paragraph"}


def _attachment_targets(attrs: Json) -> set[str]:
    found: set[str] = set()
    for value in attrs.values():
        if isinstance(value, str):
            found.update(match.lower() for match in document.ATTACHMENT_URL.findall(value))
    return found


def _elsewhere(kind: Any, attrs: Json) -> bool:
    """Whether a media block loads something from outside Syna: a copy would call that host
    each time it is opened."""
    if kind not in _MEDIA:
        return False
    url = attrs.get("url")
    return isinstance(url, str) and bool(url.strip()) and not document.ATTACHMENT_URL.search(url)


def _link_hrefs(content: Any) -> Iterable[str]:
    """The addresses of the links of a document (marks on its text)."""
    for node in document.nodes(content):
        for mark in node.get("marks") or []:
            if not isinstance(mark, dict) or mark.get("type") != "link":
                continue
            attrs = mark.get("attrs")
            if isinstance(attrs, dict) and isinstance(href := attrs.get("href"), str):
                yield href


def _linked_page(href: str) -> str | None:
    """The page a link to the web app opens (see :mod:`syna.weblinks`), wherever it is
    served from."""
    try:
        path = urlsplit(href.strip()).path
    except ValueError:
        return None
    found = weblinks.reference(path)
    return str(found[1]) if found is not None and found[0] == "page" else None


def _links(node: Json, link: Callable[[str], str | None]) -> Json:
    """``node`` with each of its links pointing where ``link`` says; one it gives no address
    for keeps only its text."""
    marks = node.get("marks")
    if not isinstance(marks, list):
        return node
    kept = []
    for mark in marks:
        if isinstance(mark, dict) and mark.get("type") == "link":
            attrs = mark.get("attrs") if isinstance(mark.get("attrs"), dict) else {}
            href = attrs.get("href")
            target = link(href) if isinstance(href, str) else None
            if target is None:
                continue
            mark = {**mark, "attrs": {**attrs, "href": target}}
        kept.append(mark)
    if kept:
        return {**node, "marks": kept}
    return {key: value for key, value in node.items() if key != "marks"}


def _walk(node: Json, visit: Callable[[Json], Json | None]) -> Json | None:
    """Rebuild a node depth first; ``visit`` returns the node to keep, a replacement or None."""
    result = visit(node)
    if result is None or not isinstance(result.get("content"), list):
        return result
    return {
        **result,
        "content": [
            kept
            for child in result["content"]
            if isinstance(child, dict) and (kept := _walk(child, visit)) is not None
        ],
    }


def _detach(
    content: Json,
    *,
    level: int,
    parts: set[str],
    databases: set[str],
    files: set[str],
    titles: dict[str, tuple[str, int]],
) -> Json:
    """Cut what a saved page points at outside the template (see the module notes). A link
    to a page of the template or to a file it keeps stays; any other keeps only its text."""

    def link(href: str) -> str | None:
        shown = {match.lower() for match in document.ATTACHMENT_URL.findall(href)}
        if shown:
            return href if len(shown) == 1 and shown <= files else None
        return href if _linked_page(href) in parts else None

    def visit(node: Json) -> Json | None:
        kept = cut(node)
        return _links(kept, link) if kept is not None else None

    def cut(node: Json) -> Json | None:
        kind = node.get("type")
        attrs = node.get("attrs") or {}
        if kind in (document.USER_MENTION, document.MEMORY_CITATION):
            return None
        if kind == document.DATE_MENTION:
            return {**node, "attrs": {**attrs, "remind": ""}}
        if kind == document.PAGE_MENTION:
            target = str(attrs.get(document.MENTION_ATTRIBUTE, "")).lower()
            if target in parts:
                return node
            title, rank = titles.get(target, ("", level + 1))
            return {"type": "text", "text": title} if title and rank <= level else None
        if kind in _DETACHED_BLOCKS or _elsewhere(kind, attrs):
            return _paragraph()
        if kind == document.BUTTON and (_linked_page(str(attrs.get("url") or "")) or None) not in (
            None,
            *parts,
        ):
            return _paragraph()
        if (target := document.button_database(node)) and str(target) not in databases:
            return _paragraph()
        if kind == document.DATABASE_VIEW_BLOCK and (
            str(attrs.get(document.DATABASE_ATTRIBUTE, "")).lower() not in databases
        ):
            return _paragraph()
        if _attachment_targets(attrs) - files:
            return _paragraph()
        return node

    return _walk(content, visit) or {"type": "doc", "content": []}


def _relink(
    content: Json,
    *,
    ids: dict[str, str],
    views: dict[str, str],
    files: dict[str, str],
    withheld: set[str],
    page_path: Callable[[str], str],
) -> Json:
    """Point the references a template page keeps at their copies in the new project; drop
    those whose target the reader does not receive. A file is shown by the plain path of its
    copy, whatever host or query its address had, and a link to a page opens its copy at
    ``page_path``, in the copy of the view and of the row it opened (``v``, ``row``); any other
    link, or one whose view or row the reader does not receive, keeps only its text. A block
    showing a database of ``withheld`` goes (see :func:`_withheld_database`)."""

    def relinked(value: Any) -> Any:
        if not isinstance(value, str) or not document.ATTACHMENT_URL.search(value):
            return value
        [shown] = {match.lower() for match in document.ATTACHMENT_URL.findall(value)}
        return f"/api/v1/attachments/{files[shown]}/content"

    def link(href: str) -> str | None:
        shown = {match.lower() for match in document.ATTACHMENT_URL.findall(href)}
        if shown:
            return relinked(href) if len(shown) == 1 and shown <= files.keys() else None
        target = ids.get(_linked_page(href) or "")
        if target is None:
            return None
        try:
            asked = parse_qs(urlsplit(href.strip()).query)
        except ValueError:
            return None
        query = {}
        for key, copies in (("v", views), ("row", ids)):
            if key in asked:
                copied = copies.get(asked[key][0].strip().lower())
                if copied is None:
                    return None
                query[key] = copied
        return page_path(target) + (f"?{urlencode(query)}" if query else "")

    def visit(node: Json) -> Json | None:
        kept = relink(node)
        return _links(kept, link) if kept is not None else None

    def relink(node: Json) -> Json | None:
        kind = node.get("type")
        attrs = node.get("attrs") or {}
        if _elsewhere(kind, attrs):
            return _paragraph()
        if kind == document.PAGE_MENTION:
            target = ids.get(str(attrs.get(document.MENTION_ATTRIBUTE, "")).lower())
            if target is None:
                return None
            return {**node, "attrs": {**attrs, document.MENTION_ATTRIBUTE: target}}
        if (pressed := document.button_database(node)) is not None:
            copied = document.button_copy(node, ids) if str(pressed) not in withheld else None
            return copied or _paragraph()
        if kind == document.BUTTON:
            # Any other button opens an address: of a page of the template, its copy.
            url = str(attrs.get("url") or "")
            if _linked_page(url) is None:
                return node
            target = link(url)
            return {**node, "attrs": {**attrs, "url": target}} if target else _paragraph()
        if kind == document.DATABASE_VIEW_BLOCK:
            shown_database = str(attrs.get(document.DATABASE_ATTRIBUTE, "")).lower()
            target = ids.get(shown_database)
            if target is None or shown_database in withheld:
                return _paragraph()
            shown_view = str(attrs.get(document.VIEW_ATTRIBUTE) or "").lower()
            view = views.get(shown_view, "")
            if shown_view and not view:
                # Without the view it showed, the block would show the database's first one.
                return _paragraph()
            return {
                **node,
                "attrs": {
                    **attrs,
                    document.DATABASE_ATTRIBUTE: target,
                    document.VIEW_ATTRIBUTE: view,
                },
            }
        if not _attachment_targets(attrs):
            return node
        if any(
            len(found := _attachment_targets({key: value})) > 1 or found - files.keys()
            for key, value in attrs.items()
        ):
            return _paragraph()
        return {**node, "attrs": {key: relinked(value) for key, value in attrs.items()}}

    return _walk(content, visit) or {"type": "doc", "content": []}


# --- Snapshot -------------------------------------------------------------------


def _schema(properties: list[Json], databases: set[str]) -> list[Json]:
    """The properties a copy keeps: a relation to a database left out goes, and so do the
    rollups that read through it. Pull requests move no status of a copy."""
    kept = [
        prop
        for prop in without_source(properties)
        if prop.get("type") != PropertyType.RELATION
        or str((prop.get("config") or {}).get("database_id", "")).lower() in databases
    ]
    relations = {prop["id"] for prop in kept if prop.get("type") == PropertyType.RELATION}
    return [
        status_rules.copied(pull_requests.copied(prop))
        for prop in kept
        if prop.get("type") != PropertyType.ROLLUP
        or (prop.get("config") or {}).get("relation_property_id") in relations
    ]


def _stored_values(properties: list[Json], values: Json) -> Json:
    """The values of a row a template keeps: what is stored, without people, as a row would
    take it now. One that no longer fits its property (an option since removed) reads as
    empty, as it does everywhere else; of several options, those still there are kept."""
    schema = Schema(properties)
    kept: Json = {}
    for key, value in values.items():
        prop = schema.get(key)
        if (
            value is None
            or prop is None
            or prop.type in COMPUTED | AUTOMATIC
            or prop.type is PropertyType.PERSON
            or not fits(prop, value)
        ):
            continue
        if prop.type is PropertyType.MULTI_SELECT:
            value = [item for item in value if prop.option(item) is not None]
        if prop.type not in _REFERENCES:
            try:
                value = clean_value(prop, value, stored=True)
            except HTTPException:
                continue
        if value not in (None, []):
            kept[key] = value
    return kept


def _form(settings: Json) -> Json:
    """What a form view keeps of its settings: its fields and texts, without the people it
    notifies or asks for and without the address it sends respondents to."""
    return {
        **settings,
        "enabled": False,
        "notify_user_ids": [],
        "redirect_url": None,
        "fields": [
            field
            for field in settings.get("fields", [])
            if field.get("property_type") != PropertyType.PERSON
        ],
    }


def _form_settings(name: str, form: Json, properties: list[Json]) -> Json:
    """The settings of a copied form: the fields of the properties the copy kept, with the
    options it kept. A hidden field keeps its default only while it still fits the property;
    respondents choose among no options. It starts closed and unpublished."""
    schema = Schema(properties)
    fields = []
    for field in form.get("fields", []):
        prop = schema.get(str(field.get("property_id", "")))
        if prop is None or prop.type != field.get("property_type"):
            continue
        if prop.type in OPTION_TYPES:
            field = {
                **field,
                "option_ids": [item for item in field.get("option_ids", []) if prop.option(item)],
            }
            if not field["option_ids"] and not field.get("hidden"):
                continue
        if field.get("hidden"):
            try:
                database_forms._project(
                    name, FormSettings.model_validate({"fields": [field]}), schema
                )
            except (ValidationError, HTTPException):
                continue
        fields.append(field)
    try:
        settings = FormSettings.model_validate({**_form(form), "fields": fields})
        database_forms._project(name, settings, schema)
    except (ValidationError, HTTPException):
        settings = FormSettings()
    return settings.model_dump(mode="json")


def _uuids(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        # A mention writes a person as @ and the id.
        if _UUID.fullmatch(bare := value.removeprefix("@")):
            yield bare.lower()
    elif isinstance(value, dict):
        for item in value.values():
            yield from _uuids(item)
    elif isinstance(value, list):
        for item in value:
            yield from _uuids(item)


def _replace_ids(value: Any, ids: dict[str, str]) -> Any:
    if isinstance(value, str) and _UUID.fullmatch(value):
        return ids[value.lower()]
    if isinstance(value, dict):
        return {key: _replace_ids(item, ids) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_ids(item, ids) for item in value]
    return value


def _rule_literals(definition: Json, types_of: dict[str, dict[str, Any]]) -> list[tuple[Any, ...]]:
    """Where a rule compares or sets a value of a property of a database of ``types_of`` (by
    database, the types of its properties) that names no row, page or person: text, a number
    or an option, whatever its form, never taken for a part of the template."""
    trigger, action = definition.get("trigger") or {}, definition.get("action") or {}
    found: list[tuple[Any, ...]] = []

    def literal(database: Any, prop: Any) -> bool:
        types = types_of.get(str(database).lower(), {})
        return prop in types and types[prop] not in _NAMING

    def tree(node: Any, path: tuple[Any, ...], types: dict[str, Any]) -> None:
        if not isinstance(node, dict):
            return
        for join in ("and", "or"):
            if isinstance(node.get(join), list):
                for index, child in enumerate(node[join]):
                    tree(child, (*path, join, index), types)
                return
        if node.get("property") in types and not _names(node, types):
            found.append((*path, "value"))

    def scope(path: tuple[Any, ...], rows: Any) -> None:
        if not isinstance(rows, dict):
            return
        for index, entry in enumerate(rows.get("filters") or []):
            if literal(rows.get("database_id"), entry.get("property")):
                found.append((*path, "filters", index, "value"))

    if action.get("type") == "digest":
        scope(("action", "rows"), action.get("rows"))
    if action.get("type") != "database_action":
        return found
    database = action.get("database_id")
    if trigger.get("type") == "property_changed" and literal(database, trigger.get("property")):
        found.extend([("trigger", "from_value"), ("trigger", "to")])
    scope(("action",), action)
    if action.get("operation") == "create_row":
        found.extend(
            ("action", "values", prop)
            for prop in action.get("values") or {}
            if literal(database, prop)
        )
    tree(action.get("filter"), ("action", "filter"), types_of.get(str(database).lower(), {}))
    for index, step in enumerate(action.get("steps") or []):
        target = step.get("target_database_id") if step.get("type") == "create_row" else database
        for place, value in enumerate(step.get("values") or []):
            if value.get("source", "value") == "value" and literal(target, value.get("property")):
                found.append(("action", "steps", index, "values", place, "value"))
    return found


def _own_row_values(action: Json, types_of: dict[str, dict[str, Any]], known: set[str]) -> Json:
    """The action of a rule that makes a row, without the values that name a person or a row
    the template does not keep, as the rows of a template lose theirs."""
    if action.get("operation") != "create_row" or not action.get("values"):
        return action
    types = types_of.get(str(action.get("database_id")).lower(), {})
    return {
        **action,
        "values": {
            prop: value
            for prop, value in action["values"].items()
            if types.get(prop) not in _NAMING or not set(_uuids(value)) - known
        },
    }


def _at(value: Any, path: tuple[Any, ...]) -> Any:
    for key in path:
        value = value[key] if isinstance(value, (dict, list)) else None
    return value


def _with_literals(definition: Json, paths: list[tuple[Any, ...]], source: Json | None) -> Json:
    """``definition`` with the value at each of ``paths`` taken from ``source``, or None
    without one: what is left names parts of the template only."""
    copied = copy.deepcopy(definition)
    for path in paths:
        parent = _at(copied, path[:-1])
        if isinstance(parent, dict) and path[-1] in parent:
            parent[path[-1]] = _at(source, path) if source is not None else None
    return copied


def _snapshot_types(snapshot: Json) -> dict[str, dict[str, Any]]:
    return {
        node["id"]: {prop["id"]: prop.get("type") for prop in node["database"]["properties"]}
        for node in snapshot.get("pages", [])
        if "database" in node
    }


def _types(value: Any) -> set[str]:
    found = set()
    if isinstance(value, dict):
        if isinstance(value.get("type"), str):
            found.add(value["type"])
        for item in value.values():
            found |= _types(item)
    elif isinstance(value, list):
        for item in value:
            found |= _types(item)
    return found


async def _snapshot(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    *,
    include_content: bool,
    include_automations: bool,
    include_skills: bool = False,
) -> Json:
    """What the caller reads of the project, as a template keeps it (see the module notes)."""
    project_id = access.project_id

    async def refuse_private() -> None:
        # Not everyone in the workspace reads it: its text and rows never leave it.
        visibility = await session.scalar(
            select(permissions.readership())
            .where(Project.id == project_id)
            .execution_options(populate_existing=True)
        )
        if include_content and visibility == ProjectVisibility.PRIVATE:
            raise ApiError(
                409,
                "project_template.private_content",
                "The text and rows of a project not everyone opens stay in it: "
                "save its structure only",
            )

    await refuse_private()
    readable = (
        pages.visible_pages(principal, project_id=project_id)
        .with_only_columns(Page)
        .where(Page.trashed_at.is_(None), Page.audience_id.is_(None))
    )
    if include_content:
        # Rooms store in their own transactions: flush them before the tree is locked.
        for page_id in await session.scalars(
            readable.with_only_columns(Page.id).where(Page.kind.in_((PageKind.DOC, PageKind.ROW)))
        ):
            await rooms.flush(page_id)
    # The lock holds the project row: it stays as it is read now until the save commits.
    await pages.lock_tree(session, project_id)
    await refuse_private()
    found = list(
        await session.scalars(
            readable.order_by(Page.position, Page.id).execution_options(populate_existing=True)
        )
    )
    children: dict[uuid.UUID | None, list[Page]] = {}
    for page in found:
        children.setdefault(page.parent_id, []).append(page)
    tree: list[Page] = []
    row_pages: list[Page] = []

    def walk(parent: Page | None) -> None:
        # The pages and databases under a row come with it, each after its parent.
        for page in children.get(parent.id if parent is not None else None, []):
            if parent is not None and parent.kind is PageKind.DATABASE:
                if page.kind is PageKind.ROW and include_content:
                    row_pages.append(page)
                    walk(page)
            elif page.kind in (PageKind.DOC, PageKind.DATABASE):
                tree.append(page)
                walk(page)

    walk(None)
    database_ids = {page.id for page in tree if page.kind is PageKind.DATABASE}
    kept = [*tree, *row_pages]
    if len(kept) > MAX_PARTS:
        raise _too_large("pages and rows", MAX_PARTS)
    part_ids = {str(page.id) for page in kept}
    databases = {
        database.id: database
        for database in await session.scalars(select(Database).where(Database.id.in_(database_ids)))
    }
    # Text, values and the inputs they were built from are read in one statement, so they
    # are of one moment: an input withdrawn meanwhile took its text out with it, or neither
    # is seen yet. Text and rows built from other content keep the restrictions of their
    # original: they travel only while the original is there to inherit them from, with
    # every input they were built from (one withdrawn since is no longer among them).
    documents = {page.id for page in kept if include_content and page.kind is not PageKind.DATABASE}
    values: dict[uuid.UUID, DatabaseRow] = {}
    contents: dict[uuid.UUID, Json] = {}
    with_inputs: dict[uuid.UUID, set[str]] = {}
    states: dict[uuid.UUID, bytes] = {}
    for page_id, state, row, source_ids in await session.execute(
        select(
            Page.id,
            case((Page.id.in_(documents), Page.state), else_=None),
            DatabaseRow,
            ContentDependency.source_ids,
        )
        .outerjoin(
            DatabaseRow,
            and_(DatabaseRow.id == Page.id, Page.id.in_([page.id for page in row_pages])),
        )
        .outerjoin(ContentDependency, ContentDependency.target_id == Page.id)
        .where(Page.id.in_([page.id for page in found]))
        .execution_options(populate_existing=True)
    ):
        if state is not None:
            states[page_id] = state
        if row is not None:
            values[page_id] = row
        if source_ids is not None:
            with_inputs.setdefault(page_id, set()).update(str(item) for item in source_ids)
    for page_id, state in states.items():
        _, snapshot = document.derive(document.for_copy(state))
        if snapshot is not None:
            contents[page_id] = snapshot
    private = (
        await session.scalar(select(permissions.readership()).where(Project.id == project_id))
        == ProjectVisibility.PRIVATE
    )
    row_templates: dict[uuid.UUID, list[DatabaseTemplate]] = {}
    template_contents: dict[uuid.UUID, Json] = {}
    for row_template in await session.scalars(
        select(DatabaseTemplate)
        .where(DatabaseTemplate.database_id.in_(database_ids))
        .options(undefer(DatabaseTemplate.state))
        .order_by(DatabaseTemplate.position, DatabaseTemplate.id)
    ):
        row_templates.setdefault(row_template.database_id, []).append(row_template)
        if row_template.state is not None and not private:
            _, snapshot = document.derive(document.for_copy(row_template.state))
            if snapshot is not None:
                template_contents[row_template.id] = snapshot
    # A title built from other content (an answer named after its question) is content too: a
    # mention of such a page outside the template is not written out as its title.
    titles = {
        str(page.id): (page.title, page.level_rank) for page in found if page.id not in with_inputs
    }

    # Files: those the pages show and the rows hold, that the caller reads in this project.
    wanted: set[uuid.UUID] = set()
    for snapshot in (*contents.values(), *template_contents.values()):
        wanted |= document.attachment_ids(snapshot)
        # The files its links open.
        for href in _link_hrefs(snapshot):
            for match in document.ATTACHMENT_URL.findall(href):
                try:
                    wanted.add(uuid.UUID(match))
                except ValueError:
                    continue
    if include_content:
        # The image of a cover, which its page owns.
        wanted.update(
            page.cover_attachment_id
            for page in kept
            if page.cover_attachment_id is not None and page.kind is not PageKind.DATABASE
        )
    for page in row_pages:
        database = databases[page.parent_id]  # type: ignore[index]
        row = values.get(page.id)
        for prop in database.properties:
            if prop.get("type") == PropertyType.FILES and row is not None:
                for item in row.values.get(prop["id"]) or []:
                    try:
                        wanted.add(uuid.UUID(str(item)))
                    except ValueError:
                        continue
    for database_id, items in row_templates.items():
        kept_files = {
            prop["id"]
            for prop in databases[database_id].properties
            if prop.get("type") == PropertyType.FILES
        }
        for item in items if not private else []:
            for key in kept_files:
                for file_id in (item.values or {}).get(key) or []:
                    try:
                        wanted.add(uuid.UUID(str(file_id)))
                    except ValueError:
                        continue
    attachments = (
        list(
            await session.scalars(
                select(Attachment)
                .where(
                    Attachment.id.in_(wanted),
                    Attachment.project_id == project_id,
                    Attachment.trashed_at.is_(None),
                    Attachment.level_rank <= access.clearance_rank,
                    Attachment.audience_id.is_(None),
                    Attachment.size_bytes <= storage.upload_limit_bytes(),
                )
                .order_by(Attachment.id)
            )
        )
        if wanted
        else []
    )
    if len(attachments) > MAX_FILES:
        raise _too_large("files", MAX_FILES)
    files: dict[str, Json] = {}
    for attachment in attachments:
        data = await _read_blob(attachment.storage_key)
        if data is None:
            continue
        owned = await storage.create_owned_attachment(
            session,
            _Bytes(data),
            workspace_id=access.workspace_id,
            user_id=access.user_id,
            file_name=attachment.file_name,
            content_type=attachment.content_type,
        )
        files[str(attachment.id)] = {"id": str(owned.id), "level": attachment.level_rank}

    def detached(page: Page, content: Json | None) -> Json | None:
        if content is None:
            return None
        return _detach(
            content,
            level=page.level_rank,
            parts=part_ids,
            databases={str(item) for item in database_ids},
            files=set(files),
            titles=titles,
        )

    def row_template(page: Page, item: DatabaseTemplate, properties: list[Json]) -> Json:
        kept = {
            "id": str(item.id),
            "name": item.name,
            "icon": item.icon,
            "title": item.title,
            "values": _stored_values(properties, item.values or {}),
            "body": item.body,
            "content": detached(page, template_contents.get(item.id)),
        }
        return _bare_row_template(kept) if private else kept

    owned_views: dict[uuid.UUID, list[Json]] = {}
    if include_content:
        for view in await session.scalars(
            select(DatabaseView)
            .where(
                DatabaseView.page_id.in_([page.id for page in kept]),
                DatabaseView.database_id.in_(database_ids),
                DatabaseView.deleted_at.is_(None),
            )
            .order_by(DatabaseView.position, DatabaseView.id)
        ):
            owned_views.setdefault(view.page_id, []).append(  # type: ignore[arg-type]
                {
                    "id": str(view.id),
                    "database": str(view.database_id),
                    "name": view.name,
                    "layout": view.layout.value,
                    "config": copy.deepcopy(view.active_config),
                }
            )

    def part(page: Page) -> Json:
        return {
            "id": str(page.id),
            "title": page.title,
            "icon": page.icon,
            "level": page.level_rank,
            "full_width": page.full_width,
            "show_subpages": page.show_subpages,
            "show_backlinks": page.show_backlinks,
            "page_layout": page.page_layout,
            "cover_token": page.cover_token,
            "cover_offset": page.cover_offset,
            "cover_file": str(page.cover_attachment_id)
            if str(page.cover_attachment_id) in files
            else None,
            "content": detached(page, contents.get(page.id)),
            "views": owned_views.get(page.id, []),
            # Its title, its text and, for a row, its values may come from its inputs.
            "restricted": page.id in with_inputs,
            "inputs": sorted(with_inputs.get(page.id, ())),
            "answer": page.has_inserted_answer and page.id in contents,
        }

    # Each part after its parent: the pages and databases under the rows of a database follow
    # it, in the order of the rows.
    in_tree = {page.id for page in tree}
    rows_of: dict[uuid.UUID, list[Page]] = {}
    ordered: list[Page] = []

    def arrange(parent_id: uuid.UUID | None) -> None:
        for page in children.get(parent_id, []):
            if page.id not in in_tree:
                continue
            ordered.append(page)
            if page.kind is not PageKind.DATABASE:
                arrange(page.id)
                continue
            rows_of[page.id] = sorted(
                (row for row in row_pages if row.parent_id == page.id),
                key=lambda row: _row_order(values.get(row.id), row.id),
            )
            for row in rows_of[page.id]:
                arrange(row.id)

    arrange(None)
    nodes: list[Json] = []
    view_ids: set[str] = set()
    for page in ordered:
        node = {
            **part(page),
            "parent": str(page.parent_id) if page.parent_id else None,
            "kind": page.kind.value,
        }
        if page.kind is PageKind.DATABASE:
            database = databases[page.id]
            rows = rows_of[page.id]
            properties = [
                copy.deepcopy(prop) for prop in database.properties if not prop.get("deleted_at")
            ]
            own_views = list(
                await session.scalars(
                    select(DatabaseView)
                    .where(
                        DatabaseView.database_id == page.id,
                        DatabaseView.page_id.is_(None),
                        DatabaseView.deleted_at.is_(None),
                    )
                    .order_by(DatabaseView.position, DatabaseView.created_at, DatabaseView.id)
                )
            )
            forms = {
                form.id: form.settings
                for form in await session.scalars(
                    select(DatabaseForm).where(
                        DatabaseForm.id.in_(
                            [
                                view.id
                                for view in own_views
                                if view.layout is DatabaseViewLayout.FORM
                            ]
                        )
                    )
                )
            }
            database_views = [
                {
                    "id": str(view.id),
                    "name": view.name,
                    "layout": view.layout.value,
                    "position": view.position,
                    "config": copy.deepcopy(view.active_config),
                    **({"form": _form(forms[view.id])} if view.id in forms else {}),
                }
                for view in own_views
            ]
            view_ids.update(view["id"] for view in database_views)
            node["database"] = {
                "description": database.description,
                "task_settings": copy.deepcopy(database.task_settings or {}),
                "row_layout": database.page_layout,
                "properties": properties,
                "views": database_views,
                "row_templates": [
                    row_template(page, item, properties) for item in row_templates.get(page.id, [])
                ],
                "rows": [
                    {
                        **part(row),
                        "values": _stored_values(
                            properties, values[row.id].values if row.id in values else {}
                        ),
                        # Sent through a public form: no one wrote it, and it stays untrusted.
                        "anonymous": row.id in values and values[row.id].public_form_submission,
                    }
                    for row in rows
                ],
            }
        nodes.append(node)
    view_ids.update(view["id"] for views in owned_views.values() for view in views)

    rules: list[Json] = []
    if include_automations:
        known = {
            str(project_id),
            *part_ids,
            *view_ids,
            *(str(item.id) for items in row_templates.values() for item in items),
        }
        types_of = {
            str(database_id): {
                prop["id"]: prop.get("type")
                for prop in database.properties
                if not prop.get("deleted_at")
            }
            for database_id, database in databases.items()
        }
        for rule in await session.scalars(
            select(AutomationRule)
            .where(
                AutomationRule.project_id == project_id,
                AutomationRule.default_key.is_(None),
                # A rule an agent wrote runs within the limits of its token, which a copy
                # made by someone else could not keep.
                AutomationRule.envelope.is_(None),
            )
            .order_by(AutomationRule.created_at, AutomationRule.id)
        ):
            definition = {
                "trigger": rule.trigger,
                "conditions": rule.conditions,
                "action": _own_row_values(rule.action, types_of, known),
            }
            named = _with_literals(definition, _rule_literals(definition, types_of), None)
            if _types(rule.action) & _OUTGOING or set(_uuids(named)) - known:
                continue
            rules.append({"name": rule.name, **copy.deepcopy(definition)})
    return {
        "version": 1,
        "project": str(project_id),
        "pages": nodes,
        "files": files,
        "automations": rules,
        # Only which ones: their content is read when a project is made, by who makes it, as
        # it is then and only while they may read it. None: not asked for.
        "skills": [
            str(skill_id)
            for skill_id in await session.scalars(
                skills.visible_skills(principal, project_id=project_id)
                .with_only_columns(Skill.id)
                .where(Skill.trashed_at.is_(None))
                .order_by(Skill.name, Skill.id)
            )
        ]
        if include_skills and not private
        else ([] if include_skills else None),
    }


def _row_layout(spec: Json) -> RowPageLayout | None:
    """Templates saved before a database could follow its project hold ``page_layout``, where
    stacked was the value of who never chose."""
    if "row_layout" in spec:
        value = spec["row_layout"]
    else:
        value = spec.get("page_layout")
        value = None if value == "stacked" else value
    return None if value is None else RowPageLayout(value)


def _bare_row_template(template: Json) -> Json:
    """A template of rows without what was written in it: what names it still finds it."""
    return {**template, "title": "", "values": {}, "body": "", "content": None}


def _withheld_database(spec: Json) -> Json:
    """A database whose schema, views and rows keep the restrictions of its original, where
    they may not come: it comes untitled, with a name column and no description or rows, and
    starts with a plain table. The views of it that other pages show stay behind too, with
    the blocks that show them, and so do the rules that name it."""
    return {
        **spec,
        "description": "",
        "task_settings": {},
        "properties": default_schema(),
        "views": [],
        "rows": [],
        "row_templates": [],
    }


def _structure_only(spec: Json) -> Json:
    """A database as another workspace receives it: its properties and views, without the
    text written in it. No description; its forms keep their fields, without their
    description, confirmation, help texts and defaults, and without the hidden fields that
    exist only for their defaults."""

    def form(settings: Json) -> Json:
        return {
            **settings,
            "description": "",
            "confirmation": "",
            "fields": [
                {**field, "help_text": "", "default": None}
                for field in settings.get("fields", [])
                if not field.get("hidden")
            ],
        }

    return {
        **spec,
        "description": "",
        "views": [
            {**view, "form": form(view["form"])} if "form" in view else view
            for view in spec.get("views", [])
        ],
        "row_templates": [_bare_row_template(item) for item in spec.get("row_templates", [])],
    }


def _row_order(row: DatabaseRow | None, row_id: uuid.UUID) -> tuple[bool, float, str]:
    position = row.position if row is not None else None
    return (position is None, position or 0.0, str(row_id))


@dataclass(frozen=True, slots=True)
class _Now:
    """What the originals of a template are now: their levels, those made private, those in a
    private project (their text and rows stay there), the levels of the files outside private
    projects, and the inputs of the originals whose content was built from other content."""

    levels: dict[str, int]
    private: set[str]
    held: set[str]
    files: dict[str, int]
    inputs: dict[str, set[str]]


@dataclass(frozen=True, slots=True)
class _Reader:
    """Who uses a template: the levels they receive and whether they are in another workspace."""

    admits: Callable[[int], bool]
    foreign: bool
    now: _Now
    project: str


def _part_ids(snapshot: Json) -> list[uuid.UUID]:
    found = []
    for node in snapshot.get("pages", []):
        found.append(uuid.UUID(node["id"]))
        found.extend(uuid.UUID(row["id"]) for row in node.get("database", {}).get("rows", []))
    return found


async def _now(
    session: AsyncSession, template: SavedProjectTemplate, *, hold: bool = False
) -> _Now:
    """With ``hold``, the originals, their projects, inputs and files stay as they are read
    until the caller commits: a level raised, a page made private or an input withdrawn
    meanwhile waits for it.

    They are held in the order a withdrawal takes them: the projects, which a change of
    visibility takes first; the originals with content of their own, which may be the inputs
    withdrawn; the records of the inputs of the others; then what the withdrawal changes after
    them: those others, the rows of such a database and the pages right under them; last the
    files, whose covers go with the pages. A withdrawal and the project wait for each other,
    never each for the other.

    A file counts only while it is in a project that is not private: one moved since into a
    private project stays there, whatever page of the template still shows it.
    """
    snapshot = template.snapshot
    levels: dict[str, int] = {}
    private: set[str] = set()
    held: set[str] = set()
    parts = [
        part
        for node in snapshot.get("pages", [])
        for part in [node, *node.get("database", {}).get("rows", [])]
    ]
    built = [uuid.UUID(part["id"]) for part in parts if part.get("restricted")]
    # What a withdrawal of the inputs of ``built`` closes, and the pages it moves out of them.
    closed = {part["id"] for part in parts if part.get("restricted")}
    for node in snapshot.get("pages", []):
        if node["id"] in closed:
            closed.update(row["id"] for row in node.get("database", {}).get("rows", []))
    after = closed | {
        node["id"] for node in snapshot.get("pages", []) if node.get("parent") in closed
    }
    file_ids = [uuid.UUID(key) for key in snapshot.get("files", {})]

    if hold:
        await session.execute(
            select(Project.id)
            .where(
                or_(
                    Project.id.in_(
                        select(Page.project_id).where(
                            Page.id.in_([uuid.UUID(part["id"]) for part in parts])
                        )
                    ),
                    Project.id.in_(
                        select(Attachment.project_id).where(Attachment.id.in_(file_ids))
                    ),
                ),
                Project.workspace_id == template.workspace_id,
            )
            .order_by(Project.id)
            .with_for_update(read=True)
        )

    async def read(ids: list[uuid.UUID]) -> None:
        originals = (
            select(Page.id, Page.level_rank, Page.audience_id, permissions.readership())
            .join(Project, Project.id == Page.project_id)
            .where(Page.id.in_(ids), Page.workspace_id == template.workspace_id)
            .order_by(Page.id)
        )
        for page_id, rank, audience_id, visibility in await session.execute(
            originals.with_for_update(read=True) if hold else originals
        ):
            levels[str(page_id)] = rank
            if audience_id is not None:
                private.add(str(page_id))
            if visibility == ProjectVisibility.PRIVATE:
                held.add(str(page_id))

    await read([uuid.UUID(part["id"]) for part in parts if part["id"] not in after])
    inputs: dict[str, set[str]] = {}
    if built:
        records = (
            select(ContentDependency.target_id, ContentDependency.source_ids)
            .where(ContentDependency.target_id.in_(built))
            .order_by(ContentDependency.id)
        )
        for target_id, source_ids in await session.execute(
            records.with_for_update(read=True) if hold else records
        ):
            inputs.setdefault(str(target_id), set()).update(str(item) for item in source_ids)
    if after:
        await read([uuid.UUID(part["id"]) for part in parts if part["id"] in after])
    attachments = (
        select(Attachment.id, Attachment.level_rank, permissions.readership())
        .join(Project, Project.id == Attachment.project_id)
        .where(
            Attachment.id.in_(file_ids),
            Attachment.workspace_id == template.workspace_id,
            Attachment.level_rank.is_not(None),
        )
        .order_by(Attachment.id)
    )
    files = {
        str(attachment_id): rank
        for attachment_id, rank, visibility in await session.execute(
            attachments.with_for_update(read=True) if hold else attachments
        )
        if visibility != ProjectVisibility.PRIVATE
    }
    return _Now(levels, private, held, files, inputs)


async def _reader(
    session: AsyncSession,
    template: SavedProjectTemplate,
    access: WorkspaceAccess | ProjectAccess,
    *,
    hold: bool = False,
) -> _Reader:
    """Which parts of the template a user of it receives (see the module notes); ``hold``
    keeps the originals as they are read (see :func:`_now`)."""
    now = await _now(session, template, hold=hold)
    # Snapshots name the project they were saved from; the first ones did not.
    project = template.snapshot.get("project") or str(template.source_project_id)
    if template.workspace_id == access.workspace_id:
        clearance = access.clearance_rank
        return _Reader(lambda rank: rank <= clearance, False, now, project)
    lowest = await session.scalar(
        select(func.min(ConfidentialityLevel.rank)).where(
            ConfidentialityLevel.workspace_id == template.workspace_id
        )
    )
    return _Reader(lambda rank: lowest is not None and rank <= lowest, True, now, project)


def _file_targets(content: Json | None) -> set[str]:
    found: set[str] = set()
    for node in document.nodes(content):
        found |= _attachment_targets(node.get("attrs") or {})
    for href in _link_hrefs(content):
        found.update(match.lower() for match in document.ATTACHMENT_URL.findall(href))
    return found


_GROUP_KEYS = ("group_order", "hidden_groups")
_CHART_PROPERTIES = ("axis", "split", "value", "comparison_date")
# The properties whose filter operands name a row, a page or a person.
_NAMING = frozenset(
    {
        PropertyType.RELATION,
        PropertyType.PAGE,
        PropertyType.MENTION,
        PropertyType.PERSON,
        PropertyType.CREATED_BY,
        PropertyType.LAST_EDITED_BY,
    }
)


def _names(leaf: Json, types: dict[str, Any]) -> bool:
    """Whether the operand of a filter condition names a row, a page or a person: by the type
    of its property, or, for one awaiting repair, whenever it has the form of an id and was not
    recorded as written for text. Any other operand is the text, number or date it reads as."""
    if leaf.get("needs_repair") is True:
        return leaf.get("reference") != "literal"
    return types.get(leaf.get("property")) in _NAMING


def _remap_filter(node: Any, types: dict[str, Any], ids: dict[str, str]) -> Any:
    if not isinstance(node, dict):
        return node
    for join in ("and", "or"):
        if isinstance(node.get(join), list):
            return {**node, join: [_remap_filter(child, types, ids) for child in node[join]]}
    if _names(node, types):
        return {**node, "value": _remap(node.get("value"), ids)}
    return node


def _view_config(config: Json, properties: list[Json], ids: dict[str, str]) -> Json | None:
    """The configuration of a view in a copy whose parts are ``ids`` (each part received, to
    its copy) and whose database has ``properties``; None when the view names something the
    copy lacks: a part not received, a row, page or person of elsewhere, or a property left
    out in its filter or chart. Without it, the view would show what it was meant to leave
    out. The other options of a property left out go, as when a property is deleted."""
    retained = {prop["id"] for prop in properties}
    types = {prop["id"]: prop.get("type") for prop in properties}
    leaves = database_views._filter_leaves(config.get("filter"))
    named = {key: value for key, value in config.items() if key not in (*_GROUP_KEYS, "filter")}
    if any(
        item not in ids
        for item in [
            *_uuids(named),
            *(item for leaf in leaves if _names(leaf, types) for item in _uuids(leaf.get("value"))),
        ]
    ):
        return None
    if any(leaf.get("property") not in retained for leaf in leaves):
        return None
    chart = config.get("chart")
    if isinstance(chart, dict) and any(
        chart.get(key) is not None and chart.get(key) not in retained for key in _CHART_PROPERTIES
    ):
        return None
    kept = database_views._prune_config(config, lambda prop: prop not in retained)
    for key in _GROUP_KEYS:
        # A group of a row or a person the copy does not have is no longer a group there.
        kept[key] = [
            item
            for item in kept.get(key) or []
            if not (isinstance(item, str) and _UUID.fullmatch(item)) or item.lower() in ids
        ]
    return {
        key: _remap_filter(value, types, ids) if key == "filter" else _remap(value, ids)
        for key, value in kept.items()
    }


def _rollup_copy(
    prop: Json, related: dict[str, dict[str, Any]], ids: dict[str, str]
) -> Json | None:
    """A property of a copy whose parts are ``ids``, where a rollup filters the rows of the
    database each relation of ``related`` reads, by the types of its properties: its filter
    names the copies of the rows and pages it named. None for a rollup whose filter names a
    row, page or person the copy lacks: without it, it would count what it was meant to leave
    out."""
    config = prop.get("config") or {}
    tree = config.get("filter")
    if prop.get("type") != PropertyType.ROLLUP or not tree:
        return prop
    types = related.get(config.get("relation_property_id"), {})
    leaves = database_views._filter_leaves(tree)
    if any(
        item not in ids
        for leaf in leaves
        if _names(leaf, types)
        for item in _uuids(leaf.get("value"))
    ):
        return None
    return {**prop, "config": {**config, "filter": _remap_filter(tree, types, ids)}}


def _readable(snapshot: Json, reader: _Reader, *, preview: bool = False) -> Json:
    """The parts of a snapshot a reader receives.

    A part comes at the higher of its saved level and the level of its original now, and not
    at all once its original is private, gone or in another workspace; its children come
    only with it. The text and rows whose original is now in a private project stay behind,
    and in another workspace all of them do: there a template is structure only. A
    ``preview`` leaves out the text that keeps the restrictions of its original too: whether
    it comes is known only when the project is created. The schemas lose
    the relations to databases left out, the views those that name what is not received, the files
    are those the parts kept still show, and the rules those that refer to nothing else.
    """
    now = reader.now

    def admitted(part: Json) -> bool:
        # An original gone, or moved to another workspace, no longer says how far its part
        # was restricted since: the part stays behind.
        if part["id"] in now.private or part["id"] not in now.levels:
            return False
        return reader.admits(max(part["level"], now.levels[part["id"]]))

    def held(part: Json) -> bool:
        # In another workspace a template is structure only: no text, rows or files.
        return reader.foreign or part["id"] in now.held

    def text(part: Json) -> Json:
        # A copy: what is cut here is not cut from the template. The image of a cover is
        # content too, and stays behind with the text.
        if part.get("restricted") and (reader.foreign or preview):
            # Its title may come from its inputs too: until the project is made, it has none.
            return {**part, "title": "", "content": None, "views": [], "cover_file": None}
        if held(part):
            return {**part, "content": None, "views": [], "cover_file": None}
        return dict(part)

    nodes: list[Json] = []
    kept: set[str] = set()
    withheld: set[str] = set()
    for node in snapshot.get("pages", []):
        if not admitted(node) or (node["parent"] is not None and node["parent"] not in kept):
            continue
        kept.add(node["id"])
        node = text(node)
        if "database" in node:
            spec = node["database"]
            if reader.foreign:
                spec = _structure_only(spec)
            if node.get("restricted") and (reader.foreign or preview):
                spec = _withheld_database(spec)
                withheld.add(node["id"])
                # Here it may still come whole, where the new project's readers read its
                # sources: that is known only when the project is made.
                node["conditional"] = not reader.foreign
            node["database"] = {
                **spec,
                "rows": [text(row) for row in spec["rows"] if admitted(row) and not held(row)],
                "row_templates": [
                    _bare_row_template(item) if held(node) else item
                    for item in spec.get("row_templates", [])
                ],
            }
            kept.update(row["id"] for row in node["database"]["rows"])
        nodes.append(node)
    databases = {node["id"] for node in nodes if "database" in node}
    schemas = {
        node["id"]: _schema(node["database"]["properties"], databases)
        for node in nodes
        if "database" in node
    }
    row_templates = {
        item["id"]
        for node in nodes
        if "database" in node
        for item in node["database"]["row_templates"]
    }
    received = {part: part for part in kept | row_templates}

    def views(found: list[Json], database: str | None = None) -> list[Json]:
        shown = []
        for view in found:
            if (database or view.get("database", "")) in withheld:
                continue
            properties = schemas.get(database or view.get("database", ""))
            config = (
                _view_config(view["config"], properties, received)
                if properties is not None
                else None
            )
            if config is not None:
                shown.append({**view, "config": config})
        return shown

    shown: set[str] = set()
    known: set[str] = {reader.project, *kept, *row_templates}
    for node in nodes:
        parts_of = [node, *node.get("database", {}).get("rows", [])]
        for part in parts_of:
            part["views"] = views(part.get("views", []))
            known.update(view["id"] for view in part["views"])
            shown |= _file_targets(part.get("content"))
            if part.get("cover_file"):
                shown.add(part["cover_file"])
        if "database" not in node:
            continue
        spec = node["database"]
        spec["properties"] = schemas[node["id"]]
        for item in spec["row_templates"]:
            shown |= _file_targets(item["content"])
        spec["views"] = views(spec["views"], node["id"])
        known.update(view["id"] for view in spec["views"])
        file_properties = {
            prop["id"] for prop in spec["properties"] if prop.get("type") == PropertyType.FILES
        }
        for row in (*spec["rows"], *spec["row_templates"]):
            for key in file_properties:
                shown.update(str(item).lower() for item in row["values"].get(key) or [])
    rules = []
    types_of = _snapshot_types(snapshot)
    for rule in snapshot.get("automations", []):
        definition = {key: rule[key] for key in ("trigger", "conditions", "action")}
        conditions = definition["conditions"] or {}
        named = _with_literals(definition, _rule_literals(definition, types_of), None)
        if set(_uuids(named)) - known:
            continue
        # Elsewhere, a database withheld never comes whole: neither do the rules naming it.
        if reader.foreign and set(_uuids(named)) & withheld:
            continue
        if reader.foreign and (
            conditions.get("min_level_rank") is not None
            or conditions.get("max_level_rank") is not None
        ):
            continue
        rules.append(rule)
    return {
        **snapshot,
        "pages": nodes,
        "files": {
            key: value
            for key, value in snapshot.get("files", {}).items()
            if key in shown
            and key in now.files
            and reader.admits(max(value["level"], now.files[key]))
        },
        "automations": rules,
        "skills": [] if reader.foreign else snapshot.get("skills") or [],
    }


# --- Who uses what -----------------------------------------------------------------


def _usable(workspace_id: uuid.UUID) -> Select[tuple[SavedProjectTemplate]]:
    return (
        select(SavedProjectTemplate)
        .where(
            SavedProjectTemplate.deleted_at.is_(None),
            or_(
                SavedProjectTemplate.workspace_id == workspace_id,
                and_(
                    SavedProjectTemplate.instance_wide,
                    permissions.active_workspace(SavedProjectTemplate.workspace_id),
                ),
            ),
        )
        .order_by(func.lower(SavedProjectTemplate.name), SavedProjectTemplate.id)
    )


async def received(
    session: AsyncSession,
    template: SavedProjectTemplate,
    access: WorkspaceAccess | ProjectAccess,
    *,
    preview: bool = False,
) -> Json:
    """What the caller receives of a template; a ``preview`` before the project is made."""
    return _readable(template.snapshot, await _reader(session, template, access), preview=preview)


async def catalog(
    session: AsyncSession, access: WorkspaceAccess
) -> list[project_catalog.ProjectTemplateOut]:
    """The plan of each saved template the caller may use, as they would receive it.

    Only the people who create projects, the admins of the workspace, use them."""
    if not access.role.at_least(Role.ADMIN):
        return []
    return [
        project_catalog.saved_plan(
            str(template.id),
            template.name,
            template.description,
            instance_wide=template.instance_wide,
            # Elsewhere it brings its structure only.
            include_content=template.include_content
            and template.workspace_id == access.workspace_id,
            snapshot=await received(session, template, access, preview=True),
        )
        for template in await session.scalars(_usable(access.workspace_id))
    ]


def _counts(snapshot: Json) -> dict[str, int]:
    nodes = snapshot.get("pages", [])
    return {
        "pages": sum(1 for node in nodes if "database" not in node),
        "databases": sum(1 for node in nodes if "database" in node),
        "rows": sum(len(node["database"]["rows"]) for node in nodes if "database" in node),
        "files": len(snapshot.get("files", {})),
        "automations": len(snapshot.get("automations", [])),
        "skills": len(snapshot.get("skills") or []),
    }


async def template_out(
    session: AsyncSession, template: SavedProjectTemplate, access: WorkspaceAccess
) -> SavedProjectTemplateOut:
    """A saved template as one of its managers sees it: the counts are of what they read."""
    return SavedProjectTemplateOut(
        id=template.id,
        name=template.name,
        description=template.description,
        icon=template.icon,
        include_content=template.include_content,
        include_automations=template.include_automations,
        instance_wide=template.instance_wide,
        source_project_id=template.source_project_id,
        updated_at=template.updated_at,
        deleted_at=template.deleted_at,
        **_counts(await received(session, template, access)),
    )


# --- Managing ------------------------------------------------------------------------


async def _record(session: AsyncSession, action: str, template: SavedProjectTemplate) -> None:
    await events.emit(
        session,
        f"project_template.{action}",
        workspace_id=template.workspace_id,
        target_type="project_template",
        target_id=template.id,
        metadata={
            "source_project_id": template.source_project_id,
            "include_content": template.include_content,
            "include_automations": template.include_automations,
            "instance_wide": template.instance_wide,
        },
    )


async def save_template(
    session: AsyncSession, principal: Principal, access: ProjectAccess, args: SaveProjectTemplate
) -> SavedProjectTemplateOut:
    """Save the project as a template of its workspace; the caller commits."""
    manager = await permissions.require_workspace_access(
        session, principal, access.workspace_id, Role.ADMIN
    )
    project = await session.get_one(Project, access.project_id)
    snapshot = await _snapshot(
        session,
        principal,
        access,
        include_content=args.include_content,
        include_automations=args.include_automations,
        include_skills=args.include_skills,
    )
    template = SavedProjectTemplate(
        workspace_id=access.workspace_id,
        source_project_id=project.id,
        created_by_id=principal.user_id,
        name=args.name,
        description=args.description,
        icon=project.icon,
        include_content=args.include_content,
        include_automations=args.include_automations,
        snapshot=snapshot,
    )
    session.add(template)
    await session.flush()
    await session.refresh(template)
    await _record(session, "save", template)
    return await template_out(session, template, manager)


async def _managed(
    session: AsyncSession, principal: Principal, template_id: uuid.UUID
) -> tuple[SavedProjectTemplate, WorkspaceAccess]:
    template = await session.scalar(
        select(SavedProjectTemplate)
        .where(SavedProjectTemplate.id == template_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if template is None:
        raise _not_found()
    access = await permissions.get_workspace_access(session, principal, template.workspace_id)
    if access is None or not access.role.at_least(Role.ADMIN):
        raise _not_found()
    return template, access


async def _keep_offered(
    session: AsyncSession, principal: Principal, template: SavedProjectTemplate
) -> None:
    """A template offered to every workspace stays so only while an instance admin publishes
    what it holds: a new snapshot, name or description, or one brought back, from anyone else
    is kept in its workspace until it is offered again."""
    if template.instance_wide and not (
        principal.token_id is None and await permissions.is_instance_admin(session, principal)
    ):
        template.instance_wide = False
        await _record(session, "workspace", template)


async def list_project_templates(
    session: AsyncSession, principal: Principal, access: ProjectAccess
) -> list[SavedProjectTemplateOut]:
    """The templates saved from a project, deleted ones included, for its workspace admins."""
    manager = await permissions.require_workspace_access(
        session, principal, access.workspace_id, Role.ADMIN
    )
    return [
        await template_out(session, template, manager)
        for template in await session.scalars(
            select(SavedProjectTemplate)
            .where(
                SavedProjectTemplate.source_project_id == access.project_id,
                SavedProjectTemplate.workspace_id == access.workspace_id,
            )
            .order_by(func.lower(SavedProjectTemplate.name), SavedProjectTemplate.id)
        )
    ]


async def list_workspace_templates(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID
) -> list[SavedProjectTemplateOut]:
    """Every template saved in a workspace, deleted ones included, for its admins: also those
    whose project is gone, which only this list still reaches."""
    manager = await permissions.require_workspace_access(
        session, principal, workspace_id, Role.ADMIN
    )
    return [
        await template_out(session, template, manager)
        for template in await session.scalars(
            select(SavedProjectTemplate)
            .where(SavedProjectTemplate.workspace_id == workspace_id)
            .order_by(func.lower(SavedProjectTemplate.name), SavedProjectTemplate.id)
        )
    ]


async def update_template(
    session: AsyncSession, principal: Principal, template_id: uuid.UUID, args: UpdateProjectTemplate
) -> SavedProjectTemplateOut:
    template, manager = await _managed(session, principal, template_id)
    described = (args.name not in (None, template.name)) or (
        args.description not in (None, template.description)
    )
    if args.name is not None:
        template.name = args.name
    if args.description is not None:
        template.description = args.description
    if args.instance_wide is None:
        if described:
            # Every workspace reads the name and the description of a template offered to all.
            await _keep_offered(session, principal, template)
    elif args.instance_wide and (described or not template.instance_wide):
        # Offering a template to every workspace, or what it says there, widens who reads it.
        permissions.ensure_browser_session(principal)
        if not await permissions.is_instance_admin(session, principal):
            raise ApiError(
                403,
                "project_template.instance_admin",
                "Only an instance admin offers a template to every workspace",
            )
    if args.instance_wide is not None and args.instance_wide != template.instance_wide:
        template.instance_wide = args.instance_wide
        await _record(session, "instance_wide" if args.instance_wide else "workspace", template)
    await session.flush()
    await session.refresh(template)
    await _record(session, "update", template)
    return await template_out(session, template, manager)


async def refresh_template(
    session: AsyncSession,
    principal: Principal,
    template_id: uuid.UUID,
    args: RefreshProjectTemplate,
) -> SavedProjectTemplateOut:
    """Save the project the template came from again, as it is now."""
    template, manager = await _managed(session, principal, template_id)
    if template.deleted_at is not None:
        raise _not_found()
    project_id = template.source_project_id
    access = (
        await permissions.get_project_access(session, principal, project_id) if project_id else None
    )
    if access is None or access.workspace_id != template.workspace_id:
        raise ApiError(
            409,
            "project_template.source_gone",
            "The project this template was saved from is no longer available",
        )
    permissions.ensure_role(access, Role.EDITOR)
    if args.include_content is not None:
        template.include_content = args.include_content
    elif (
        await session.scalar(
            select(permissions.readership()).where(Project.id == access.project_id)
        )
        == ProjectVisibility.PRIVATE
    ):
        # Not everyone reads the project any more: its text and rows stay in it from now on.
        template.include_content = False
    if args.include_automations is not None:
        template.include_automations = args.include_automations
    previous = [uuid.UUID(file["id"]) for file in template.snapshot.get("files", {}).values()]
    template.snapshot = await _snapshot(
        session,
        principal,
        access,
        include_content=template.include_content,
        include_automations=template.include_automations,
        include_skills=args.include_skills
        if args.include_skills is not None
        else template.snapshot.get("skills") is not None,
    )
    project = await session.get_one(Project, access.project_id)
    template.icon = project.icon
    await _keep_offered(session, principal, template)
    await storage.purge_attachments(session, previous)
    await session.flush()
    await session.refresh(template)
    await _record(session, "refresh", template)
    return await template_out(session, template, manager)


async def delete_template(
    session: AsyncSession, principal: Principal, template_id: uuid.UUID, *, restore: bool = False
) -> SavedProjectTemplateOut:
    template, manager = await _managed(session, principal, template_id)
    if restore != (template.deleted_at is not None):
        raise _not_found()
    if restore:
        await _keep_offered(session, principal, template)
    template.deleted_at = None if restore else func.now()
    await session.flush()
    await session.refresh(template)
    await _record(session, "restore" if restore else "delete", template)
    return await template_out(session, template, manager)


# --- Using -----------------------------------------------------------------------------


def _remap(value: Any, ids: dict[str, str]) -> Any:
    """``value`` with the ids of the template's parts pointing at their copies; other ids,
    such as people, stay as they are."""
    if isinstance(value, str) and _UUID.fullmatch(value):
        return ids.get(value.lower(), value)
    if isinstance(value, dict):
        return {key: _remap(item, ids) for key, item in value.items()}
    if isinstance(value, list):
        return [_remap(item, ids) for item in value]
    return value


async def _copy_skill(
    session: AsyncSession, principal: Principal, access: ProjectAccess, skill_id: uuid.UUID
) -> None:
    """A skill of the template as a draft of the new project, for its admins to approve: the
    published version, or the draft of one never approved. Nothing when the caller cannot
    read it now, or its project was made private since."""
    found = await skills.find_skill(session, principal, skill_id)
    if found is None or found.skill.trashed_at is not None:
        return
    visibility, workspace_id = (
        await session.execute(
            select(permissions.readership(), Project.workspace_id).where(
                Project.id == found.skill.project_id
            )
        )
    ).one()
    if (
        visibility == ProjectVisibility.PRIVATE
        or workspace_id != access.workspace_id
        or found.skill.level_rank > access.clearance_rank
    ):
        return
    published = await skills.published_version(session, found)
    if published is None:
        # A draft is for the editors of its project.
        try:
            found = await skills.get_skill(session, principal, skill_id, Role.EDITOR)
        except HTTPException:
            return
    snapshot = published[1] if published else await skills.draft_snapshot(session, found.skill)
    await skills.create_skill(
        session,
        principal,
        access,
        SkillCreate(
            name=snapshot.name,
            description=snapshot.description,
            body=snapshot.body,
            files=skills._files_in(dict(snapshot.files)),
        ),
        min_level_rank=found.skill.level_rank,
    )


async def apply_saved_template(
    session: AsyncSession,
    principal: Principal,
    access: ProjectAccess,
    template_id: uuid.UUID,
    *,
    skip: set[str],
) -> SavedProjectTemplate:
    """Fill a new project with what the caller receives of a saved template."""
    permissions.ensure_role(access, Role.EDITOR)
    # The caller's role and clearance stay as they are read now until the project is made:
    # a change of their membership waits for it.
    await permissions.lock_membership(session, principal, access.workspace_id)
    access = await permissions.require_project_access(
        session, principal, access.project_id, Role.EDITOR
    )
    workspace = await permissions.require_workspace_access(
        session, principal, access.workspace_id, Role.ADMIN
    )
    project = await session.get_one(Project, access.project_id)
    # The project was authorized before the lock: its default level is checked again against
    # the clearance now held.
    permissions.ensure_can_assign_level(workspace, project.default_level_rank)
    # Held until the project is made: saving the template again or changing it waits.
    template = await session.scalar(
        _usable(workspace.workspace_id)
        .where(SavedProjectTemplate.id == template_id)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if template is None:
        raise _not_found()
    # Leaving out the rules of a template without any leaves out nothing.
    if unknown := skip - {"automations"}:
        raise ApiError(
            422,
            "project_template.part",
            "These parts are not optional in this template",
            params={"parts": sorted(unknown)},
        )
    # The originals decide what comes, as they are until the project is made.
    reader = await _reader(session, template, access, hold=True)
    foreign = reader.foreign
    snapshot = _readable(template.snapshot, reader)
    ranks = sorted(
        await session.scalars(
            select(ConfidentialityLevel.rank).where(
                ConfidentialityLevel.workspace_id == access.workspace_id
            )
        )
    )

    def level(part: Json, floor: int) -> int | None:
        saved = max(part["level"], reader.now.levels.get(part["id"], part["level"]))
        wanted = floor if foreign else max(saved, floor)
        found = next((item for item in ranks if item >= wanted), None)
        return found if found is not None and found <= access.clearance_rank else None

    ids: dict[str, str] = {reader.project: str(project.id)}
    levels: dict[str, int] = {}
    # The databases that come as a plain table (see :func:`_withheld_database`).
    withheld: set[str] = set()
    views: dict[str, str] = {}
    files: dict[str, str] = {}
    written: list[tuple[uuid.UUID, Json]] = []
    references: list[tuple[uuid.UUID, str, Json]] = []
    row_templates: list[tuple[DatabaseTemplate, str, Json]] = []
    created_views: list[tuple[str, DatabaseView]] = []
    forms: dict[str, Json] = {}
    owned = {
        str(attachment.id): attachment
        for attachment in await session.scalars(
            select(Attachment).where(
                Attachment.id.in_([uuid.UUID(file["id"]) for file in snapshot["files"].values()]),
                Attachment.workspace_id == template.workspace_id,
                Attachment.purpose == AttachmentPurpose.OWNED,
            )
        )
    }

    async def copy_files(keys: Iterable[str]) -> None:
        """Copy the files a part shows into the new project, once each."""
        for key in keys:
            file = snapshot["files"].get(key)
            if key in files or file is None or (attachment := owned.get(file["id"])) is None:
                continue
            rank = level(
                {"id": key, "level": max(file["level"], reader.now.files.get(key, file["level"]))},
                project.default_level_rank,
            )
            data = await _read_blob(attachment.storage_key)
            if rank is None or data is None:
                continue
            copied = await storage.create_attachment(
                session,
                access,
                _Bytes(data),
                file_name=attachment.file_name,
                content_type=attachment.content_type,
                level_rank=rank,
                purpose=AttachmentPurpose.PAGE,
                limit_bytes=max(len(data), storage.upload_limit_bytes()),
            )
            files[key] = str(copied.id)

    async def copy_cover(part: Json, page: Page) -> None:
        """The image of the part's cover, as the copy's own (a page owns its cover)."""
        file = snapshot["files"].get(part.get("cover_file") or "")
        attachment = owned.get(file["id"]) if file is not None else None
        data = await _read_blob(attachment.storage_key) if attachment is not None else None
        if attachment is None or data is None:
            return
        copied = await storage.create_attachment(
            session,
            access,
            _Bytes(data),
            file_name=attachment.file_name,
            content_type=attachment.content_type,
            level_rank=page.level_rank,
            purpose=AttachmentPurpose.COVER,
            limit_bytes=max(len(data), storage.upload_limit_bytes()),
        )
        page.cover_attachment_id = copied.id
        page.cover_offset = part["cover_offset"]

    originals = {
        str(page.id): page
        for page in await session.scalars(
            select(Page).where(
                Page.id.in_(_part_ids(snapshot)),
                Page.workspace_id == access.workspace_id,
            )
        )
    }

    async def original_of(part: Json, rank: int) -> Page | Literal[False] | None:
        """For a part whose title and text keep the restrictions of its original: the
        original, when the new project may hold them, else False. None for any other part."""
        if not part.get("restricted"):
            return None
        original = originals.get(part["id"])
        if original is None or "inputs" not in part:
            return False
        # An input withdrawn since the save took its text out of the original: the saved
        # copy of that text stays behind with it. The inputs are held until the project is
        # made (see :func:`_now`): a withdrawal waits for it, or comes first.
        if not set(part.get("inputs", ())) <= reader.now.inputs.get(part["id"], set()):
            return False
        probe = uuid.uuid4()
        try:
            async with session.begin_nested() as savepoint:
                await dependencies.inherit(session, original, probe)
                await dependencies.check_place(
                    session, principal, probe, access.workspace_id, access.project_id, rank
                )
                await savepoint.rollback()
        except ApiError as error:
            if error.code != "content.source_audience":
                raise
            return False
        return original

    async def place(
        node: Json, kind: PageKind, parent: str | None, floor: int
    ) -> tuple[Page, Page | Literal[False] | None] | None:
        """The copy of a page or a database, and what :func:`original_of` says of it: one
        whose original may not come gets no title."""
        rank = level(node, floor)
        if rank is None:
            return None
        original = await original_of(node, rank)
        [page] = await pages.create_pages(
            session,
            principal,
            access,
            entries=[(node["title"] if original is not False else "", node["icon"])],
            kind=kind,
            parent_id=uuid.UUID(parent) if parent else None,
            level_rank=rank,
            full_width=node["full_width"],
        )
        page.show_subpages = node["show_subpages"]
        page.show_backlinks = node["show_backlinks"]
        if node["cover_token"] and kind is not PageKind.DATABASE:
            page.cover_token = node["cover_token"]
            page.cover_offset = node["cover_offset"]
        elif kind is not PageKind.DATABASE and original is not False:
            # The image of the cover stays behind with the text.
            await copy_cover(node, page)
        if original:
            await dependencies.inherit(session, original, page.id)
        ids[node["id"]] = str(page.id)
        levels[node["id"]] = rank
        return page, original

    async def place_doc(node: Json, parent: str | None) -> None:
        floor = levels[parent] if parent is not None else project.default_level_rank
        placed = await place(node, PageKind.DOC, ids.get(parent) if parent else None, floor)
        if placed is not None and placed[1] is not False:
            written.append((placed[0].id, node))

    async def place_rows(node: Json, rows: list[Json]) -> None:
        database_id = uuid.UUID(ids[node["id"]])
        properties = (await session.get_one(Database, database_id)).properties
        found = await get_database(session, principal, database_id, Role.EDITOR)
        types = {prop["id"]: prop.get("type") for prop in properties}
        for row in rows:
            rank = level(row, levels[node["id"]])
            if rank is None:
                continue
            # A row is content: one that keeps the restrictions of its original comes only
            # where its original's readers would read it.
            original = await original_of(row, rank)
            if original is False:
                continue
            plain = {
                key: value
                for key, value in _stored_values(properties, row["values"]).items()
                if types[key] not in _REFERENCES
            }
            row_id = await database_rows.create_row(
                session,
                principal,
                found,
                title=row["title"],
                icon=row["icon"],
                values=plain,
                level_rank=rank,
                full_width=row["full_width"],
                apply_status_defaults=False,
                copied=True,
                settled=True,
                public_form_submission=bool(row.get("anonymous")),
            )
            page = await session.get_one(Page, row_id)
            page.show_subpages = row["show_subpages"]
            page.show_backlinks = row["show_backlinks"]
            page.page_layout = row.get("page_layout")
            if row["cover_token"]:
                page.cover_token = row["cover_token"]
                page.cover_offset = row["cover_offset"]
            else:
                await copy_cover(row, page)
            if original is not None:
                await dependencies.inherit(session, original, row_id)
            ids[row["id"]] = str(row_id)
            levels[row["id"]] = rank
            written.append((row_id, row))
            references.append((row_id, node["id"], row["values"]))

    # Each part after its parent, a row included: the rows of a database come with it, and
    # what is under them after. Its relations wait for every database to have its copy.
    schemas: dict[str, list[Json]] = {}
    for node in snapshot["pages"]:
        parent = node["parent"]
        if parent is not None and parent not in ids:
            continue
        if "database" not in node:
            await place_doc(node, parent)
            continue
        placed = await place(
            node,
            PageKind.DATABASE,
            ids.get(parent) if parent else None,
            levels[parent] if parent is not None else project.default_level_rank,
        )
        if placed is None:
            continue
        page, original = placed
        spec = node["database"]
        if original is False:
            spec = _withheld_database(spec)
            withheld.add(node["id"])
        schemas[node["id"]] = spec["properties"]
        session.add(
            Database(
                id=page.id,
                description=spec["description"],
                task_settings=copy.deepcopy(spec["task_settings"]),
                page_layout=_row_layout(spec),
                properties=copy.deepcopy(_schema(spec["properties"], set())),
                next_number=1,
            )
        )
        await session.flush()
        for position, item in enumerate(spec["row_templates"]):
            copied_template = DatabaseTemplate(
                database_id=page.id,
                name=item["name"],
                title=item["title"],
                icon=item["icon"],
                body=item["body"],
                position=position,
                created_by_id=access.user_id,
            )
            session.add(copied_template)
            await session.flush()
            ids[item["id"]] = str(copied_template.id)
            row_templates.append((copied_template, node["id"], item))
        for view in spec["views"]:
            new = DatabaseView(
                database_id=page.id,
                name=view["name"],
                layout=view["layout"],
                position=view["position"],
                config=copy.deepcopy(view["config"]),
                created_by_id=access.user_id,
            )
            session.add(new)
            await session.flush()
            views[view["id"]] = str(new.id)
            created_views.append((view["id"], new))
            if "form" in view:
                forms[view["id"]] = view["form"]
        await events.emit(
            session,
            "database.create",
            workspace_id=page.workspace_id,
            target_type="database",
            target_id=page.id,
            metadata={"project_id": page.project_id, "level_rank": page.level_rank},
            payload={"title": page.title},
        )
        await place_rows(node, spec["rows"])

    # The schemas keep only the relations to databases the reader received.
    properties_of: dict[uuid.UUID, list[Json]] = {}
    types_of = {
        node_id: {prop["id"]: prop.get("type") for prop in properties}
        for node_id, properties in schemas.items()
    }
    for node_id, properties in schemas.items():
        database = await session.get_one(Database, uuid.UUID(ids[node_id]))
        kept = copy.deepcopy(_schema(properties, set(schemas)))
        related = {
            prop["id"]: types_of.get(str(prop["config"]["database_id"]).lower(), {})
            for prop in kept
            if prop.get("type") == PropertyType.RELATION
        }
        kept = [copied for prop in kept if (copied := _rollup_copy(prop, related, ids))]
        for prop in kept:
            if prop.get("type") == PropertyType.RELATION:
                config = prop["config"]
                config["database_id"] = ids[str(config["database_id"]).lower()]
        database.properties = kept
        properties_of[database.id] = kept
    await session.flush()

    # Relations, pages and files once every row has its copy.
    async def linked_values(node_id: str, stored: Json) -> Json:
        linked: Json = {}
        for prop in properties_of[uuid.UUID(ids[node_id])]:
            value = stored.get(prop["id"])
            if prop.get("type") not in _REFERENCES or not isinstance(value, list):
                continue
            keys = [str(item).lower() for item in value]
            if prop.get("type") == PropertyType.FILES:
                await copy_files(keys)
            targets = files if prop.get("type") == PropertyType.FILES else ids
            mapped = [targets[key] for key in keys if key in targets]
            if prop.get("type") == PropertyType.MENTION:
                # Days name nobody: they come along. People stay with their workspace.
                mapped = [
                    targets.get(key, key) for key in keys if key in targets or _DAY.fullmatch(key)
                ]
            if mapped:
                linked[prop["id"]] = mapped
        return linked

    for row_id, node_id, stored in references:
        if linked := await linked_values(node_id, stored):
            row = await session.get_one(DatabaseRow, row_id)
            row.values = {**row.values, **linked}
    for copied_template, node_id, item in row_templates:
        properties = properties_of[uuid.UUID(ids[node_id])]
        types = {prop["id"]: prop.get("type") for prop in properties}
        copied_template.values = {
            **{
                key: value
                for key, value in _stored_values(properties, item["values"]).items()
                if types[key] not in _REFERENCES
            },
            **await linked_values(node_id, item["values"]),
        }
    # Views that filter on rows or pages point at their copies; one that names something the
    # copy lacks would show what it was meant to leave out, and is not kept.
    left: set[uuid.UUID] = set()
    for old, view in created_views:
        config = _view_config(view.config, properties_of[view.database_id], ids)
        if config is None:
            views.pop(old)
            await session.delete(view)
        else:
            view.config = config
            left.add(view.database_id)
    # A form keeps its fields and texts, closed until someone opens it again.
    for old, view in created_views:
        if old in views and old in forms:
            database = await session.get_one(Database, view.database_id)
            session.add(
                DatabaseForm(
                    id=view.id,
                    settings=_form_settings(view.name, forms[old], database.properties),
                    editor_id=access.user_id,
                    project_id=access.project_id,
                    level_rank=(await session.get_one(Page, view.database_id)).level_rank,
                )
            )
    # A database keeps at least one view: the table every new database starts with.
    for database_id in {uuid.UUID(ids[node_id]) for node_id in schemas} - left:
        session.add(
            DatabaseView(
                database_id=database_id,
                name="Table",
                layout=DatabaseViewLayout.TABLE,
                position=0,
                config=database_views.default_config(),
                created_by_id=access.user_id,
            )
        )
    await session.flush()

    workspace_slug = await session.scalar(
        select(Workspace.slug).where(Workspace.id == access.workspace_id)
    )

    def page_path(page_id: str) -> str:
        return weblinks.page(str(workspace_slug), project.slug, uuid.UUID(page_id))

    # The views the blocks of a page show, then the text of every page.
    for page_id, node in written:
        for view in node.get("views", []):
            if view["database"] in withheld:
                continue
            database = ids.get(view["database"])
            config = (
                _view_config(view["config"], properties_of[uuid.UUID(database)], ids)
                if database is not None and uuid.UUID(database) in properties_of
                else None
            )
            if database is None or config is None:
                continue
            new = DatabaseView(
                database_id=uuid.UUID(database),
                page_id=page_id,
                name=view["name"],
                layout=view["layout"],
                config=copy.deepcopy(config),
                created_by_id=access.user_id,
            )
            session.add(new)
            await session.flush()
            views[view["id"]] = str(new.id)
    for page_id, node in written:
        content = node.get("content")
        if not content:
            continue
        await copy_files(sorted(_file_targets(content)))
        doc = document.load(None)
        document.replace_content(
            doc,
            _relink(
                content,
                ids=ids,
                views=views,
                files=files,
                withheld=withheld,
                page_path=page_path,
            ),
        )
        text, derived = document.derive(doc)
        await pages.store_content(
            session,
            page_id,
            state=doc.get_update(),
            text=text,
            snapshot=derived,
            editor_id=access.user_id,
            has_inserted_answer=bool(node.get("answer")),
        )

    for copied_template, _, item in row_templates:
        if not item["content"]:
            continue
        await copy_files(sorted(_file_targets(item["content"])))
        doc = document.load(None)
        document.replace_content(
            doc,
            _relink(
                item["content"],
                ids=ids,
                views=views,
                files=files,
                withheld=withheld,
                page_path=page_path,
            ),
        )
        copied_template.state = doc.get_update()

    for skill_id in snapshot["skills"]:
        await _copy_skill(session, principal, access, uuid.UUID(skill_id))

    if "automations" not in skip:
        limits = await envelope.of(session, principal) if principal.token_id else None
        types_of = _snapshot_types(snapshot)
        for rule in snapshot.get("automations", []):
            definition = {key: rule[key] for key in ("trigger", "conditions", "action")}
            literals = _rule_literals(definition, types_of)
            named = _with_literals(definition, literals, None)
            if set(_uuids(named)) - ids.keys() - views.keys():
                continue
            if set(_uuids(named)) & withheld:
                continue
            copied = _with_literals(_replace_ids(named, {**ids, **views}), literals, definition)
            try:
                checked = RuleDefinition.model_validate(copied)
            except ValidationError:
                continue
            created = AutomationRule(
                workspace_id=access.workspace_id,
                project_id=access.project_id,
                name=rule["name"],
                enabled=False,
                trigger=checked.trigger.model_dump(
                    mode="json", exclude_unset=checked.trigger.type == "property_changed"
                ),
                conditions=checked.conditions.model_dump(mode="json", exclude_unset=True),
                action=checked.action.model_dump(mode="json"),
                owner_id=access.user_id,
                envelope=limits,
            )
            session.add(created)
            await session.flush()
            await events.emit(
                session,
                "automation_rule.create",
                workspace_id=access.workspace_id,
                target_type="automation_rule",
                target_id=created.id,
                metadata={"project_id": access.project_id},
            )
    await events.emit(
        session,
        "project_template.use",
        workspace_id=access.workspace_id,
        target_type="project",
        target_id=access.project_id,
        metadata={"template_id": template.id, "foreign": foreign},
    )
    return template
