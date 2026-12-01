"""Settings and credentials of a Google Calendar connection."""

from typing import Literal

from pydantic import Field, field_validator
from syna_connector_google_common import GoogleAuthConfig, GoogleAuthSecrets

#: The sign-in method that uses the Google account the owner of a personal connection
#: connected in Syna. Syna fills the OAuth credentials of that account before the connector
#: runs, so the connector itself never sees this value unless that account is missing.
ACCOUNT = "account"
PRIMARY = "primary"


class CalendarConfig(GoogleAuthConfig):
    auth: Literal["account", "oauth", "service_account"] = Field(
        default=ACCOUNT,
        title="Sign-in method",
        description=(
            "'account' uses the Google account you connected in your Syna profile, with "
            "access to your calendar: the simplest choice for a personal connection. "
            "'oauth' signs in through your own OAuth client and a refresh token. "
            "'service_account' signs in with the JSON key of a Google Cloud service account, "
            "which reads the calendars shared with it."
        ),
    )
    calendars: list[str] = Field(
        default_factory=lambda: [PRIMARY],
        title="Calendars",
        description=(
            "The calendars to import, by ID. 'primary' is the main calendar of the account. "
            "The ID of another calendar is in Google Calendar, under the settings of that "
            "calendar, Integrate calendar."
        ),
        examples=[["primary", "team@group.calendar.google.com"]],
    )
    past_days: int = Field(
        default=30,
        ge=0,
        le=365,
        title="Days in the past",
        description="Import the events that started up to this many days ago.",
    )
    future_days: int = Field(
        default=60,
        ge=1,
        le=365,
        title="Days ahead",
        description="Import the events that start up to this many days from now.",
    )
    prep_minutes: int = Field(
        default=30,
        ge=0,
        le=1440,
        title="Meeting prep",
        description=(
            "How many minutes before each meeting with other people Syna tells you its "
            "prep page is ready. 0 sends nothing; the prep page is always there."
        ),
    )

    @field_validator("calendars")
    @classmethod
    def _clean_calendars(cls, value: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(calendar.strip() for calendar in value if calendar.strip()))
        if not cleaned:
            raise ValueError("choose at least one calendar, such as 'primary'")
        return cleaned


class CalendarSecrets(GoogleAuthSecrets):
    """Only the sign-in secrets: the connector receives no webhooks."""
