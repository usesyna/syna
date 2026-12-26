"""What the browser is told of a linked server: the fields its screens draw, and no other.

The answers of another server are read into these, so a field of the wrong type, or missing,
is an answer Syna does not understand (``linked.invalid``) and never reaches a screen. A
newer server may send more: it is left out.
"""

import re
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    Field,
    JsonValue,
    TypeAdapter,
    ValidationError,
)

from syna.databases.properties import COLORS, NUMBER_FORMATS, OPTION_TYPES, PropertyType
from syna.icons import StandardIcon
from syna.linked.client import LinkFailure
from syna.pages.models import PageKind

Name = Annotated[str, BeforeValidator(lambda value: value[:2000] if type(value) is str else value)]


def _icon(value: Any) -> Any:
    """An emoji. A picture of that server's own is not looked for here."""
    try:
        return _Icon(icon=value).icon
    except ValidationError:
        return None


class _Icon(BaseModel):
    icon: StandardIcon


Icon = Annotated[str | None, BeforeValidator(_icon)]


_PATH = re.compile(r"/(?![/\\])[A-Za-z0-9/_?=&#%.~-]{0,1000}")


def _path(value: Any) -> str:
    """Where the other server opens something, from its root; its root for anything else."""
    return value if isinstance(value, str) and _PATH.fullmatch(value) else "/"


def read[T](build: type[T], body: Any) -> T:
    """``body`` as the other server sent it, read as ``build``."""
    try:
        return TypeAdapter(build).validate_python(body)
    except (ValidationError, RecursionError):
        raise LinkFailure("invalid") from None


def reading[T](build: type[T]) -> Callable[[Any], T]:
    return lambda body: read(build, body)


# --- The link -----------------------------------------------------------------


class LinkedServerOut(BaseModel):
    id: uuid.UUID
    origin: str = Field(description="The address of the other server.")
    host: str
    name: str
    icon: str | None
    account_name: str = Field(description="Who the person is there.")
    account_email: str
    read_only: bool
    abilities: list[str]
    state: Literal["linked", "ended", "not_allowed"] = Field(
        description="`ended`: the other server no longer accepts this link, link it again. "
        "`not_allowed`: the admin of this server stopped it."
    )
    linked_at: datetime


class LinkedServerStart(BaseModel):
    address: str = Field(min_length=1, max_length=2000)


class LinkedServerRedirect(BaseModel):
    url: str = Field(description="The sign-in and consent page of the other server.")


class LinkedServerUnlinked(BaseModel):
    told: bool = Field(
        description="Whether the other server confirmed. Otherwise Syna keeps telling it; the "
        "link is over here in any case."
    )


# --- Browsing -----------------------------------------------------------------


class LinkedLevel(BaseModel):
    name: Name
    rank: int
    color: Name


class LinkedWorkspace(BaseModel):
    id: uuid.UUID
    slug: Name
    name: Name
    icon: Icon = None
    kind: Name


class LinkedProject(BaseModel):
    id: uuid.UUID
    slug: Name
    name: Name
    icon: Icon = None
    archived: bool = False


class LinkedWorkspaceDetail(BaseModel):
    projects: list[LinkedProject]
    levels: list[LinkedLevel]


class LinkedNode(BaseModel):
    """A page in a list."""

    id: uuid.UUID
    title: Name
    icon: Icon = None
    kind: PageKind
    level_rank: int
    has_children: bool = False


# --- Pages --------------------------------------------------------------------


class LinkedCrumb(BaseModel):
    id: uuid.UUID
    title: Name


class LinkedPageInfo(LinkedNode):
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    breadcrumbs: list[LinkedCrumb]
    updated_at: datetime
    trashed_at: datetime | None = None


class LinkedPage(LinkedPageInfo):
    content: dict[str, Any] | None = Field(
        description="ProseMirror JSON of the text, made safe for the reader of public pages."
    )
    children: list[LinkedNode]
    mentions: dict[uuid.UUID, str] = Field(description="Titles of the pages it links to.")


# --- Databases ----------------------------------------------------------------

