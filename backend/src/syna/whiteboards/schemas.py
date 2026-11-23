import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from syna.icons import StandardIcon
from syna.memory.access import ReferenceState
from syna.pages.schemas import PageBreadcrumb
from syna.workspaces.models import Role
from syna.workspaces.schemas import ContentMoveChange

Title = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]


class WhiteboardOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    parent_page_id: uuid.UUID | None = Field(
        description="The page the whiteboard is nested under; null at the top level of the project."
    )
    position: int = Field(
        description="Order among the children of the parent page (sub-pages and whiteboards); "
        "meaningless at the top level."
    )
    title: str = Field(description="May be empty: the whiteboard is untitled.")
    icon: str | None
    level_rank: int
    version: int = Field(description="Version of the stored content.")
    has_preview: bool
    preview_pending: bool = Field(description="The board has content waiting for a preview.")
    created_by_id: uuid.UUID | None
    updated_by_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    trashed_at: datetime | None
    role: Role = Field(description="Role of the caller: viewers open the whiteboard read-only.")
    breadcrumbs: list[PageBreadcrumb] = Field(
        default_factory=list,
        description="The parent page and its ancestors, from the root down. Only filled when "
        "one whiteboard is returned, empty in lists.",
    )


class WhiteboardCreate(BaseModel):
    title: Title = ""
    icon: StandardIcon | None = None
    level_rank: int | None = Field(
        default=None,
        description="Defaults to the level of the parent page, or to the default level of the "
        "project. Never below the level of the parent page.",
    )
    parent_page_id: uuid.UUID | None = Field(
        default=None,
        description="A page of the project, not in the trash and not a database, to nest the "
        "whiteboard under; it is placed last among the page's children. Null: the top level.",
    )


class WhiteboardUpdate(BaseModel):
    title: Title = ""
    icon: StandardIcon | None = Field(default=None, description="Set to null to remove.")


class WhiteboardMove(BaseModel):
    project_id: uuid.UUID | None = Field(
        default=None, description="A project of the same workspace. Omit to stay."
    )
    parent_page_id: uuid.UUID | None = Field(
        default=None,
        description="A page of the target project to nest the whiteboard under. Null or "
        "omitted: the top level of the project. Under a more confidential page the whiteboard "
        "is raised to its level.",
    )
    before_id: uuid.UUID | None = Field(
        default=None,
        description="A child of the parent page (sub-page or whiteboard) to place the "
        "whiteboard before. Null places it last.",
    )
    remember: bool = Field(default=False, description="Return a receipt to undo this move.")
    undo_token: str | None = Field(default=None, max_length=2048)
    dry_run: bool = Field(
        default=False,
        description="Change nothing: answer with who would gain access (`move_change`).",
    )
    confirm_widening: bool = Field(
        default=False,
        description="Needed when the move lets more people read the whiteboard "
        "(`move_change.widening`); needs a browser session.",
    )


class WhiteboardMoved(WhiteboardOut):
    """The whiteboard after the move, or as it is for a ``dry_run``."""

    undo_token: str | None = None
    undo_replay: uuid.UUID | None = None
    applied: bool = Field(description="False for a dry run: nothing changed.")
    move_change: ContentMoveChange | None = Field(
        description="Who gains access, for a move to another project; null otherwise."
    )


class WhiteboardLevelUpdate(BaseModel):
    level_rank: int
    confirm_lowering: bool = Field(
        default=False, description="Required to lower a level: it widens the audience."
    )
    dry_run: bool = Field(default=False, description="Only return what would change.")


class WhiteboardAudienceMember(BaseModel):
    user_id: uuid.UUID
    name: str


class WhiteboardLevelChange(BaseModel):
    """Outcome, or preview, of a level change."""

    applied: bool
    from_rank: int
    to_rank: int
    gained_access: list[WhiteboardAudienceMember] = Field(
        description="Members of the project who can open the whiteboard only after the change."
    )
    lost_access: list[WhiteboardAudienceMember] = Field(
        description="Members of the project who can no longer open the whiteboard."
    )
    images: int = Field(
        description="Images uploaded for the whiteboard that change level along with it."
    )
    whiteboard: WhiteboardOut


class WhiteboardTrashed(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    icon: str | None
    level_rank: int
    trashed_at: datetime
    purge_at: datetime = Field(description="When the whiteboard is deleted for good.")


class WhiteboardFile(BaseModel):
    """An image of the scene: a reference to a stored attachment, never the image itself."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    attachment_id: uuid.UUID = Field(alias="attachmentId")
    mime_type: str = Field(alias="mimeType", max_length=127)
    created: int = Field(default=0, description="Milliseconds since the epoch.")


class WhiteboardScene(BaseModel):
    """The scene of a whiteboard, as Excalidraw loads it."""

    version: int
    scene_hash: str = Field(description="SHA-256 digest of the stored scene and file references.")
    elements: list[dict[str, Any]] = Field(
        description="Excalidraw elements, back to front, without the deleted ones."
    )
    files: dict[str, WhiteboardFile] = Field(
        description="References to the images of the elements, by Excalidraw file id."
    )


class WhiteboardSceneUpdate(BaseModel):
    base_version: int = Field(description="The version the caller read.")
    elements: list[dict[str, Any]] = Field(description="Excalidraw elements, back to front.")
    files: dict[str, WhiteboardFile] = Field(default_factory=dict)


class WhiteboardImage(BaseModel):
    """An uploaded image: put ``file`` in the files of the scene under the id of the element."""

    attachment_id: uuid.UUID
    size_bytes: int
    url: str = Field(description="Where the image is read.")
    file: WhiteboardFile


CardKind = Literal["page", "database", "whiteboard"]


class WhiteboardCard(BaseModel):
    """What a card of the whiteboard stands for, as the caller may see it.

    ``available``: the caller can open the target; ``removed``: it is in a trash
    the caller can read (same fields, ``can_restore`` when the caller may take it
    out); ``restricted``: anything else, the caller cannot open it, it is in
    another workspace or it does not exist, with nothing but the kind and id the
    card itself holds.
    """

    kind: CardKind = Field(
        description="The real kind of a target the caller can read; for a restricted one, "
        "the kind written on the card."
    )
    id: uuid.UUID
    state: ReferenceState
    title: str | None = None
    icon: str | None = None
    level_rank: int | None = None
    project_id: uuid.UUID | None = None
    project_name: str | None = None
    breadcrumbs: list[PageBreadcrumb] = Field(
        default_factory=list,
        description="The parent page and its ancestors the caller can open, from the root down.",
    )
    excerpt: str | None = Field(
        default=None, description="The first words of a page's text; null for other kinds."
    )
    updated_at: datetime | None = None
    can_restore: bool = False


class WhiteboardCards(BaseModel):
    cards: list[WhiteboardCard] = Field(
        description="Each target once, in the order of its first card from back to front."
    )
    truncated: bool = Field(
        description="The scene shows more targets than are resolved in one call; the ones "
        "beyond the limit are left out."
    )
