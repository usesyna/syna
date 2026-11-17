"""Settings and credentials of a Confluence Cloud connection."""

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, SecretStr, field_validator


def _space_key(value: str) -> str:
    value = value.strip()
    # Personal spaces start with a tilde.
    if not re.fullmatch(r"~?[A-Za-z0-9][A-Za-z0-9._-]*", value):
        raise ValueError("must be a space key such as DOCS")
    return value


SpaceKey = Annotated[str, AfterValidator(_space_key)]


class ConfluenceConfig(BaseModel):
    site_url: str = Field(
        title="Confluence site",
        description="Address of your Atlassian Cloud site, for example https://acme.atlassian.net.",
        examples=["https://acme.atlassian.net"],
    )
    spaces: list[SpaceKey] = Field(
        default_factory=list,
        title="Spaces",
        description="Keys of the spaces to import, for example DOCS.",
        examples=[["DOCS"]],
    )
    blog_posts: bool = Field(
        default=False,
        title="Blog posts",
        description="Import the blog posts of the spaces as well as their pages.",
    )
    comments: bool = Field(
        default=True,
        title="Comments",
        description="Import the footer and inline comments of the imported pages.",
    )
    start_date: date | None = Field(
        default=None,
        title="Import from",
        description=(
            "Import only pages updated on or after this date. "
            "Leave empty to import the whole history."
        ),
    )
    restricted_content: Literal["skip", "import"] = Field(
        default="skip",
        title="Restricted content",
        description=(
            "What to do with pages that have view restrictions, and with their comments. "
            "'skip' leaves them out. 'import' brings them in and Syna stores them at its "
            "highest confidentiality level, so only people allowed to see that level can "
            "read them."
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
        # People paste the address of a page: keep the site only.
        value = re.sub(r"/wiki(/.*)?$", "", value)
        if not re.fullmatch(r"https://[a-z0-9][a-z0-9-]*\.atlassian\.net", value):
            raise ValueError(
                "must be a Confluence Cloud address such as https://acme.atlassian.net"
            )
        return value


class ConfluenceSecrets(BaseModel):
    email: SecretStr = Field(
        title="Account email",
        description="Email address of the Atlassian account the API token belongs to.",
    )
    api_token: SecretStr = Field(
        title="API token",
        description=(
            "An API token of that account, created at id.atlassian.com under Security, "
            "API tokens. The account needs to view the spaces to import."
        ),
    )
    webhook_secret: SecretStr | None = Field(
        default=None,
        title="Webhook secret",
        description=(
            "A secret of your choice that the sender of the events signs them with or sends "
            "as a header. Needed only to receive changes in real time."
        ),
    )
