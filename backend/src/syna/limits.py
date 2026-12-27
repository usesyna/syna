"""A ceiling on the size of request bodies, applied before anything reads them.

Parsing a multipart form spools its files to disk before an endpoint runs,
before authentication too, so an endpoint cannot bound an upload on its own.
:class:`BodySizeLimitMiddleware` refuses a larger body with 413 as it arrives:
at once when ``Content-Length`` announces it, and as soon as the bytes received
pass the limit when it is sent in chunks. Routes that take files or large
documents get their own limit (``main.BODY_LIMITS``: uploads, imports,
whiteboard scenes), quick capture a smaller one (1 MB), every other request
``SYNA_REQUEST_MAX_MB``. The reverse
proxy should apply the same ceiling (see "Lifecycle and storage" in
website/docs/reference/architecture.md).
"""

import re
from collections.abc import Callable, Iterable

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from syna.config import get_settings

MB = 1024 * 1024

# Scheduled messages waiting to be sent, per person.
MAX_SCHEDULED_MESSAGES_PER_PERSON = 100
# The sidebar layout of a person in a workspace: entries in each list, and the
# whole layout as JSON.
SIDEBAR_LIST_MAX = 500
SIDEBAR_LAYOUT_MAX_BYTES = 128 * 1024
# The favourites of a person in a workspace.
FAVOURITES_MAX = 100
# A custom emoji: the bytes of its image, and its width and height in pixels.
EMOJI_MAX_BYTES = 128 * 1024
EMOJI_MAX_PIXELS = 128
# Custom emoji one person may add per minute (the ceiling per workspace is a setting,
# ``SYNA_CUSTOM_EMOJI_MAX_PER_WORKSPACE``).
EMOJI_UPLOADS_PER_MINUTE = 30
# A GIF of the library of a workspace (``syna.messaging.gifs``): its bytes, its width and
# height in pixels, the pixels of all its frames, how many a workspace keeps and how many one
# person adds per minute.
GIF_MAX_BYTES = 8 * 1024 * 1024
GIF_MAX_PIXELS = 1200
GIF_MAX_DECODED_PIXELS = 200_000_000
GIFS_PER_WORKSPACE = 300
GIF_UPLOADS_PER_MINUTE = 20
# A profile photo (``syna.avatars``): the bytes of its image, its width and height in
# pixels, and the photos one person sets per minute.
AVATAR_MAX_BYTES = 512 * 1024
AVATAR_MAX_PIXELS = 1024
AVATAR_UPLOADS_PER_MINUTE = 10
# Room for the multipart envelope and the form fields around an uploaded file.
MULTIPART_ENVELOPE = 64 * 1024
# Distinct targets of the cards of a whiteboard resolved in one read of its cards
# (``GET /whiteboards/{id}/cards``); the ones beyond are left out and the answer says so.
WHITEBOARD_CARDS_RESOLVED = 500
# The body of a request to the incoming webhook of a channel (``syna.messaging.hooks``).
INCOMING_WEBHOOK_MAX_BYTES = 256 * 1024
# Quick capture (``syna.capture``): captures one person adds in an hour, and the pages
# being read for them at a time.
CAPTURES_PER_HOUR_PER_PERSON = 200
CAPTURE_PENDING_FETCHES_PER_PERSON = 20
# The files of one capture, as those of a message.
CAPTURE_FILES = 10
# Together, in megabytes; one file within the upload limit always passes. The proxy
# (``docker/Caddyfile``) and the app say the same.
CAPTURE_TOTAL_MB = 100
# Times one person has the text of files read again in an hour, and that of one file: reading a
# scan can take minutes, and the server reads one at a time (``syna.files.service``).
FILE_RETRIES_PER_HOUR_PER_PERSON = 60
FILE_RETRIES_PER_HOUR_PER_FILE = 5
# Questions the assistant answers in the conversations of one workspace per day (UTC), on top
# of the limits per person and per conversation (``syna.messaging.assistant``).
ASSISTANT_ANSWERS_PER_DAY = 500
# Dry runs of automation rules (``syna.automations.engine.dry_run``), counted apart from
# real runs: per workspace a minute, per saved rule and per person trying unsaved rules
# an hour. Over any of them the dry run is refused with 429 ``automation_rule.rate_limited``.
AUTOMATION_PREVIEWS_PER_WORKSPACE_PER_MINUTE = 30
AUTOMATION_PREVIEWS_PER_RULE_PER_HOUR = 60
AUTOMATION_PREVIEWS_PER_CALLER_PER_HOUR = 60
# Summaries of what they missed in conversations one person asks for per hour
# (``syna.messaging.catch_up``).
CATCH_UPS_PER_PERSON_PER_HOUR = 60
# Messages one person has translated or rewritten by the model per hour
# (``syna.messaging.language``).
MESSAGE_TEXTS_PER_PERSON_PER_HOUR = 200
# Synced blocks one person makes, changes, restores and unsyncs per minute, together
# (``syna.synced_blocks``).
SYNCED_BLOCK_CHANGES_PER_MINUTE = 60
# Calls one person starts, and calls started in one conversation, per minute
# (``syna.messaging.calls``).
CALLS_PER_PERSON_PER_MINUTE = 5
CALLS_PER_CONVERSATION_PER_MINUTE = 10
# Changes of status, away and pause of notifications one person makes per minute, together
# (``syna.messaging.presence``): each one is announced to everyone who sees the person.
STATUS_CHANGES_PER_MINUTE = 20
# Times one person's cursor is announced on the cells of tables per minute, over all their
# screens (``syna.databases.cell_presence``). A client says at most one a second.
CELL_MOVES_PER_MINUTE = 120
# Rows a live event about new rows of a database names (``database_rows.created``); a
# larger batch is announced as ``database_rows.changed``, to load the view again.
DATABASE_ROWS_EVENT_MAX = 500
# Entries of a review inbox counted for its badge (``GET /memory/review/count``); past
# it the count stops, so counting stays cheap and a badge shows "999+".
REVIEW_COUNT_MAX = 1000
# Passkeys one person may have (``syna.auth.passkeys``), and sign-ins with a passkey one
# address may start per minute: each one stores a challenge for five minutes.
MAX_PASSKEYS_PER_PERSON = 20
PASSKEY_SIGN_IN_STARTS_PER_MINUTE = 30


