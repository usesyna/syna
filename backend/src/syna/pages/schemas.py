import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from syna.icons import Icon
from syna.memory.access import ReferenceState
from syna.memory.models import MemoryKind
from syna.memory.schemas import RelatedItem
from syna.pages.models import (
    PageKind,
    PageRevisionAgent,
    PageRevisionKind,
    ReferenceTarget,
    VerificationState,
)
from syna.workspaces.models import Role, RowPageLayout
from syna.workspaces.schemas import ContentMoveChange, ProjectPageDisplay, VerificationDays

CoverToken = Literal["pine", "rose", "ochre", "indigo", "clay", "slate"]
Title = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class PageNode(BaseModel):
    """A page as it appears in the tree."""

    private: bool = False
    node: Literal["page"] = Field(
        default="page", description="What the node is: a page, or a whiteboard under a page."
    )
    id: uuid.UUID
    project_id: uuid.UUID
    parent_id: uuid.UUID | None
    kind: PageKind
    title: str = Field(description="May be empty: the page is untitled.")
    icon: str | None
    level_rank: int
    has_children: bool = Field(
        description="Whether the page has children the caller can open, sub-pages or "
        "whiteboards; load them lazily."
    )
    updated_at: datetime


class WhiteboardNode(BaseModel):
    """A whiteboard nested under a page, as it appears in the tree: always a leaf."""

    node: Literal["whiteboard"] = "whiteboard"
    id: uuid.UUID
    project_id: uuid.UUID
    parent_id: uuid.UUID = Field(description="The page the whiteboard is nested under.")
    title: str = Field(description="May be empty: the whiteboard is untitled.")
    icon: str | None
    level_rank: int
    has_children: Literal[False] = False
    has_preview: bool
    version: int = Field(description="Version of the stored scene.")
    updated_at: datetime


TreeNode = Annotated[PageNode | WhiteboardNode, Field(discriminator="node")]


class PageBreadcrumb(BaseModel):
    id: uuid.UUID
    title: str
    icon: str | None


class PageCover(BaseModel):
    """The cover of a doc page or a database row, shown above its title."""

    kind: Literal["image", "token"]
    attachment_id: uuid.UUID | None = Field(
        description="An image cover: the attachment, read from /attachments/{id}/content "
        "with the session of a reader of the page."
    )
    token: CoverToken | None = Field(
        description="A built-in cover: the name of one of the colours the client draws."
    )
    offset: int = Field(
        ge=0,
        le=100,
        description="Where an image sits in its frame, from the top (0) to the bottom (100).",
    )


def cover_of(attachment_id: uuid.UUID | None, token: str | None, offset: int) -> PageCover | None:
    """The cover of a page from its stored fields: an image, a built-in colour or none."""
    if attachment_id is not None:
        return PageCover(kind="image", attachment_id=attachment_id, token=None, offset=offset)
    if token is not None:
        return PageCover(kind="token", attachment_id=None, token=token, offset=offset)
    return None


class PageDisplayDefault(BaseModel):
    value: bool
    source: Literal["project", "workspace"]


class PageLayoutDefault(BaseModel):
    value: RowPageLayout
    source: Literal["database", "project", "workspace", "instance"]


class PageDisplayDefaults(BaseModel):
    full_width: PageDisplayDefault
    show_subpages: PageDisplayDefault
    show_backlinks: PageDisplayDefault
    page_layout: PageLayoutDefault | None = Field(
        default=None, description="Of database rows only, null for other pages."
    )


class PageVerification(BaseModel):
    state: VerificationState
    owner_id: uuid.UUID | None
    owner_name: str | None
    verified_by_name: str | None
    verified_by_id: uuid.UUID | None
    verified_at: datetime | None
    expires_at: datetime | None
    interval_days: VerificationDays
    reset_on_edit: bool
    can_verify: bool


class PageOwner(BaseModel):
    id: uuid.UUID
    name: str


class PageOwnerUpdate(BaseModel):
    owner_id: uuid.UUID | None


class PageOrigin(BaseModel):
    """Who wrote a page in the product it comes from, by name, where they have no account
    here: text to show, that somebody wrote there."""

    author: str | None = None
    editor: str | None = Field(default=None, description="Who changed it last.")


