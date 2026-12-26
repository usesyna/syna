"""What the files of a project look like to a reader of the Files tab."""

import enum
import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from syna.files.extract import ExtractionState


class FileExtraction(BaseModel):
    state: ExtractionState = Field(
        description="queued, scanning (the scanned pages are being read; the written text is "
        "there already), done, no_text (nothing to read, or a scan not read), unsupported, "
        "too_large or failed."
    )
    detail: str | None = Field(
        description="Why there is no text, or which pages are missing, in plain language."
    )
    requested_at: datetime
    finished_at: datetime | None
    page_count: int | None
    scanned_pages: int | None = Field(
        description="Pages whose text was read from a scan or a photo, where letters and digits "
        "may be wrong. Null when scans were not looked for."
    )
    truncated: bool = Field(description="The text was cut at the character limit.")


class FileKind(enum.StrEnum):
    # A file in memory: its id is the memory item's.
    UPLOAD = "upload"
    # A file shown in pages only: its id is the attachment's.
    PAGE = "page"


class FileOrigin(enum.StrEnum):
    UPLOAD = "upload"
    PAGE = "page"
    IMPORT = "import"


class TypeGroup(enum.StrEnum):
    IMAGE = "image"
    PDF = "pdf"
    DOC = "doc"
    HTML = "html"
    SHEET = "sheet"
    ARCHIVE = "archive"
    OTHER = "other"


class UploaderKind(enum.StrEnum):
    PERSON = "person"
    AGENT = "agent"


class FileUploader(BaseModel):
    key: str | None = Field(
        description="`u:<user id>` for a person, `t:<token id>` for an access token: "
        "the `uploader` filter."
    )
    kind: UploaderKind
    user_id: uuid.UUID | None = Field(description="The person, or the owner of the agent.")
    name: str | None = Field(description="The person's name, or the agent's client name.")
    client_name: str | None
    owner_name: str | None = Field(description="For an agent: the person it works for.")


class FilePageRef(BaseModel):
    id: uuid.UUID
    title: str


class FileUsage(BaseModel):
    count: int = Field(description="Pages the caller can open that show the file.")
    first: FilePageRef | None = Field(description="The most recently updated of them.")


class FileCopyOf(BaseModel):
    id: uuid.UUID
    name: str


class ProjectFileOut(BaseModel):
    id: uuid.UUID = Field(description="The memory item for an upload, the attachment otherwise.")
    kind: FileKind
    origin: FileOrigin
    item_id: uuid.UUID | None
    attachment_id: uuid.UUID = Field(description="Download at /attachments/{id}/content.")
    name: str
    content_type: str
    file_type: str | None = Field(description="Recognized from the content, for uploads.")
    type_group: TypeGroup
    size_bytes: int
    level_rank: int
    created_at: datetime
    uploader: FileUploader
    batch_id: uuid.UUID
    used_in: FileUsage
    copy_of: FileCopyOf | None = Field(
        description="The file kept among identical ones, when this one is an unused copy."
    )
    twins: int = Field(description="Files with the same content the caller can see, this included.")
    old: bool = Field(description="Older than six months and in no page.")
    large: bool = Field(description="Larger than 10 MiB.")
    trash_with_page: bool = Field(
        description="An imported file: it goes to the trash and comes back with its page only, "
        "never on its own."
    )
    trashed_at: datetime | None
    purge_at: datetime | None
    extraction: FileExtraction | None


class ProjectFilePage(BaseModel):
    files: list[ProjectFileOut]
    next_cursor: str | None


class FileBatchCopyOf(BaseModel):
    id: uuid.UUID
    started_at: datetime
    page: FilePageRef | None


class FileBatchOut(BaseModel):
    id: uuid.UUID
    uploader: FileUploader
    started_at: datetime
    file_count: int
    total_bytes: int
    used_count: int
    used_summary_page: FilePageRef | None = Field(
        description="The page that shows most of the batch's files."
    )
    duplicate_of: FileBatchCopyOf | None = Field(
        description="An earlier batch every file of this one is an unused copy of."
    )
    files: list[ProjectFileOut] = Field(description="The first 24 files.")
    more: bool


class FileBatchPage(BaseModel):
    batches: list[FileBatchOut]
    next_cursor: str | None


class FilePageOut(BaseModel):
    id: uuid.UUID
    title: str
    icon: str | None
    level_rank: int
    updated_at: datetime


class FileDetailOut(ProjectFileOut):
    pages: list[FilePageOut] = Field(description="Pages that show the file, at most 50.")
    page_count: int


class FileTotal(BaseModel):
    count: int
    bytes: int


class RecentFiles(BaseModel):
    count: int
    by_agents: int


class TypeFacet(BaseModel):
    type_group: TypeGroup
    count: int


class OriginFacet(BaseModel):
    origin: FileOrigin
    count: int


class UploaderFacet(BaseModel):
    key: str
    kind: UploaderKind
    name: str | None
    owner_name: str | None
    count: int


class FilesSummary(BaseModel):
    total: FileTotal
    recent_7d: RecentFiles
    used: FileTotal
    unused: FileTotal
    copies: FileTotal
    old: FileTotal
    large: FileTotal
    types: list[TypeFacet]
    origins: list[OriginFacet]
    uploaders: list[UploaderFacet]


class FileIds(BaseModel):
    ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=200,
        description="Memory item ids for files in memory, attachment ids for files of pages.",
    )


class FileInsert(BaseModel):
    page_id: uuid.UUID = Field(description="A doc page of the file's project the caller edits.")


class FileInsertOut(BaseModel):
    page_id: uuid.UUID
    block_id: str = Field(description="The block added at the end of the page.")
    version: int = Field(description="The version of the page with the block.")
