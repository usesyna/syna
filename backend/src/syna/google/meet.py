"""Google Meet meetings created for a person, through the Meet REST API (``spaces.create``).

The meeting belongs to the person's Google account, under the rules of their Google
organisation (who may join without asking, for instance). Syna sends nothing about the
conversation: the request body is empty and only the link comes back.
"""

from typing import Any
from urllib.parse import urlsplit

import httpx

from syna import net
from syna.google import oauth

SCOPE = "https://www.googleapis.com/auth/meetings.space.created"
SPACES_URL = "https://meet.googleapis.com/v2/spaces"
HOST = "meet.google.com"
# Why Google refuses a request (``google.rpc.ErrorInfo``) when consenting again can fix it:
# the access lacks the scope, or is not one Google accepts any more.
RECONNECT_REASONS = frozenset(
    {
        "ACCESS_TOKEN_SCOPE_INSUFFICIENT",
        "ACCESS_TOKEN_EXPIRED",
        "ACCESS_TOKEN_TYPE_UNSUPPORTED",
        "CREDENTIALS_MISSING",
    }
)


def _reasons(body: Any) -> set[str]:
    """The reasons in Google's structured error, if any."""
    error = body.get("error") if isinstance(body, dict) else None
    details = error.get("details") if isinstance(error, dict) else None
    return {
        detail["reason"]
        for detail in details or ()
        if isinstance(detail, dict)
        and str(detail.get("@type", "")).endswith("google.rpc.ErrorInfo")
        and isinstance(detail.get("reason"), str)
    }


async def create_meeting(access_token: str) -> str:
    """A new meeting of the person's account; its https link."""
    try:
        async with oauth.client() as http:
            response = await http.post(
                SPACES_URL, json={}, headers={"Authorization": f"Bearer {access_token}"}
            )
            try:
                body = response.json()
            except ValueError:
                body = None
    except (httpx.HTTPError, net.BlockedDestination):
        raise oauth.GoogleError(
            "google.unreachable", "Google did not answer as expected: try again later"
        ) from None
    if response.status_code == 401 or (
        response.status_code == 403 and _reasons(body) & RECONNECT_REASONS
    ):
        raise oauth.GoogleError(
            "google.meet_refused",
            "Google refused to create a meeting for this account: connect it again",
        )
    if response.status_code == 403:
        # The Meet API is off for the instance's Google project, or the person's Google
        # organisation does not allow it: connecting again changes nothing.
        raise oauth.GoogleError(
            "google.meet_forbidden", "Google does not allow this account to create meetings"
        )
    if response.status_code != 200:
        body = None
    uri = body.get("meetingUri") if isinstance(body, dict) else None
    if not isinstance(uri, str):
        raise oauth.GoogleError(
            "google.unreachable", "Google did not answer as expected: try again later"
        )
    parts = urlsplit(uri)
    if parts.scheme != "https" or parts.hostname != HOST:
        raise oauth.GoogleError("google.unreachable", "Google answered with an unexpected link")
    return uri
