import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints

from syna.pages.models import PageKind, PageRevisionKind
from syna.workspaces.models import Role

Title = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]
Icon = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class PageNode(BaseModel):
    """A page as it appears in the tree."""

    id: uuid.UUID
    project_id: uuid.UUID
    parent_id: uuid.UUID | None
    kind: PageKind
    title: str = Field(description="May be empty: the page is untitled.")
    icon: str | None
    level_rank: int
    has_children: bool = Field(
        description="Whether the page has children the caller can open; load them lazily."
    )
    updated_at: datetime


class PageBreadcrumb(BaseModel):
    id: uuid.UUID
    title: str
    icon: str | None


class PageOut(PageNode):
    workspace_id: uuid.UUID
    version: int = Field(description="Version of the stored content.")
    created_by_id: uuid.UUID | None
    updated_by_id: uuid.UUID | None
    created_at: datetime
    trashed_at: datetime | None
    breadcrumbs: list[PageBreadcrumb] = Field(description="Ancestors, from the root down.")
    role: Role = Field(description="Role of the caller: viewers open the page read-only.")


class PageCreate(BaseModel):
    title: Title = ""
    kind: PageKind = PageKind.DOC
    icon: Icon | None = None
    parent_id: uuid.UUID | None = None
    level_rank: int | None = Field(
        default=None,
        description="Defaults to the level of the parent, or of the project at the root.",
    )


class PageUpdate(BaseModel):
    """Only the fields present in the body change. A null icon removes it."""

    title: Title | None = None
    icon: Icon | None = None


class PageMove(BaseModel):
    project_id: uuid.UUID | None = Field(
        default=None, description="Another project of the same workspace. Omit to stay."
    )
    parent_id: uuid.UUID | None = Field(description="Null moves the page to the root.")
    before_id: uuid.UUID | None = Field(
        default=None, description="Sibling to place the page before. Null places it last."
    )


class PageLevelUpdate(BaseModel):
    level_rank: int
    confirm_lowering: bool = Field(
        default=False, description="Required to lower a level: it widens the audience."
    )
    dry_run: bool = Field(default=False, description="Only return what would change.")


class PageAudienceMember(BaseModel):
    user_id: uuid.UUID
    name: str


class PageLevelChange(BaseModel):
    """Outcome, or preview, of a level change."""

    applied: bool
    from_rank: int
    to_rank: int
    gained_access: list[PageAudienceMember] = Field(
        description="Members of the project who can open the page only after the change."
    )
    lost_access: list[PageAudienceMember] = Field(
        description="Members of the project who can no longer open the page."
    )
    raised_descendants: int = Field(
        description="Pages below this one raised with it so none is less confidential."
    )
    page: PageOut


class TrashedPage(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    kind: PageKind
    title: str
    icon: str | None
    level_rank: int
    trashed_at: datetime
    purge_at: datetime = Field(description="When the page is deleted for good.")


class PageContent(BaseModel):
    """The content of a page for clients that do not join the realtime session."""

    version: int
    text: str = Field(description="Plain text derived by the server, one line per block.")
    content: dict[str, Any] | None = Field(
        description="ProseMirror JSON of a doc page; null for the other kinds."
    )


class PageContentUpdate(BaseModel):
    base_version: int = Field(description="The version the caller read.")
    text: str = Field(max_length=1_000_000, description="One paragraph per line.")


class PageRevisionOut(BaseModel):
    id: uuid.UUID
    kind: PageRevisionKind
    label: str | None
    title: str = Field(description="Title of the page when the revision was kept.")
    created_at: datetime
    created_by_id: uuid.UUID | None
    created_by_name: str | None
    restored_from_id: uuid.UUID | None


class PageRevisionDetail(PageRevisionOut):
    text: str
    content: dict[str, Any] | None


class PageRevisionCreate(BaseModel):
    label: Label | None = None
