import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, Field

from syna.instance.settings import FontPair, Palette
from syna.pages.models import PageKind
from syna.pages.schemas import CoverToken
from syna.sharing.content import PublicChart
from syna.sharing.models import SuspendReason
from syna.sites.schemas import SiteRowDetail, SiteView, SiteViewDefinition

LinkStatus = Literal["active", "suspended", "expired", "unavailable"]

STATUS_DESCRIPTION = (
    "`active`: anyone with the link reads the page now. `suspended`: not served, see "
    "`suspended_reason`: stopped by a level raise, the trash, a move or the workspace setting, "
    "or (`cannot_publish`) whoever confirmed the link could not create it now (role, workspace "
    "rule, clearance, membership); someone who may publish resumes it with a new confirmation "
    "and becomes who confirmed it. `expired`: past its expiry date. `unavailable`: not served "
    "for now (public links turned off on the instance)."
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
    pending_subpages: int | None = Field(
        description="Sub-pages that would qualify but are not public because nobody confirmed "
        "them yet (created, moved or restored under the shared page after the confirmation). "
        "Only for people who can manage the link, and only while it is active; else null."
    )
    pending_attachments: int | None = Field(
        description="Files shown in the pages that are not public because nobody confirmed them "
        "yet; same rule as `pending_subpages`. Confirm both with a preview, then "
        "`PATCH` with `resume` and `confirm`."
    )
    pending_database_values: bool | None = Field(
        description="Whether the link serves databases whose values are not public because "
        "it was confirmed before databases showed them: it shows their title and sub-pages "
        "only. Same rule as `pending_subpages`; a confirmation (`resume`) publishes them."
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
        description="Ignored: the preview always shows what confirming now would publish.",
    )


class PublicLinkPreview(BaseModel):
    """Exactly what would become public, as of now, if the caller confirmed it."""

    title: str
    project_id: uuid.UUID
    level_rank: int
    include_subpages: bool
    subpages: int = Field(description="Sub-pages that would be readable through the link.")
    attachments: int = Field(description="Files shown in those pages that would be downloadable.")
    citations: int = Field(description="Memory citations shown as a placeholder.")
    page_mentions: int = Field(description="Mentions of pages outside the link, as placeholders.")
    people: int = Field(description="Mentions of people shown as a placeholder.")
    living_blocks: int = Field(
        description="Living blocks in those pages: they are never public and are left out."
    )
    embedded_whiteboards: int = Field(
        description="Whiteboards embedded in those pages: they are never public and are left "
        "out. Whiteboards nested under the pages are never part of a link either."
    )
    embedded_databases: int = Field(description="Embedded database views left out of those pages.")
    databases: int = Field(
        description="Databases among those pages: anyone with the link reads the values their "
        "views show and the properties of their rows (people, files, emails, formulas and "
        "references outside the link stay hidden)."
    )
    workspace_name_shown: bool
    page_ids: list[uuid.UUID] = Field(
        description="The pages confirming publishes, the shared page first: send them back "
        "with the confirmation, with `attachment_ids`, `level_rank` and `project_id`."
    )
    attachment_ids: list[uuid.UUID] = Field(
        description="The files confirming makes downloadable; send them back the same way."
    )
    new_subpages: int | None = Field(
        description="When the page already has a link: sub-pages of this preview that it does "
        "not serve yet. Null without a link."
    )
    new_attachments: int | None = Field(
        description="When the page already has a link: files of this preview that it does not "
        "serve yet. Null without a link."
    )


_STALE = (
    " When anything differs from what confirming would publish now, the answer is 409 "
    "`public_link.preview_stale` with the fresh preview in `params.preview`: show it and "
    "confirm that one."
)


class ConfirmedScope(BaseModel):
    """The preview being confirmed, sent back as it was received."""

    page_ids: list[uuid.UUID] | None = Field(
        default=None, description="The `page_ids` of the preview." + _STALE
    )
    attachment_ids: list[uuid.UUID] | None = Field(
        default=None, description="The `attachment_ids` of the preview."
    )
    level_rank: int | None = Field(default=None, description="The `level_rank` of the preview.")
    project_id: uuid.UUID | None = Field(
        default=None, description="The `project_id` of the preview."
    )
    database_values: bool = Field(
        default=False,
        description="True when the caller showed that the values of the databases of the "
        "preview (`databases`) become public. Without it, the link shows its database pages "
        "as a title and their sub-pages only, and their rows without properties.",
    )


class PublicLinkCreate(ConfirmedScope):
    """The four fields of the preview are required (422 ``public_link.scope_required``)."""

    include_subpages: bool = False
    expires_at: AwareDatetime | None = None
    confirm: bool = Field(
        default=False,
        description="Must be true: the caller saw the preview of what becomes public.",
    )


class PublicLinkUpdate(ConfirmedScope):
    """Fields absent keep their value. A change that shows more needs ``confirm``.

    Resuming (also to take a link over) and turning sub-pages on confirm again
    what is published: they need the preview's ``page_ids``, ``attachment_ids``,
    ``level_rank`` and ``project_id`` (422 ``public_link.scope_required``
    without them), and publish exactly that.
    """

    include_subpages: bool | None = None
    expires_at: AwareDatetime | None = None
    resume: bool = Field(
        default=False,
        description="Confirm the link again for the page as it is now: a suspended link serves "
        "again, pending sub-pages and files become public, and the caller becomes who "
        "confirmed it. Needs `confirm`.",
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


class PublicCover(BaseModel):
    """The cover of a page read through a public link."""

    token: CoverToken | None = Field(
        description="A built-in cover: the name of one of the colours the client draws."
    )
    url: str | None = Field(
        description="An image cover served by the link: /public/shares/{token}/attachments/{id}."
    )
    offset: int = Field(description="Where an image sits in its frame, from 0 (top) to 100.")


class PublicAppearance(BaseModel):
    """The look of the instance, so a public page wears it without asking the instance."""

    palette: Palette
    font_pair: FontPair


class PublicPage(BaseModel):
    """A page read through a public link."""

    id: uuid.UUID
    title: str
    kind: PageKind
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
    full_width: bool = Field(
        description="Whether the page is shown across the whole width of the window."
    )
    show_subpages: bool = Field(
        description="Whether the page lists its sub-pages (`pages`) under the text; editors "
        "can turn the section off."
    )
    content: dict[str, Any] | None = Field(
        description="ProseMirror JSON, limited to the node types and marks of the editor. "
        "Memory citations read `citationPlaceholder`, pages outside the link "
        "`mentionPlaceholder`, people `personPlaceholder` or plain text (never an id); files "
        "point at /public/shares/{token}/attachments/{id}. A file the link does not serve "
        "(not confirmed, above the level, elsewhere) keeps its block with an empty `url`: "
        "show a neutral placeholder. Links and media addresses are http, https or mailto; "
        "a link mark carries only `href`."
    )
    chart: PublicChart | None = None
    description: str | None = Field(
        default=None,
        description="For a database: its description, as plain text. Null for other kinds or "
        "when it has none.",
    )
    views: list[SiteViewDefinition] | None = Field(
        default=None,
        description="For a database: its table, board and list views, as a public site shows "
        "them. The first comes with its rows in `view`; read another with "
        "/public/shares/{token}/pages/{page_id}/views/{view_id}. Null for other kinds, and for "
        "a link confirmed before databases showed their values (`pages` lists the rows).",
    )
    view: SiteView | None = Field(
        default=None,
        description="The first of `views`, with only the rows the link serves. A cell `target` "
        "is always a page of the link; a value the public may not read (people, files, "
        "formulas, emails, relations and links to pages outside the link) is a `placeholder`.",
    )
    row: SiteRowDetail | None = Field(
        default=None,
        description="For a row of a database the link serves: its property values, made safe "
        "like the cells of `view`. Null for other kinds, when the link does not serve the "
        "database of the row, or when it was confirmed before databases showed their values.",
    )
    cover: PublicCover | None = Field(
        description="The cover of the page; null when it has none, or when its image is a file "
        "the link does not serve."
    )
    workspace_name: str | None
    appearance: PublicAppearance
    pages: list[PublicPageNode] = Field(
        description="The pages of the link, the shared page first: open them with "
        "/public/shares/{token}/pages/{page_id}."
    )
    truncated: bool = Field(
        default=False,
        description="There are more pages or rows than one reader is served: `pages` and the "
        "views leave the rest out. Say so.",
    )
