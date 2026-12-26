"""Settings and credentials of a Google Drive connection."""

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, Field
from syna_connector_google_common import GoogleAuthConfig, GoogleAuthSecrets

_ID = re.compile(r"[A-Za-z0-9_-]{10,}")
_IN_URL = re.compile(r"(?:/folders/|[?&]id=)([A-Za-z0-9_-]{10,})")


def _folder_id(value: str) -> str:
    """A folder or shared drive id, also when pasted as the address shown in the browser."""
    value = value.strip()
    found = _IN_URL.search(value)
    if found:
        return found.group(1)
    if not _ID.fullmatch(value):
        raise ValueError(
            "must be the address of a folder, such as "
            "https://drive.google.com/drive/folders/1AbC..., or its ID"
        )
    return value


FolderId = Annotated[str, AfterValidator(_folder_id)]


class DriveConfig(GoogleAuthConfig):
    folders: list[FolderId] = Field(
        default_factory=list,
        title="Folders and shared drives",
        description=(
            "Folders and shared drives to import, with everything inside them. Paste the "
            "address of a folder or shared drive as shown in the browser, or its ID."
        ),
        examples=[["https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOp"]],
    )
    google_docs: bool = Field(
        default=True, title="Google Docs", description="Import Google Docs as Markdown."
    )
    google_sheets: bool = Field(
        default=True,
        title="Google Sheets",
        description="Import the first sheet of each spreadsheet as CSV text.",
    )
    google_slides: bool = Field(
        default=True,
        title="Google Slides",
        description="Import the text of each presentation.",
    )
    text_files: bool = Field(
        default=True,
        title="Text and Markdown files",
        description="Import uploaded .txt, .md and .csv files.",
    )
    other_files: bool = Field(
        default=True,
        title="PDF and Office files",
        description=(
            "Import the text of PDF and Word files. Excel and PowerPoint files, and Word files "
            "in the old .doc format, are imported by name, folder and link."
        ),
    )
    restricted_content: Literal["skip", "import"] = Field(
        default="skip",
        title="Restricted content",
        description=(
            "What to do with files inside a folder whose access is limited to fewer people "
            "than the folder or shared drive chosen above (folders with limited access in "
            "Google Drive). 'skip' leaves them out. 'import' brings them in and Syna stores "
            "them at its highest confidentiality level, so only people allowed to see that "
            "level can read them."
        ),
    )

    @property
    def import_restricted(self) -> bool:
        return self.restricted_content == "import"


class DriveSecrets(GoogleAuthSecrets):
    """Only the sign-in secrets: the connector receives no webhooks."""
