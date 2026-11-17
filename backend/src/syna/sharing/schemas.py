import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, Field

from syna.pages.models import PageKind
from syna.sharing.models import SuspendReason

LinkStatus = Literal["active", "suspended", "expired", "unavailable"]

STATUS_DESCRIPTION = (
    "`active`: anyone with the link reads the page now. `suspended`: stopped by a level raise, "
    "the trash, a move or the workspace setting; resuming needs a new confirmation. `expired`: "
    "past its expiry date. `unavailable`: not served for now (public links turned off on the "
    "instance, or whoever confirmed the link can no longer publish the page)."
)


class PublicLinkPerson(BaseModel):
    id: uuid.UUID
    name: str


class PublicLinkInfo(BaseModel):
    id: uuid.UUID
    status: LinkStatus = Field(description=STATUS_DESCRIPTION)
    suspended_reason: SuspendReason | None
    include_subpages: bool
    level_rank: int = Field(description="The level confirmed: nothing above it is served.")
    expires_at: datetime | None
    created_at: datetime
    created_by: PublicLinkPerson | None
    confirmed_at: datetime
    confirmed_by: PublicLinkPerson | None
    last_viewed_at: datetime | None
    view_count: int
    token: str | None = Field(
        description="Only for people who can manage the link (who could create it now)."
    )
    url: str | None = Field(description="The address to share; same rule as `token`.")


class PublicLinkState(BaseModel):
    """Whether a page is public, for every reader of the page."""

    page_id: uuid.UUID
    published: bool = Field(
        description="Anyone with a link reads this page now, through its own link or the link "
        "of an ancestor that includes sub-pages. Show it on the page."
    )
    published_via_page_id: uuid.UUID | None = Field(
        description="The page whose link publishes this one: itself or an ancestor."
    )
    link: PublicLinkInfo | None = Field(description="The link of this page itself, if any.")
    can_manage: bool = Field(description="Whether the caller may create or change the link.")


class PublicLinkPreviewRequest(BaseModel):
    include_subpages: bool = False
    resume: bool = Field(
        default=False,
        description="Preview resuming the existing link: withdrawn sub-pages are counted again.",
    )


class PublicLinkPreview(BaseModel):
    """Exactly what would become public, as of now."""

    title: str
    level_rank: int
    include_subpages: bool
    subpages: int = Field(description="Sub-pages that would be readable through the link.")
    attachments: int = Field(description="Files shown in those pages that would be downloadable.")
    citations: int = Field(description="Memory citations shown as a placeholder.")
    page_mentions: int = Field(description="Mentions of pages outside the link, as placeholders.")
    people: int = Field(description="Mentions of people shown as a placeholder.")
    workspace_name_shown: bool


class PublicLinkCreate(BaseModel):
    include_subpages: bool = False
    expires_at: AwareDatetime | None = None
    confirm: bool = Field(
        default=False,
        description="Must be true: the caller saw the preview of what becomes public.",
    )


class PublicLinkUpdate(BaseModel):
    """Fields absent keep their value. A change that shows more needs ``confirm``."""

    include_subpages: bool | None = None
    expires_at: AwareDatetime | None = None
    resume: bool = Field(
        default=False,
        description="Serve a suspended link again, for the page as it is now (new confirmation).",
    )
    confirm: bool = False


class WorkspacePublicLink(BaseModel):
    id: uuid.UUID
    page_id: uuid.UUID
    page_title: str | None = Field(description="Null when the caller cannot open the page.")
    project_id: uuid.UUID
    status: LinkStatus = Field(description=STATUS_DESCRIPTION)
    suspended_reason: SuspendReason | None
    include_subpages: bool
    level_rank: int
    expires_at: datetime | None
    created_at: datetime
    created_by: PublicLinkPerson | None
    confirmed_by: PublicLinkPerson | None
    last_viewed_at: datetime | None
    view_count: int


class PublicPageNode(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None = Field(description="Null for the shared page.")
    title: str
    kind: PageKind


class PublicPage(BaseModel):
    """A page read through a public link."""

    id: uuid.UUID
    title: str
    kind: PageKind
    content: dict[str, Any] | None = Field(
        description="ProseMirror JSON. Memory citations read `citationPlaceholder`, pages "
        "outside the link `mentionPlaceholder`, people `personPlaceholder` or plain text; "
        "files point at /public/shares/{token}/attachments/{id}."
    )
    workspace_name: str | None
    pages: list[PublicPageNode] = Field(
        description="The pages of the link, the shared page first: open them with "
        "/public/shares/{token}/pages/{page_id}."
    )
