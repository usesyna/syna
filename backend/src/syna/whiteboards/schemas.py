import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from syna.workspaces.models import Role
from syna.workspaces.schemas import ContentMoveChange

Title = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]


class WhiteboardOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    title: str = Field(description="May be empty: the whiteboard is untitled.")
    level_rank: int
    version: int = Field(description="Version of the stored content.")
    has_preview: bool
    created_by_id: uuid.UUID | None
    updated_by_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    trashed_at: datetime | None
    role: Role = Field(description="Role of the caller: viewers open the whiteboard read-only.")


class WhiteboardCreate(BaseModel):
    title: Title = ""
    level_rank: int | None = Field(
        default=None, description="Defaults to the default level of the project."
    )


class WhiteboardUpdate(BaseModel):
    title: Title


class WhiteboardMove(BaseModel):
    project_id: uuid.UUID = Field(description="Another project of the same workspace.")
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