class PageOut(PageNode):
    verification: PageVerification | None = None
    workspace_id: uuid.UUID
    version: int = Field(description="Version of the stored content.")
    created_by_id: uuid.UUID | None
    updated_by_id: uuid.UUID | None
    origin: PageOrigin | None = Field(
        default=None, description="Set when the page was brought in from another product."
    )
    created_at: datetime
    trashed_at: datetime | None
    locked_at: datetime | None = Field(
        default=None,
        description="Set while an editor keeps the page locked: its title, look and content "
        "cannot change until an editor unlocks it.",
    )
    locked_by_id: uuid.UUID | None = None
    breadcrumbs: list[PageBreadcrumb] = Field(description="Ancestors, from the root down.")
    role: Role = Field(description="Role of the caller: viewers open the page read-only.")
    full_width: bool = Field(
        description="Whether the page uses the whole width of the window instead of the "
        "reading column. Editors choose it; everyone who opens the page sees it."
    )
    show_subpages: bool = Field(
        description="Whether the page lists its sub-pages under the text. Editors choose it; "
        "everyone who opens the page sees it."
    )
    show_backlinks: bool = Field(
        description="Whether the page lists the pages that link to it under the text. Editors "
        "choose it; everyone who opens the page sees it."
    )
    page_layout: RowPageLayout | None = Field(
        default=None,
        description="Where the page of a database row shows its properties: stacked (above the "
        "text), panel (beside it) or tabs. Null for other pages.",
    )
    display_defaults: PageDisplayDefaults = Field(
        description="What the page would use without its own overrides."
    )
    display_overrides: ProjectPageDisplay = Field(
        description="Values set on this page. Null inherits a default."
    )
    cover: PageCover | None = Field(
        description="The cover of the page, null when it has none. Only doc pages and database "
        "rows have one."
    )