class BodyTooLarge(HTTPException):
    """Raised while the body is read; FastAPI lets ``HTTPException`` through body parsing."""

    def __init__(self, limit_mb: int) -> None:
        super().__init__(413, f"The request body is larger than the limit of {limit_mb} MB")
        self.limit_mb = limit_mb


class BodySizeLimitMiddleware:
    def __init__(
        self, app: ASGIApp, *, route_limits: Iterable[tuple[str, Callable[[], int]]]
    ) -> None:
        """``route_limits``: path patterns with the limit of their body in bytes, read
        at each request so that a change of the settings applies."""
        self.app = app
        self.route_limits = [(re.compile(path), limit) for path, limit in route_limits]

    def _limit(self, path: str) -> tuple[int, int]:
        """The limit of a path in bytes, and in megabytes for the message."""
        for pattern, limit in self.route_limits:
            if pattern.fullmatch(path):
                limit_bytes = limit()
                return limit_bytes, limit_bytes // MB
        settings = get_settings()
        return settings.request_max_mb * MB, settings.request_max_mb

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit, limit_mb = self._limit(scope["path"])
        headers = dict(scope["headers"])
        length = headers.get(b"content-length", b"")
        if length.isdigit() and int(length) > limit:
            await self._refuse(scope, receive, send, limit_mb)
            return

        received = 0
        started = False

        async def counted_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise BodyTooLarge(limit_mb)
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted_receive, tracked_send)
        except BodyTooLarge:
            if started:
                raise
            await self._refuse(scope, receive, send, limit_mb)

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send, limit_mb: int) -> None:
        error = BodyTooLarge(limit_mb)
        response = JSONResponse(
            {"detail": error.detail, "code": "request.too_large", "params": {"limit_mb": limit_mb}},
            status_code=error.status_code,
            headers={"Connection": "close"},
        )
        await response(scope, receive, send)


# --- The realtime event stream (``syna.realtime``) --------------------------

# Streams one person may hold open on one API process (tabs, devices), and all the
# streams of the process. Over the first the stream closes with 4429, over the
# second with 1013 (try again later).
STREAM_CONNECTIONS_PER_PERSON = 20
STREAM_CONNECTIONS_PER_PROCESS = 10_000
# Frames a client may send over a window of seconds: per stream and per person over
# all their streams. Over either the stream that sent it closes with 4429.
STREAM_FRAMES_WINDOW = 10.0
STREAM_FRAMES_PER_CONNECTION = 100
STREAM_FRAMES_PER_PERSON = 300
# Seconds between two presence changes stored for one stream: the changes asked
# for meanwhile collapse into the last one.
STREAM_PRESENCE_INTERVAL = 1.0
