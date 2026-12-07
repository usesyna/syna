import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints

from syna.databases.properties import PropertyType

type SiteTheme = Literal["light", "dark"]
type SiteLayout = Literal["table", "board", "list"]
type NodeKind = Literal["doc", "database", "row", "whiteboard", "html"]


class SiteSettings(BaseModel):
    slug: Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=63)]
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    icon: str | None = Field(default=None, max_length=64)
    theme: SiteTheme = "light"
    root_id: uuid.UUID | None = None
    level_rank: int = Field(ge=0)
    excluded_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)


class SiteConfirmation(BaseModel):
    settings: SiteSettings
    preview: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirm: Literal[True]


class SiteNode(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    title: str
    icon: str | None
    kind: NodeKind


class SitePreviewNode(SiteNode):
    included: bool
    confirmed: bool


class SiteState(BaseModel):
    settings: SiteSettings | None
    url: str | None
    published_at: datetime | None
    visits: int = 0
    can_publish: bool
    can_unpublish: bool
    clearance_rank: int
    base_url: str


class SiteCell(BaseModel):
    text: str | None = None
    target: uuid.UUID | None = None
    placeholder: bool = False
    color: str | None = None
    status_group: Literal["to_do", "in_progress", "complete"] | None = None


class SiteColumn(BaseModel):
    id: str
    name: str
    name_hidden: bool = Field(
        default=False,
        description="The name is not public (a relation to a database the reader does not "
        "serve may be named after it): `name` is empty, show a neutral label.",
    )
    type: PropertyType
    width: int | None = None
    wrap_limit: Literal[1, 2, 3, "all"] | None = None
    date_format: Literal["full", "short", "iso", "relative"] | None = None
    time_format: Literal["12h", "24h"] | None = None


class SiteRow(BaseModel):
    id: uuid.UUID
    cells: dict[str, list[SiteCell]]


class SiteGroup(BaseModel):
    name: str | None
    rows: list[SiteRow]


class SiteViewDefinition(BaseModel):
    id: uuid.UUID | None
    name: str | None
    layout: SiteLayout
    columns: list[SiteColumn]
    page_id: uuid.UUID | None = Field(
        default=None,
        description="The page whose database block owns this view: only that block shows it, "
        "never among the database's views.",
    )
    row_open: Literal["side", "center", "full"] = Field(
        default="center",
        description="How the saved view opens a row: `side` and `center` over the table, "
        "`full` as its own page.",
    )


class SitePreviewDatabase(BaseModel):
    id: uuid.UUID
    title: str
    views: list[SiteViewDefinition]


class SitePreview(BaseModel):
    url: str
    preview: str
    nodes: list[SitePreviewNode]
    attachments: int
    databases: list[SitePreviewDatabase]


class SiteView(SiteViewDefinition):
    groups: list[SiteGroup]
    card_size: Literal["small", "medium", "large"] = "medium"


class SiteRowDetail(BaseModel):
    columns: list[SiteColumn]
    cells: dict[str, list[SiteCell]]


class SiteBoardElement(BaseModel):
    shape: dict[str, Any]
    target: uuid.UUID | None = None
    attachment: str | None = None
    placeholder: bool = False


class SiteItem(BaseModel):
    id: uuid.UUID
    needs_redo: bool = Field(
        default=False,
        description="Someone asked for the page to be written again: it may be outdated. Who "
        "asked and why are not shown here.",
    )
    possibly_stale: bool = Field(
        default=False,
        description="Something the page was written from changed since: it may be outdated. "
        "What it was written from is not shown here.",
    )
    full_width: bool | None = None
    content: dict[str, Any] | None = None
    views: list[SiteView] | None = None
    board: list[SiteBoardElement] | None = None
    html_revision: int | None = None
    row: SiteRowDetail | None = None


class SiteRead(BaseModel):
    title: str
    icon: str | None
    theme: SiteTheme
    root_id: uuid.UUID | None
    nodes: list[SiteNode]
    item: SiteItem | None


class SiteSearchResult(BaseModel):
    id: uuid.UUID
    title: str
    excerpt: str