# What a cell can be changed to from here.
EDITABLE = frozenset(
    {
        PropertyType.TITLE,
        PropertyType.TEXT,
        PropertyType.NUMBER,
        PropertyType.SELECT,
        PropertyType.STATUS,
        PropertyType.DATE,
        PropertyType.CHECKBOX,
        PropertyType.URL,
        PropertyType.EMAIL,
        PropertyType.PHONE,
    }
)


class LinkedOption(BaseModel):
    id: Name
    name: Name
    color: str = "default"
    group: Annotated[
        Literal["to_do", "in_progress", "complete"] | None,
        BeforeValidator(
            lambda value: value if value in ("to_do", "in_progress", "complete") else None
        ),
    ] = Field(default=None, description="How far a status is.")


class LinkedProperty(BaseModel):
    id: Name
    name: Name
    type: str
    number_format: str = "number"
    precision: int | None = Field(default=None, description="Decimal places; null for all.")
    options: list[LinkedOption] = []
    editable: bool = False


class LinkedView(BaseModel):
    id: uuid.UUID
    name: Name


class LinkedDatabase(BaseModel):
    id: uuid.UUID
    title: Name
    icon: Icon = None
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    breadcrumbs: list[LinkedCrumb]
    can_edit: bool = Field(description="Whether the person may change its rows, through here.")
    properties: list[LinkedProperty]
    views: list[LinkedView]


class LinkedCell(BaseModel):
    """A value, reduced to what a cell shows. A choice is its option's id, in ``text`` or,
    for several, in ``names``; a person is their id, named in ``people`` of the row."""

    text: str | None = None
    number: float | None = None
    checked: bool | None = None
    names: list[str] | None = Field(default=None, description="People, pages, rows or files.")
    start: str | None = None
    end: str | None = None


class LinkedRow(BaseModel):
    id: uuid.UUID
    database_id: uuid.UUID
    title: Name
    icon: Icon = None
    level_rank: int
    version: int
    cells: dict[str, LinkedCell]
    people: dict[str, Name] = Field(
        default={}, description="Names of the people its cells hold, by id."
    )


class LinkedRows(BaseModel):
    rows: list[LinkedRow]
    total: int
    next_cursor: str | None


class LinkedRowUpdate(BaseModel):
    base_version: int
    title: str | None = Field(default=None, max_length=2000)
    values: dict[Annotated[str, Field(max_length=100)], JsonValue] = Field(
        default={}, max_length=50
    )


class _WireProperty(BaseModel):
    id: Name
    name: Name
    type: str
    config: dict[str, Any] = {}
    synced: bool = False
    deleted_at: datetime | None = None


class _WireView(LinkedView):
    page_id: uuid.UUID | None = None


class _WireDatabase(BaseModel):
    id: uuid.UUID
    title: Name
    icon: Icon = None
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    breadcrumbs: list[LinkedCrumb]
    role: str
    trashed_at: datetime | None = None
    properties: list[_WireProperty] = Field(max_length=1000)
    views: list[_WireView] = Field(max_length=1000)


class _WireUser(BaseModel):
    id: uuid.UUID
    name: Name


class _WireRow(BaseModel):
    id: uuid.UUID
    database_id: uuid.UUID
    title: Name
    icon: Icon = None
    level_rank: int
    version: int
    values: dict[str, Any]


class _WireRows(BaseModel):
    rows: list[_WireRow] = Field(max_length=200)
    users: list[_WireUser] = []
    total: int
    next_cursor: Annotated[str, Field(max_length=4000)] | None = None


class _WireRowDetail(_WireRow):
    users: list[_WireUser] = []


def _property(wire: _WireProperty) -> LinkedProperty:
    options = []
    known = wire.type in PropertyType
    if known and wire.type in OPTION_TYPES:
        for option in read(list[LinkedOption], wire.config.get("options") or []):
            option.color = option.color if option.color in COLORS else "default"
            options.append(option)
    number_format, precision = wire.config.get("format"), wire.config.get("precision")
    return LinkedProperty(
        id=wire.id,
        name=wire.name,
        type=wire.type if known else "text",
        number_format=number_format if number_format in NUMBER_FORMATS else "number",
        precision=precision if type(precision) is int and 0 <= precision <= 10 else None,
        options=options,
        editable=known and wire.type in EDITABLE and not wire.synced,
    )


