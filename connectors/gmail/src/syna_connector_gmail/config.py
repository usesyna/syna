"""Settings and credentials of a Gmail connection."""

from typing import Self

from pydantic import Field, field_validator, model_validator
from syna_connector_google_common import GoogleAuthConfig, GoogleAuthSecrets

DEFAULT_LABEL = "syna"
_NEVER = {"spam", "trash"}


class GmailConfig(GoogleAuthConfig):
    labels: list[str] = Field(
        default_factory=lambda: [DEFAULT_LABEL],
        title="Labels",
        description=(
            "Import the conversations carrying at least one of these Gmail labels. By default "
            "only the label 'syna': create it in Gmail and apply it to what Syna should know."
        ),
        examples=[["syna", "Clients/Acme"]],
    )
    query: str = Field(
        default="",
        title="Search",
        description=(
            "A Gmail search, written as in the Gmail search box, for example "
            "'from:board@acme.example after:2026/01/01'. With labels, a conversation must "
            "match both. Leave the labels empty to use the search alone."
        ),
    )

    @field_validator("labels")
    @classmethod
    def _clean_labels(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for label in value:
            label = label.strip()
            if label.casefold() in _NEVER:
                raise ValueError("spam and trash are never imported")
            if label and label.casefold() not in {seen.casefold() for seen in cleaned}:
                cleaned.append(label)
        return cleaned

    @field_validator("query")
    @classmethod
    def _clean_query(cls, value: str) -> str:
        return " ".join(value.split())

    @model_validator(mode="after")
    def _something_to_import(self) -> Self:
        if not self.labels and not self.query:
            raise ValueError(
                "choose at least one label or a search, so that the whole mailbox is never "
                "imported by accident"
            )
        return self


class GmailSecrets(GoogleAuthSecrets):
    """Only the sign-in secrets: the connector receives no webhooks."""
