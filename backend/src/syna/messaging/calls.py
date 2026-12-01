"""Calls in a conversation, with the service the company already uses.

Syna carries no audio or video. Starting a call posts a message whose "Join" opens a
link of the workspace's own service in a new tab. The workspace setting ``calls`` says
how that link comes to exist:

* ``rooms``: the workspace's link template (``https://meet.jit.si/{room}``) filled with a
  fresh random room name, never derived from the conversation, its project or its people;
* ``personal``: the meeting link the person saved with their account (a Zoom personal
  room, a Google Meet link they keep), checked against ``call_link_hosts`` when the
  workspace lists hosts;
* ``both``: the person's own link when they saved one, a fresh room otherwise;
* ``google_meet``: a new Google Meet meeting of the person's connected Google account
  (``syna.google``), or their own link when they have not connected one. Only on an
  instance with a Google OAuth client: without one, calls are off (:func:`effective_mode`).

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
import uuid
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, google, limits
from syna.auth.models import User
from syna.errors import ApiError
from syna.google import accounts as google_accounts
from syna.google import meet
from syna.google.models import GoogleAccount
from syna.messaging import conversations, messages
from syna.messaging.access import ConversationAccess, require_access
from syna.messaging.conversations import ROW_LOCK
from syna.messaging.models import Message
from syna.permissions import Principal
from syna.ratelimit import RateLimiter
from syna.workspaces import settings as workspace_settings
from syna.workspaces.models import Workspace

CALL_EVENT = "call.started"
# The text of a call message, which is all that leaves the conversation of it.
CALL_TEXT = "started a call"
ROOM_PREFIX = "syna-"
PLACEHOLDER = "{room}"
TEMPLATE_MAX_LENGTH = 300
LINK_MAX_LENGTH = 1000
HOSTS_MAX = 20

Mode = Literal["off", "rooms", "personal", "both", "google_meet"]

by_person = RateLimiter(limit=limits.CALLS_PER_PERSON_PER_MINUTE, window=60.0)
by_conversation = RateLimiter(limit=limits.CALLS_PER_CONVERSATION_PER_MINUTE, window=60.0)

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


def check_google(settings: workspace_settings.WorkspaceSettings) -> None:
    """Google Meet calls need the instance's Google OAuth client (checked when chosen)."""
    if settings.calls == "google_meet" and not google.configured():
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "settings.google_not_configured",
            "Google Meet calls need Google sign-in, which is not set up on this server",
        )


def effective_mode(settings: workspace_settings.WorkspaceSettings) -> Mode:
    """How calls start now: Google Meet calls are off while the instance has no Google OAuth
    client, whatever the workspace saved."""
    if settings.calls == "google_meet" and not google.configured():
        return "off"
    return settings.calls


def template_host(settings: workspace_settings.WorkspaceSettings) -> str | None:
    if settings.calls not in ("rooms", "both") or not settings.call_link_template:
        return None
    return host_of(settings.call_link_template)


# --- A person's own link ------------------------------------------------------


async def saved_link(session: AsyncSession, user_id: uuid.UUID) -> str | None:
    return (await session.get_one(User, user_id)).meeting_link


async def save_link(
    session: AsyncSession, user_id: uuid.UUID, value: str, workspace: Workspace | None = None
) -> str:
    """Save the person's meeting link; with ``workspace``, where they are about to use it,
    check it against the hosts that workspace allows first."""
    link = normalize_link(value)
    if workspace is not None:
        _ensure_allowed(workspace_settings.get_settings(workspace), link)
    user = await session.get_one(User, user_id)
    user.meeting_link = link
    await session.flush()
    return link


async def clear_link(session: AsyncSession, user_id: uuid.UUID) -> None:
    (await session.get_one(User, user_id)).meeting_link = None
    await session.flush()


def _ensure_allowed(settings: workspace_settings.WorkspaceSettings, link: str) -> None:
    if not host_allowed(host_of(link), settings.call_link_hosts):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "call.host_not_allowed",
            "This workspace doesn't allow meeting links of this service",
            params={"host": host_of(link)},
        )


# --- Starting a call ----------------------------------------------------------


def _admit(limiter: RateLimiter, key: uuid.UUID) -> None:
    wait = limiter.hit(str(key))
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "call.rate_limited",
            "Too many calls started in a short time: try again in a moment",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )


async def start_call(
    session: AsyncSession,
    principal: Principal,
    access: ConversationAccess,
    thread_root_id: uuid.UUID | None,
) -> Message:
    """Post a call message as the caller, who can post in the conversation: the posting
    rules of a message apply (an archived conversation refuses, a public channel is
    joined). The caller holds their person lock (``syna.messaging.access.lock_person``)."""
    conversation = access.conversation
    workspace = await session.get_one(Workspace, conversation.workspace_id)
    settings = workspace_settings.get_settings(workspace)
    mode = effective_mode(settings)
    if mode == "off":
        raise ApiError(
            status.HTTP_409_CONFLICT, "call.off", "Calls are turned off in this workspace"
        )
    own = await saved_link(session, access.user_id)
    google_account = None
    if mode == "google_meet":
        google_account = await google_accounts.account_with(session, access.user_id, meet.SCOPE)
        if google_account is None and not own:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "call.google_required",
                "Connect your Google account, or save your meeting link, to start a call",
            )
    if google_account is not None:
        link = None
    elif mode in ("personal", "google_meet") or (mode == "both" and own):
        if not own:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "call.link_required",
                "Save your meeting link first: calls here use each person's own link",
            )
        _ensure_allowed(settings, own)
        link = own
    else:
        link = fill(settings.call_link_template or "", room_name())
    _admit(by_person, access.user_id)
    _admit(by_conversation, conversation.id)
    # Joining a public channel first, as a first post does (the membership, then the
    # conversation): taken the other way round, the two would wait for each other.
    joining = access.member is None
    access = await conversations.ensure_member(session, access, announce=False)
    # Access read again under the conversation's lock, before Google is asked for anything:
    # a removal from the channel either came first and is seen here, or waits for the call.
    await session.refresh(conversation, with_for_update=ROW_LOCK)
    access = await require_access(session, principal, conversation.id)
    await messages.admit_post(session, access, thread_root_id)
    if google_account is not None:
        # Only once the call and its message are admitted: each creates a meeting at Google.
        link = normalize_link(await _meet_link(google_account))
    host = host_of(link)
    message = await messages.post_message(
        session,
        access,
        body=CALL_TEXT,
        thread_root_id=thread_root_id,
        call={"url": link, "host": host},
        admitted=True,
    )
    if joining and access.member is not None:
        await conversations.publish_member_added(session, access.conversation, access.member)
    await events.emit(
        session,
        "conversation.start_call",
        workspace_id=conversation.workspace_id,
        target_type="conversation",
        target_id=conversation.id,
        metadata={"host": host},
    )
    return message


async def _meet_link(account: GoogleAccount) -> str:
    try:
        return await meet.create_meeting(await google_accounts.access_token(account))
    except google_accounts.GoogleError as failure:
        if failure.code in ("google.revoked", "google.meet_refused"):
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "call.google_reconnect",
                "Google no longer lets Syna create meetings for you: connect your account again",
            ) from None
        if failure.code == "google.meet_forbidden":
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "call.google_not_allowed",
                "Google does not allow your account to create meetings, or Google Meet is not "
                "enabled for this server: ask whoever runs your Google organisation or Syna",
            ) from None
        raise ApiError(
            status.HTTP_502_BAD_GATEWAY,
            "call.google_failed",
            "Google could not create the meeting: try again in a moment",
        ) from None