def database_out(body: Any, *, read_only: bool) -> LinkedDatabase:
    wire = read(_WireDatabase, body)
    return LinkedDatabase(
        **wire.model_dump(exclude={"properties", "views", "role", "trashed_at"}),
        can_edit=not read_only
        and wire.trashed_at is None
        and wire.role in ("owner", "admin", "editor"),
        properties=[_property(prop) for prop in wire.properties if prop.deleted_at is None],
        # Those of a block inside a page belong to that page.
        views=[view for view in wire.views if view.page_id is None],
    )


def _cell(value: Any) -> LinkedCell:
    """A value by its own shape: the property says which one to expect, the answer decides."""
    if isinstance(value, bool):
        return LinkedCell(checked=value)
    if isinstance(value, int | float):
        return LinkedCell(number=value) if abs(value) < 1e300 else LinkedCell()
    if isinstance(value, str):
        return LinkedCell(text=value[:10_000])
    if isinstance(value, list):
        names = []
        for item in value[:100]:
            if isinstance(item, str):
                names.append(item[:500])
            elif isinstance(item, dict):
                name = item.get("title", item.get("file_name"))
                names.append(name[:500] if isinstance(name, str) else "")
        return LinkedCell(names=names)
    if isinstance(value, dict):
        if isinstance(value.get("start"), str):
            end = value.get("end")
            return LinkedCell(
                start=value["start"][:40], end=end[:40] if isinstance(end, str) else None
            )
        inner = value.get("value")
        # A formula or a rollup: its result, itself never one.
        if not isinstance(inner, dict) or "value" not in inner:
            return _cell(inner)
    return LinkedCell()


def _row(wire: _WireRow, users: list[_WireUser]) -> LinkedRow:
    cells = {key: _cell(value) for key, value in list(wire.values.items())[:1000]}
    held = {name for cell in cells.values() for name in (cell.text, *(cell.names or ()))}
    return LinkedRow(
        **wire.model_dump(exclude={"values", "users"}),
        cells=cells,
        people={str(user.id): user.name for user in users if str(user.id) in held},
    )


def rows_out(body: Any) -> LinkedRows:
    wire = read(_WireRows, body)
    return LinkedRows(
        rows=[_row(row, wire.users) for row in wire.rows],
        total=wire.total,
        next_cursor=wire.next_cursor,
    )


def row_out(body: Any) -> LinkedRow:
    wire = read(_WireRowDetail, body)
    return _row(wire, wire.users)


# --- Search and notifications --------------------------------------------------


class LinkedSnippet(BaseModel):
    text: Name
    match: bool = False


class LinkedHit(BaseModel):
    item_id: uuid.UUID
    title: Name | None = None
    icon: Icon = None
    item_type: Name
    workspace_name: Name
    project_name: Name
    level_rank: int
    page_id: uuid.UUID | None = None
    whiteboard_id: uuid.UUID | None = None
    snippet: list[LinkedSnippet] = Field(default=[], max_length=200)


class LinkedSearch(BaseModel):
    hits: list[LinkedHit] = Field(max_length=100)
    next_cursor: Annotated[str, Field(max_length=4000)] | None = None


class LinkedRef(BaseModel):
    type: Name
    id: uuid.UUID


class LinkedNotification(BaseModel):
    id: uuid.UUID
    kind: Name
    place: Name | None = None
    excerpt: Name | None = None
    created_at: datetime
    read_at: datetime | None = None
    source: LinkedRef
    path: Annotated[str, BeforeValidator(_path)] = Field(
        default="/", description="Where the other server opens it, from its root."
    )


class LinkedNotifications(BaseModel):
    items: list[LinkedNotification] = Field(max_length=100)
    unread_count: int = Field(ge=0)
    has_more: bool = False


class LinkedCount(BaseModel):
    total: int = Field(ge=0)


class LinkedReadUpdate(BaseModel):
    notification_id: uuid.UUID | None = Field(
        default=None, description="Only this one; without it, all of them."
    )
