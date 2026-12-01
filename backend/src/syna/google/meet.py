"""Google Meet meetings created for a person, through the Meet REST API (``spaces.create``).

The meeting belongs to the person's Google account, under the rules of their Google
organisation (who may join without asking, for instance). Syna sends nothing about the
conversation: the request body is empty and only the link comes back.
"""

from urllib.parse import urlsplit

import httpx

from syna import net
from syna.google import oauth

SCOPE = "https://www.googleapis.com/auth/meetings.space.created"
SPACES_URL = "https://meet.googleapis.com/v2/spaces"
HOST = "meet.google.com"


async def create_meeting(access_token: str) -> str:
    """A new meeting of the person's account; its https link."""
    try:
        async with oauth.client() as http:
            response = await http.post(
                SPACES_URL, json={}, headers={"Authorization": f"Bearer {access_token}"}
            )
            body = response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError, net.BlockedDestination):
        raise oauth.GoogleError(
            "google.unreachable", "Google did not answer as expected: try again later"
        ) from None
    if response.status_code in (401, 403):
        raise oauth.GoogleError(
            "google.meet_refused",
            "Google refused to create a meeting for this account: connect it again",
        )
    uri = body.get("meetingUri") if isinstance(body, dict) else None
    if not isinstance(uri, str):
        raise oauth.GoogleError(
            "google.unreachable", "Google did not answer as expected: try again later"
        )
    parts = urlsplit(uri)
    if parts.scheme != "https" or parts.hostname != HOST:
        raise oauth.GoogleError("google.unreachable", "Google answered with an unexpected link")
    return uri
