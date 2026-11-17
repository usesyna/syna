"""Settings and credentials of a Slack connection."""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator

#: Slack ids are capital letters and digits; the digit keeps a typed name from passing as one.
CHANNEL_ID = re.compile(r"[CG](?=[A-Z0-9]*\d)[A-Z0-9]{6,}")


class SlackConfig(BaseModel):
    channels: list[str] = Field(
        default_factory=list,
        title="Channels",
        description=(
            "The channels to import, chosen from the list the bot can see. The bot must be "
            "a member of each of them. Direct messages are never imported."
        ),
        examples=[["C0123456789"]],
    )
    restricted_content: Literal["skip", "import"] = Field(
        default="skip",
        title="Private channels",
        description=(
            "What to do with private channels. 'skip' leaves them out. 'import' brings them in "
            "and Syna stores them at its highest confidentiality level, so only people allowed "
            "to see that level can read them."
        ),
    )
    start_date: date | None = Field(
        default=None,
        title="Import from",
        description=(
            "Import only conversations from this date on. Leave empty to import the whole "
            "history of each channel."
        ),
    )

    @property
    def import_restricted(self) -> bool:
        return self.restricted_content == "import"

    @field_validator("channels")
    @classmethod
    def _channel_ids(cls, values: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(value.strip().upper() for value in values))
        for value in cleaned:
            if not CHANNEL_ID.fullmatch(value):
                raise ValueError(
                    f"{value!r} is not a channel id such as C0123456789; "
                    "choose channels from the list instead of typing their names"
                )
        return cleaned


class SlackSecrets(BaseModel):
    bot_token: SecretStr = Field(
        title="Bot token",
        description=(
            "The Bot User OAuth Token of your Slack app, which starts with xoxb-. "
            "Find it under OAuth & Permissions."
        ),
    )
    signing_secret: SecretStr | None = Field(
        default=None,
        title="Signing secret",
        description=(
            "The Signing Secret of your Slack app, under Basic Information. "
            "Needed only to receive new messages in real time."
        ),
    )

    @field_validator("bot_token")
    @classmethod
    def _bot_token(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("xoxb-"):
            raise ValueError(
                "must be a bot token starting with xoxb- (not a user token xoxp- "
                "or an app token xapp-)"
            )
        return value
