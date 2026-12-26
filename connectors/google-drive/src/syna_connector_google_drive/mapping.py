"""Which Drive files are imported, how their text is read, and how they become items."""

import re
from dataclasses import dataclass
from typing import Any, Literal

from syna_connector_sdk import Author, FileText, Item, ItemType

FOLDER = "application/vnd.google-apps.folder"
GOOGLE_DOC = "application/vnd.google-apps.document"
GOOGLE_SHEET = "application/vnd.google-apps.spreadsheet"
GOOGLE_SLIDES = "application/vnd.google-apps.presentation"

#: Fields read for every file, in listings, changes and single reads alike.
FILE_FIELDS = (
    "id,name,mimeType,parents,driveId,trashed,size,createdTime,modifiedTime,webViewLink,"
    "inheritedPermissionsDisabled,owners(displayName,emailAddress),"
    "lastModifyingUser(displayName,emailAddress)"
)

#: Google files exported to text: the export format and the body format of the item.
EXPORTS: dict[str, tuple[str, Literal["markdown", "text"]]] = {
    GOOGLE_DOC: ("text/markdown", "markdown"),
    # Google exports the first sheet only.
    GOOGLE_SHEET: ("text/csv", "text"),
    GOOGLE_SLIDES: ("text/plain", "text"),
}
#: Uploaded files whose content is read as it is.
TEXT_FILES: dict[str, Literal["markdown", "text"]] = {
    "text/plain": "text",
    "text/markdown": "markdown",
    "text/x-markdown": "markdown",
    "text/csv": "text",
}
PDF = "application/pdf"
WORD = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
OLD_WORD = "application/msword"
#: Documents read by the core, with the extension that tells it what they should be.
DOCUMENTS = {PDF: ".pdf", WORD: ".docx"}
#: Files that are not text by themselves, with the word used to describe them. The core reads
#: the documents among them; the others are imported by name and link only.
OTHER_FILES = {
    PDF: "PDF file",
    WORD: "Word document",
    OLD_WORD: "Word document",
    "application/vnd.ms-excel": "Excel spreadsheet",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "Excel spreadsheet",
    "application/vnd.ms-powerpoint": "PowerPoint presentation",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": (
        "PowerPoint presentation"
    ),
}

#: Longest body kept, in characters; the rest is cut with a note.
MAX_CHARS = 200_000
#: Bytes downloaded from an uploaded text file: enough for MAX_CHARS of any UTF-8 text.
MAX_BYTES = MAX_CHARS * 4

# Google writes the images of a Doc into its Markdown export as base64 data.
_DATA_IMAGE_REFERENCE = re.compile(r"^\[[^\]]*\]:\s*<?data:image/[^\s>]*>?\s*$", re.MULTILINE)
_DATA_IMAGE_INLINE = re.compile(r"!\[[^\]]*\]\(<?data:image/[^)]*\)")
_IMAGE_REFERENCE = re.compile(r"!\[[^\]]*\]\[image\d+\]")


def setting_for(mime_type: str) -> str | None:
    """The configuration toggle that covers a file type, or None when it is never imported."""
    if mime_type == GOOGLE_DOC:
        return "google_docs"
    if mime_type == GOOGLE_SHEET:
        return "google_sheets"
    if mime_type == GOOGLE_SLIDES:
        return "google_slides"
    if mime_type in TEXT_FILES:
        return "text_files"
    if mime_type in OTHER_FILES:
        return "other_files"
    return None


@dataclass(frozen=True)
class Location:
    """Where a file sits in the scope of the connection."""

    #: Folder names from the chosen folder or shared drive down to the parent of the file.
    path: tuple[str, ...]
    #: A folder between the chosen one and the file has limited access.
    restricted: bool


@dataclass(frozen=True)
class Content:
    body: str
    body_format: Literal["markdown", "text"]
    #: full, truncated, not_imported, not_allowed, flagged, busy, or why the core read no text:
    #: no_text, unsupported, too_large, failed (kept in the metadata).
    state: str


