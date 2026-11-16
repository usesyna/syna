"""Settings and credentials of a GitHub connection."""

from datetime import date
from typing import Annotated

from pydantic import BaseModel, Field, SecretStr, StringConstraints, field_validator

Repository = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
]


class GitHubConfig(BaseModel):
    repositories: list[Repository] = Field(
        default_factory=list,
        title="Repositories",
        description="Repositories to import, written as owner/name.",
        examples=[["octocat/hello-world"]],
    )
    start_date: date | None = Field(
        default=None,
        title="Import from",
        description=(
            "Import only issues, pull requests and comments updated on or after this date. "
            "Leave empty to import the whole history."
        ),
    )
    issues: bool = Field(default=True, title="Issues", description="Import issues.")
    pull_requests: bool = Field(
        default=True, title="Pull requests", description="Import pull requests."
    )
    comments: bool = Field(
        default=True,
        title="Comments",
        description="Import the conversation of the imported issues and pull requests.",
    )
    api_url: str = Field(
        default="https://api.github.com",
        title="API address",
        description=(
            "Change it only for GitHub Enterprise Server, "
            "for example https://github.example.com/api/v3."
        ),
    )

    @field_validator("api_url")
    @classmethod
    def _normalize_api_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("https://", "http://")):
            raise ValueError("must start with https://")
        return value


class GitHubSecrets(BaseModel):
    access_token: SecretStr = Field(
        title="Access token",
        description=(
            "A fine-grained personal access token limited to the repositories to import, with "
            "read access to Issues, Pull requests and Metadata. Add write access to Issues "
            "to create issues and comments from Syna."
        ),
    )
    webhook_secret: SecretStr | None = Field(
        default=None,
        title="Webhook secret",
        description=(
            "The secret entered in the webhook settings on GitHub. "
            "Needed only to receive changes in real time."
        ),
    )