class PageDisplayOverride(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    kind: PageKind
    icon: str | None


class PageDisplayOverrides(BaseModel):
    total: int
    pages: list[PageDisplayOverride]


class PageCreate(BaseModel):
    private: bool = False
    title: Title = ""
    kind: PageKind = PageKind.DOC
    icon: Icon | None = None
    parent_id: uuid.UUID | None = None
    level_rank: int | None = Field(
        default=None,
        description="Defaults to the level of the parent, or of the project at the root.",
    )


class PageCoverChange(BaseModel):
    """A built-in cover, or a new position for an image cover (give one of the two)."""

    token: CoverToken | None = Field(
        default=None, description="Make the cover this built-in colour; an image is removed."
    )
    offset: int | None = Field(
        default=None,
        ge=0,
        le=100,
        description="Move the image of the cover: from the top (0) to the bottom (100).",
    )

    @model_validator(mode="after")
    def _one_change(self) -> "PageCoverChange":
        if (self.token is None) == (self.offset is None):
            raise ValueError("Give either a token or an offset")
        return self


class PageLock(BaseModel):
    locked: bool


class PageUpdate(BaseModel):
    """Only the fields present in the body change. A null icon or cover removes it.

    Null display settings restore inheritance. Upload an image cover with
    `POST /pages/{page_id}/cover`.
    """

    title: Title | None = None
    icon: Icon | None = None
    full_width: bool | None = None
    show_subpages: bool | None = None
    show_backlinks: bool | None = None
    page_layout: RowPageLayout | None = Field(
        default=None, description="Of database rows only. Null follows the database."
    )
    cover: PageCoverChange | None = None


class PageMoved(PageOut):
    """The page after the move, or as it is for a ``dry_run``."""

    undo_token: str | None = None
    undo_replay: uuid.UUID | None = None
    applied: bool = Field(description="False for a dry run: nothing changed.")
    move_change: ContentMoveChange | None = Field(
        description="Who gains access, for a move to another project; null otherwise."
    )
    site_offline: str | None = Field(
        default=None,
        description="The address of the project's published site whose start page this move "
        "takes elsewhere: the site goes offline until it gets another start page.",
    )


class PageDuplicate(BaseModel):
    include_subpages: bool = Field(
        default=False,
        description="Copy the doc pages and databases under the page too (with the rows of "
        "a database). A database that leads to another one (a relation or a rollup) is not "
        "copied; the answer says so.",
    )


class PageSkipped(BaseModel):
    """Something under the duplicated page that its copy does not have."""

    id: uuid.UUID
    kind: Literal["database", "whiteboard"]
    reason: Literal["linked_database", "whiteboard"] = Field(
        description="`linked_database`: a database with a relation or a rollup, which stands "
        "on other databases. `whiteboard`: whiteboards are not copied."
    )


class PageDuplicated(PageOut):
    """The copy of a page."""

    copied_pages: int = Field(description="Pages created, the copy included; rows not counted.")
    copied_rows: int = Field(description="Rows of databases copied with it.")
    skipped: list[PageSkipped] = Field(description="What was left out of the copy.")


class PageMove(BaseModel):
    project_id: uuid.UUID | None = Field(
        default=None, description="Another project of the same workspace. Omit to stay."
    )
    parent_id: uuid.UUID | None = Field(description="Null moves the page to the root.")
    before_id: uuid.UUID | None = Field(
        default=None, description="Sibling to place the page before. Null places it last."
    )
    remember: bool = Field(default=False, description="Return a receipt to undo this move.")
    undo_token: str | None = Field(default=None, max_length=2048)
    dry_run: bool = Field(
        default=False,
        description="Change nothing: answer with who would gain access (`move_change`).",
    )
    confirm_widening: bool = Field(
        default=False,
        description="Needed when the move lets more people read the page or its sub-pages "
        "(`move_change.widening`); needs a browser session.",
    )
    confirm_site_offline: bool | None = Field(
        default=None,
        description="What the preview showed about the project's published site: false "
        "refuses a move that takes it offline (409 page.site_offline_confirmation_required "
        "with `move_change`), true lets it go. Omitted, it is not checked.",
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
    hidden_people: int = Field(
        default=0, description="How many more they are whom the caller may not know of."
    )
    raised_descendants: int = Field(
        description="Pages, and whiteboards under them, below this one raised with it so none "
        "is less confidential."
    )
    has_public_link: bool = Field(
        default=False,
        description="The page has a public link of its own or is published through the link "
        "of a page above it: raising it hides it from the link, lowering it does not widen it.",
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
    snapshot_only: bool = Field(
        description="Use the read-only snapshot while a living block is hidden."
    )
    text: str = Field(description="Plain text derived by the server, one line per block.")
    content: dict[str, Any] | None = Field(
        description="ProseMirror JSON of a doc page; null for the other kinds."
    )


class PageContentUpdate(BaseModel):
    base_version: int = Field(description="The version the caller read.")
    text: str = Field(max_length=1_000_000, description="One paragraph per line.")


class PageRevisionOrigin(BaseModel):
    author: str


class PageRevisionOut(BaseModel):
    id: uuid.UUID
    kind: PageRevisionKind
    label: str | None
    agent: PageRevisionAgent | None = Field(
        description="Set when an agent wrote the version for its author, null for their own hand."
    )
    agent_token_id: uuid.UUID | None = Field(
        default=None, description="The token the agent wrote with, when it used one."
    )
    agent_client: str | None = Field(
        default=None, description="The name the agent's client gave, when it gave one."
    )
    title: str = Field(description="Title of the page when the revision was kept.")
    created_at: datetime
    created_by_id: uuid.UUID | None
    created_by_name: str | None
    origin: PageRevisionOrigin | None = Field(
        default=None,
        description="Of a version brought in from another product, who wrote it there, when they "
        "have no account here.",
    )
    restored_from_id: uuid.UUID | None


class PageRevisionDetail(PageRevisionOut):
    text: str
    content: dict[str, Any] | None
    html: str | None = None


class PageRevisionCreate(BaseModel):
    label: Label | None = None


class RevisionChangeAuthor(BaseModel):
    name: str | None
    agent: PageRevisionAgent | None
    at: datetime


class RevisionBlockPreview(BaseModel):
    type: str
    text: str
    checked: bool | None = None


class RevisionBlockChange(BaseModel):
    id: str
    kind: Literal["same", "added", "removed", "changed"]
    before: RevisionBlockPreview | None = None
    after: RevisionBlockPreview | None = None
    author: RevisionChangeAuthor | None = None
    can_restore: bool = False


class PageRevisionComparison(BaseModel):
    title: str
    rows: list[RevisionBlockChange]
    current_version: int | None


class PageRevisionBlockRestore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    block_id: Annotated[str, Field(min_length=1)]
    base_version: Annotated[int, Field(ge=0)]


# --- References -------------------------------------------------------------


class PageCitation(BaseModel):
    """A memory item cited by a page, as the caller may see it.

    ``item`` has no title, excerpt or any other field unless its state is
    ``available``: ``restricted`` stands for an item the caller cannot read
    (render "restricted reference"), ``removed`` for one that no longer exists
    or is in the trash.
    """

    item_id: uuid.UUID = Field(description="The id written in the document.")
    item: RelatedItem
    page_id: uuid.UUID | None = Field(
        description="Set when the cited item is the mirror of a page: open that page."
    )
    whiteboard_id: uuid.UUID | None = Field(
        description="Set when the cited item is the mirror of a whiteboard: open that "
        "whiteboard. `page_id` is then null."
    )
    readers: int | None = Field(
        description="Editors only, available items only: how many of the people who can read "
        "this page can also read the item. Fewer than `page_readers` means that some readers "
        "of the page will see a restricted reference."
    )


class PageMention(BaseModel):
    """A page linked from a page. Only an ``available`` mention has fields, but for the
    title of a ``removed`` one in a trash the caller can read, in the references of a page."""

    page_id: uuid.UUID = Field(description="The id written in the document.")
    state: ReferenceState
    project_id: uuid.UUID | None = None
    kind: PageKind | None = None
    title: str | None = None
    icon: str | None = None
    level_rank: int | None = None


class PageWhiteboard(BaseModel):
    """A whiteboard embedded in a page. Only an ``available`` one has fields.

    ``restricted`` stands for a whiteboard the caller cannot open, of another
    workspace or that does not exist (any more): render the same placeholder
    as for a page the caller cannot open. ``removed`` is one in a trash the
    caller can read. The preview of an available one is read from
    ``GET /whiteboards/{whiteboard_id}/preview`` when ``has_preview``.
    """

    whiteboard_id: uuid.UUID = Field(description="The id written in the document.")
    state: ReferenceState
    project_id: uuid.UUID | None = None
    title: str | None = None
    icon: str | None = None
    level_rank: int | None = None
    version: int | None = Field(default=None, description="Changes when the scene changes.")
    has_preview: bool | None = None


class PageReferences(BaseModel):
    citations: list[PageCitation]
    mentions: list[PageMention]
    whiteboards: list[PageWhiteboard] = Field(
        default_factory=list, description="Whiteboards embedded in the page, in document order."
    )
    page_readers: int | None = Field(
        description="Editors only: how many people can read this page."
    )


class PageBacklink(BaseModel):
    """A page that points at something, or a whiteboard that shows it as a card, among the
    ones the caller can open."""

    id: uuid.UUID
    project_id: uuid.UUID
    kind: PageKind = Field(
        description="``whiteboard`` for a whiteboard that shows the target as a card (its "
        "``icon`` is null); the kind of the page otherwise."
    )
    title: str = Field(description="May be empty: the page is untitled.")
    icon: str | None
    level_rank: int
    updated_at: datetime


class ReferenceCandidate(BaseModel):
    """A memory item or a page the caller may cite or mention, found by its title."""

    target: ReferenceTarget = Field(
        description="`memory_item` is inserted as a citation, `page` as a page mention."
    )
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    level_rank: int
    item_kind: MemoryKind | None = Field(default=None, description="Memory items only.")
    page_kind: PageKind | None = Field(default=None, description="Pages only.")
    icon: str | None = None


class PrivatePagePerson(PageAudienceMember):
    eligible: bool
    reader: bool


class PagePrivacyOrigin(BaseModel):
    """Who a page that came from another product was kept for there, by name."""

    people: list[str] = []
    groups: list[str] = []


class PagePrivacy(BaseModel):
    owner_id: uuid.UUID | None
    people: list[PrivatePagePerson]
    origin: PagePrivacyOrigin | None = Field(
        default=None,
        description="Of a page brought in from another product, who it was kept for there. Names "
        "to show and nothing else: `people` says who reads it. Gone once somebody chooses here.",
    )


class PagePrivacyChange(BaseModel):
    mode: Literal["author", "self", "project", "members"]
    member_ids: set[uuid.UUID] = Field(default_factory=set)
    preview_token: str | None = None
    confirm: bool = False


class PagePrivacyPreview(BaseModel):
    preview_token: str
    gained: list[PageAudienceMember]
    lost: list[PageAudienceMember]
    unshared: list[PageAudienceMember] = Field(
        default_factory=list,
        description="Who this page, or one inside it, was shared with one by one: it stops "
        "being, also if the page is opened again later.",
    )
    hidden_people: int = Field(
        default=0, description="How many more they are whom the caller may not know of."
    )


class LinkPreviewRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class PageLinkPreviewOut(BaseModel):
    """What a page of the web says of itself; all null when it could not be read."""

    title: str | None = None
    description: str | None = None
    site_name: str | None = None
    image: str | None = Field(default=None, description="A small picture, as a data address.")
