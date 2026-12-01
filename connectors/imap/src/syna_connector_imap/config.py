"""Public mailbox settings and the separately stored sign-in secret."""

import ipaddress
import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field, SecretStr, StringConstraints, field_validator

Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r"^[^\x00-\x1f\x7f]+$")
]


class ImapConfig(BaseModel):
    host: Name = Field(description="Hostname or IP address of the IMAP server.")
    security: Literal["ssl", "starttls", "none"] = Field(
        default="ssl",
        description="Use TLS on connect, require STARTTLS, or explicitly use plain IMAP.",
    )
    port: int = Field(
        default=993,
        ge=1,
        le=65535,
        description="Server port, usually 993 for SSL or 143 for STARTTLS.",
    )
    username: Name = Field(description="Login name supplied by the mailbox provider.")
    mailbox_label: str = Field(default="", description="Optional display label for this mailbox.")
    folders: list[Name] = Field(
        default_factory=lambda: ["INBOX"], min_length=1, description="Mail folders to import."
    )
    max_age_days: int | None = Field(
        default=None,
        ge=1,
        le=365000,
        description="Limit the first listing to mail received in the last N days.",
    )

    @field_validator("host")
    @classmethod
    def _hostname(cls, host: str) -> str:
        host = host.lower().removesuffix(".")
        try:
            return str(ipaddress.ip_address(host))
        except ValueError:
            pass
        if len(host) > 253 or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        ):
            raise ValueError("enter a hostname or IP address without a port or scheme")
        return host

    @field_validator("folders")
    @classmethod
    def _folders(cls, names: list[str]) -> list[str]:
        return list(
            dict.fromkeys("INBOX" if name.casefold() == "inbox" else name for name in names)
        )

    @property
    def mailbox(self) -> str:
        return f"{self.username}@{self.host}"


class ImapSecrets(BaseModel):
    password: SecretStr = Field(description="Mailbox password or provider-issued app password.")

    @field_validator("password")
    @classmethod
    def _login_secret(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value() or any(c in value.get_secret_value() for c in "\r\n\0"):
            raise ValueError("enter a non-empty, single-line password")
        return value