def text_content(text: str, body_format: Literal["markdown", "text"]) -> Content:
    """The body of an item, cut to MAX_CHARS with a note saying so."""
    if body_format == "markdown":
        text = clean_markdown(text)
    text = text.replace("\r\n", "\n").strip()
    if len(text) <= MAX_CHARS:
        return Content(text, body_format, "full")
    note = (
        f"[Truncated: this file is longer than {MAX_CHARS:,} characters. "
        "Open it in Google Drive to read the rest.]"
    )
    return Content(f"{text[:MAX_CHARS].rstrip()}\n\n{note}", body_format, "truncated")


def clean_markdown(text: str) -> str:
    """Drop the images Google embeds as base64 data: they are not text and can be huge."""
    text = _DATA_IMAGE_REFERENCE.sub("", text)
    text = _DATA_IMAGE_INLINE.sub("", text)
    text = _IMAGE_REFERENCE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", text)


def document_content(mime_type: str, read: FileText) -> Content:
    """The body of a document the core read, or why it has no text."""
    if read.state != "done":
        return placeholder(mime_type, read.state, read.detail)
    if not read.truncated:
        # A detail tells of the pages it could not read.
        text = f"{read.text.rstrip()}\n\n[{read.detail}.]" if read.detail else read.text
        return Content(text, read.body_format, "full")
    note = (
        "[Truncated: this file is longer than what Syna reads. "
        "Open it in Google Drive to read the rest.]"
    )
    return Content(f"{read.text.rstrip()}\n\n{note}", read.body_format, "truncated")


def placeholder(mime_type: str, state: str, detail: str | None = None) -> Content:
    """The body of a file whose text is not imported, saying why."""
    if detail:
        why = f"{detail.rstrip('.')}."
    elif state == "too_large":
        why = "It is too large for Google to export as text (more than 10 MB)."
    elif state == "not_allowed":
        why = "Its owner does not allow downloading or copying it."
    elif state == "flagged":
        why = "Google marked it as harmful, so it was not downloaded."
    elif state == "busy":
        why = (
            "Google does not allow more downloads of it for now. Syna reads it when it changes "
            "or at the next full sync."
        )
    else:
        why = "Syna imports its name and location only."
    kind = OTHER_FILES.get(mime_type, "File")
    return Content(
        f"{kind} in Google Drive. {why} Open it in Google Drive to read it.", "text", state
    )


def file_item(file: dict[str, Any], location: Location, content: Content) -> Item:
    owner = next(iter(file.get("owners") or []), None) or {}
    editor = file.get("lastModifyingUser") or {}
    # Files in shared drives have no owner: the last editor stands in for the author.
    person = owner if owner.get("displayName") else editor
    metadata: dict[str, Any] = {
        "mime_type": file["mimeType"],
        "path": " / ".join(location.path),
        "content": content.state,
    }
    if owner.get("displayName"):
        metadata["owner"] = owner["displayName"]
    if editor.get("displayName"):
        metadata["last_modified_by"] = editor["displayName"]
    return Item(
        external_id=file["id"],
        type=ItemType.DOCUMENT,
        title=file.get("name") or "Untitled",
        body=content.body,
        body_format=content.body_format,
        url=file.get("webViewLink") or f"https://drive.google.com/file/d/{file['id']}/view",
        author=(
            Author(name=person["displayName"], external_id=person.get("emailAddress"))
            if person.get("displayName")
            else None
        ),
        created_at=file.get("createdTime"),
        updated_at=file.get("modifiedTime"),
        # Removing the folder removes the file (see the connector).
        parent_external_id=next(iter(file.get("parents") or []), None),
        # Folders are never imported as items.
        parent_is_scope=True,
        restricted=location.restricted,
        metadata=metadata,
    )
