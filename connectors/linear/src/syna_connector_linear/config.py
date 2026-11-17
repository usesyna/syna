"""Settings and credentials of a Linear connection."""

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, SecretStr


def _team_key(value: str) -> str:
    value = value.strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9]*", value):
        raise ValueError("must be a team key such as ENG")
    return value


TeamKey = Annotated[str, AfterValidator(_team_key)]


class LinearConfig(BaseModel):
    teams: list[TeamKey] = Field(
        default_factory=list,
        title="Teams",
        description="Keys of the teams to import, for example ENG (the prefix of its issues).",
        examples=[["ENG"]],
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
            "What to do with the issues of private teams, and with their comments. 'skip' "
            "leaves them out. 'import' brings them in and Syna stores them at its highest "
            "confidentiality level, so only people allowed to see that level can read them."
        ),
    )

    @property
    def import_restricted(self) -> bool:
        return self.restricted_content == "import"


class LinearSecrets(BaseModel):
    api_key: SecretStr = Field(
        title="API key",
        description=(
            "A personal API key, created in Linear under Settings, Account, Security & access. "
            "It reads what its owner can read, so use an account that is a member of the teams "
            "to import."
        ),
    )
    webhook_secret: SecretStr | None = Field(
        default=None,
        title="Webhook secret",
        description=(
            "The signing secret Linear shows when the webhook is created. "
            "Needed only to receive changes in real time."
        ),
    )
