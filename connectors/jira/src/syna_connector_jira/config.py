"""Settings and credentials of a Jira Cloud connection."""

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, SecretStr, field_validator


def _project_key(value: str) -> str:
    value = value.strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9_]+", value):
        raise ValueError("must be a project key such as DOCS")
    return value


ProjectKey = Annotated[str, AfterValidator(_project_key)]


class JiraConfig(BaseModel):
    site_url: str = Field(
        title="Jira site",
        description="Address of your Jira Cloud site, for example https://acme.atlassian.net.",
        examples=["https://acme.atlassian.net"],
    )
    projects: list[ProjectKey] = Field(
        default_factory=list,
        title="Projects",
        description="Keys of the projects to import, for example DOCS.",
        examples=[["DOCS"]],
    )
    start_date: date | None = Field(
        default=None,
        title="Import from",
        description=(
            "Import only issues updated on or after this date. "
            "Leave empty to import the whole history."
        ),
    )
    comments: bool = Field(
        default=True, title="Comments", description="Import the comments of the imported issues."
    )
    restricted_content: Literal["skip", "import"] = Field(
        default="skip",
        title="Restricted content",
        description=(
            "What to do with issues that have a security level and with comments limited to a "
            "role or a group. 'skip' leaves them out. 'import' brings them in and Syna stores "
            "them at its highest confidentiality level, so only people allowed to see that "
            "level can read them."
        ),
    )

    @property
    def import_restricted(self) -> bool:
        return self.restricted_content == "import"

    @field_validator("site_url")
    @classmethod
    def _normalize_site_url(cls, value: str) -> str:
        value = value.strip().rstrip("/").lower()
        if "://" not in value:
            value = f"https://{value}"
        if not re.fullmatch(r"https://[a-z0-9][a-z0-9-]*\.atlassian\.net", value):
            raise ValueError("must be a Jira Cloud address such as https://acme.atlassian.net")
        return value


class JiraSecrets(BaseModel):
    email: SecretStr = Field(
        title="Account email",
        description="Email address of the Atlassian account the API token belongs to.",
    )
    api_token: SecretStr = Field(
        title="API token",
        description=(
            "An API token of that account, created at id.atlassian.com under Security, "
            "API tokens. The account needs to browse the projects to import."
        ),
    )
    webhook_secret: SecretStr | None = Field(
        default=None,
        title="Webhook secret",
        description=(
            "The secret entered in the webhook settings in Jira. "
            "Needed only to receive changes in real time."
        ),
    )
