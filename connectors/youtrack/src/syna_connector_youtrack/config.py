"""Settings and credentials of a YouTrack connection."""

import re
from datetime import date
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, Field, SecretStr, field_validator


def _short_name(value: str) -> str:
    value = value.strip().upper()
    if not re.fullmatch(r"[^\W\d]\w*", value):
        raise ValueError("must be the short name of a project, such as ABC")
    return value


ProjectShortName = Annotated[str, AfterValidator(_short_name)]


class YouTrackConfig(BaseModel):
    site_url: str = Field(
        title="YouTrack address",
        description=(
            "Address of your YouTrack, for example https://example.youtrack.cloud. A server of "
            "your own may include a path, such as https://example.com/youtrack."
        ),
        examples=["https://example.youtrack.cloud"],
    )
    projects: list[ProjectShortName] = Field(
        default_factory=list,
        title="Projects",
        description="Short names of the projects to import, for example ABC.",
        examples=[["ABC"]],
    )
    comments: bool = Field(
        default=True, title="Comments", description="Import the comments of the imported issues."
    )
    start_date: date | None = Field(
        default=None,
        title="Import from",
        description=(
            "Import only issues updated on or after this date. "
            "Leave empty to import the whole history."
        ),
    )
    restricted_content: Literal["skip", "import"] = Field(
        default="skip",
        title="Restricted content",
        description=(
            "What to do with issues and comments whose visibility is limited to some groups or "
            "people. 'skip' leaves them out. 'import' brings them in and Syna stores them at its "
            "highest confidentiality level, so only people allowed to see that level can read "
            "them."
        ),
    )

    @property
    def import_restricted(self) -> bool:
        return self.restricted_content == "import"

    @field_validator("site_url")
    @classmethod
    def _normalize_site_url(cls, value: str) -> str:
        value = value.strip()
        if "://" not in value:
            value = f"https://{value}"
        parts = urlsplit(value)
        if (
            parts.scheme.lower() != "https"
            or not parts.hostname
            or "@" in parts.netloc
            or parts.query
            or parts.fragment
        ):
            raise ValueError("must be an address such as https://example.youtrack.cloud")
        path = parts.path.rstrip("/").removesuffix("/api").rstrip("/")
        return f"https://{parts.netloc.lower()}{path}"


class YouTrackSecrets(BaseModel):
    token: SecretStr = Field(
        title="Permanent token",
        description=(
            "A permanent token with the YouTrack scope, created in your YouTrack profile under "
            "Account Security, New token. It reads what its owner can read."
        ),
    )
