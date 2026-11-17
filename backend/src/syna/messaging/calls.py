"""Calls in a conversation, with the service the company already uses.

Syna carries no audio or video. Starting a call posts a message whose "Join" opens a
link of the workspace's own service in a new tab. The workspace setting ``calls`` says
how that link comes to exist:

* ``rooms``: the workspace's link template (``https://meet.jit.si/{room}``) filled with a
  fresh random room name, never derived from the conversation, its project or its people;
* ``personal``: the meeting link the person saved with their account (a Zoom personal
  room, a Google Meet link they keep), checked against ``call_link_hosts`` when the
  workspace lists hosts;
* ``both``: the person's own link when they saved one, a fresh room otherwise.

The link is data of the message (``Message.system_event``: ``{"event": "call.started",
"url", "host"}``), shown to the readers of the conversation and nobody else. The text of
the message is a fixed sentence, so whatever copies conversation text elsewhere (the
memory mirror, search, e-mails, push notifications) carries "started a call" and never
the link: a link is an invitation. The server never requests the link either (the text
has no link to preview). The audit log keeps who started a call where, and the host.
"""

import base64
import re
import secrets
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from fastapi import status

from syna.errors import ApiError
from syna.ratelimit import RateLimiter
from syna.workspaces import settings as workspace_settings

CALL_EVENT = "call.started"
# The text of a call message, which is all that leaves the conversation of it.
CALL_TEXT = "started a call"
ROOM_PREFIX = "syna-"
PLACEHOLDER = "{room}"
TEMPLATE_MAX_LENGTH = 300
LINK_MAX_LENGTH = 1000
HOSTS_MAX = 20

Mode = Literal["off", "rooms", "personal", "both"]

# Calls one person starts, and calls started in one conversation, per minute.
by_person = RateLimiter(limit=5, window=60.0)
by_conversation = RateLimiter(limit=10, window=60.0)

_HOST = re.compile(
    r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$"
)
# Whitespace and control characters never belong in a link.
_UNSAFE = re.compile(r"[\s\x00-\x1f\x7f<>\"'`\\]")


# --- Links ------------------------------------------------------------------


def room_name() -> str:
    """A fresh room: 128 random bits, lowercase (some services ignore case in rooms)."""
    random = base64.b32encode(secrets.token_bytes(16)).decode().rstrip("=").lower()
    return ROOM_PREFIX + random


def normalize_host(value: str) -> str:
    return value.strip().lower().rstrip(".")


def valid_host(host: str) -> bool:
    return bool(_HOST.match(host))


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def host_allowed(host: str, allowed: list[str]) -> bool:
    """A host is allowed when the list is empty, names it, or names a domain above it
    (``zoom.us`` allows ``us02web.zoom.us``)."""
    return not allowed or any(host == entry or host.endswith("." + entry) for entry in allowed)


def template_problem(template: str) -> str | None:
    """What is wrong with a link template, or None: ``too_long``, ``unsafe``, ``not_https``,
    ``host``, ``room`` (``{room}`` not exactly once in the path or the query) or
    ``placeholder`` (anything else between braces)."""
    if len(template) > TEMPLATE_MAX_LENGTH:
        return "too_long"
    if _UNSAFE.search(template):
        return "unsafe"
    try:
        parts = urlsplit(template)
    except ValueError:
        return "host"
    if parts.scheme.lower() != "https":
        return "not_https"
    if "@" in parts.netloc or PLACEHOLDER in parts.netloc or not parts.hostname:
        return "host"
    if not valid_host(parts.hostname):
        return "host"
    try:
        parts.port  # noqa: B018 - raises on a port that is not a number
    except ValueError:
        return "host"
    if template.count(PLACEHOLDER) != 1 or PLACEHOLDER not in parts.path + "?" + parts.query:
        return "room"
    if "{" in template.replace(PLACEHOLDER, "") or "}" in template.replace(PLACEHOLDER, ""):
        return "placeholder"
    return None


def fill(template: str, room: str) -> str:
    return template.replace(PLACEHOLDER, room)


def normalize_link(value: str) -> str:
    """A person's meeting link, made safe to store and to open: https only, without
    credentials. Raises :class:`ApiError` ``call.link_invalid`` with the reason."""
    link = value.strip()
    if "://" not in link:
        # "meet.google.com/abc-defg-hij" as copied from some services.
        link = "https://" + link
    if len(link) > LINK_MAX_LENGTH:
        raise _invalid_link("too_long")
    if _UNSAFE.search(link):
        raise _invalid_link("malformed")
    try:
        parts = urlsplit(link)
        port = parts.port
    except ValueError:
        raise _invalid_link("malformed") from None
    if parts.scheme.lower() != "https":
        raise _invalid_link("not_https")
    host = (parts.hostname or "").lower()
    if not valid_host(host):
        raise _invalid_link("malformed")
    # Credentials in a link would travel with every copy of it.
    netloc = host if port is None else f"{host}:{port}"
    return urlunsplit(("https", netloc, parts.path, parts.query, parts.fragment))


def _invalid_link(reason: str) -> ApiError:
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "call.link_invalid",
        "This meeting link can't be used: paste the https link of your meeting",
        params={"reason": reason},
    )


def _host_not_allowed(host: str) -> ApiError:
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "call.host_not_allowed",
        "This workspace doesn't allow meeting links of this service",
        params={"host": host},
    )


# --- The workspace setting ----------------------------------------------------


def check_settings(settings: workspace_settings.WorkspaceSettings) -> None:
    """Refuse calls settings that cannot work: a template that is not one, a host that
    is not one, rooms without a template."""
    template = settings.call_link_template
    if template:
        problem = template_problem(template)
        if problem:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "settings.call_template_invalid",
                "The link template must be an https address with {room} once in its path or query",
                params={"reason": problem},
            )
    if settings.calls in ("rooms", "both") and not template:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "settings.call_template_required",
            "Rooms on a server need a link template",
        )
    for host in settings.call_link_hosts:
        if not valid_host(host):
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "settings.call_host_invalid",
                "Each allowed host is a name such as zoom.us",
                params={"host": host},
            )


def template_host(settings: workspace_settings.WorkspaceSettings) -> str | None:
    if settings.calls not in ("rooms", "both") or not settings.call_link_template:
        return None
    return host_of(settings.call_link_template)
