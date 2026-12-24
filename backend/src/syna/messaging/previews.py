"""Link previews: the title, description and site name of the pages a message links to.

Links to Syna itself (``SYNA_PUBLIC_BASE_URL``) are never fetched. Those that
name a page, a database, a whiteboard, a memory or a conversation (a path
ending in ``/pages/<id>``, ``/whiteboards/<id>``, ``/memories/<id>`` or
``/memory/<id>``, ``/conversations/<id>`` or ``/channels/<id>``) become
references of the message (``mentions``), which every reader resolves with
their own access like ``[[page:<id>]]``.

Other links get a preview, at most :data:`MAX_PREVIEWS` per message, from a
background job that runs after the message is posted or edited:

* only ``https`` addresses on public networks, through ``syna.net``; every
  redirect (at most :data:`MAX_REDIRECTS`) is checked like the first address;
* :data:`FETCH_TIMEOUT` seconds and :data:`MAX_BYTES` for the whole fetch, an
  HTML answer only, uncompressed (a compressed answer gives no preview) and in
  a text charset (another gives no preview);
* only the title, the description and the site name are read (``og:``,
  ``twitter:`` and plain ``<title>`` / ``description``), as plain text cut to
  :data:`TITLE_LENGTH`, :data:`DESCRIPTION_LENGTH` and :data:`SITE_LENGTH`.
  A message shows no image; the card of a link in a page (:func:`card_of`) holds a small
  picture of its own, read once here, so that readers never call the other site.

Results are cached per address for :data:`CACHE_LIFETIME` across the instance,
failures included, without anything about who posted the link. The message
gets ``link_previews`` and clients receive ``message.updated``. The author can
remove a preview (``DELETE /messages/{id}/previews?url=...``); an edit does
not bring it back.

Workspace settings: ``link_previews`` (default on) switches previews off;
``integration_link_previews`` (default off) lets messages of bots and
integrations get previews: otherwise an integration could make the server
fetch any address it likes. The assistant's answers never get one.
"""

import asyncio
import base64
import codecs
import contextlib
import hashlib
import io
import re
import unicodedata
import uuid
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import status
from PIL import Image
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, jobs, net, weblinks
from syna.config import get_settings
from syna.db import SessionLocal
from syna.errors import ApiError
from syna.messaging.integration_models import LinkPreviewCache
from syna.messaging.models import AuthorKind, Conversation, Message
from syna.workspaces.models import Workspace
from syna.workspaces.settings import get_settings as workspace_settings

FETCH_TASK = "messaging.fetch_link_previews"
MAX_PREVIEWS = 3
MAX_REDIRECTS = 3
FETCH_TIMEOUT = 5.0
MAX_BYTES = 512 * 1024
CACHE_LIFETIME = timedelta(days=1)
TITLE_LENGTH = 200
DESCRIPTION_LENGTH = 300
SITE_LENGTH = 100
# The picture of a card: what is read, and what is kept of it.
PICTURE_MAX_BYTES = 4 * 1024 * 1024
PICTURE_MAX_PIXELS = 25_000_000
PICTURE_SIZE = (480, 320)
PICTURE_KEPT_BYTES = 48 * 1024
_PICTURES = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP", "image/gif": "GIF"}
MAX_URL_LENGTH = 2048

_URL = re.compile(r"https?://[^\s<>()\[\]\"'`]+", re.IGNORECASE)
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_INTERNAL = re.compile(
    rf"/(pages|whiteboards|memories|memory|conversations|channels)/({_UUID})/?$", re.IGNORECASE
)
_INTERNAL_TYPES = {
    "pages": "page",
    "whiteboards": "whiteboard",
    "memories": "memory",
    "memory": "memory",
    "conversations": "channel",
    "channels": "channel",
}


# --- Links of a body --------------------------------------------------------


def _links(body: str) -> list[str]:
    """The addresses in a body, each once, in order, without trailing punctuation."""
    found: dict[str, None] = {}
    for match in _URL.finditer(body):
        url = match.group(0).rstrip(".,;:!?*_~")
        if len(url) <= MAX_URL_LENGTH:
            found[url] = None
    return list(found)


def _is_internal(url: str) -> bool:
    base = urlsplit(get_settings().public_base_url)
    parts = urlsplit(url)
    return (parts.hostname or "").lower() == (base.hostname or "").lower() and (
        parts.port or None
    ) == (base.port or None)


# The kinds of ``syna.weblinks.reference`` as references of a message.
_LINKED = {
    "conversation": "channel",
    "page": "page",
    "memory": "memory",
    "whiteboard": "whiteboard",
}


def internal_references(body: str) -> list[dict[str, Any]]:
    """Links to Syna's own pages, whiteboards, memories and conversations, as message
    references."""
    references = []
    for url in _links(body):
        if linked := internal_reference(url):
            references.append(linked)
    return references


def internal_reference(url: str) -> dict[str, Any] | None:
    if not url.startswith("/") and not _is_internal(url):
        return None
    parts = urlsplit(url)
    if parts.netloc and not _is_internal(url):
        return None
    if linked := weblinks.reference(parts.path):
        return {"type": _LINKED[linked[0]], "id": str(linked[1])}
    if match := _INTERNAL.search(parts.path):
        return {"type": _INTERNAL_TYPES[match.group(1).lower()], "id": match.group(2).lower()}
    return None


def external_links(body: str) -> list[str]:
    """The links of a body that may get a preview, at most :data:`MAX_PREVIEWS`."""
    links = [url for url in _links(body) if not _is_internal(url)]
    return [url for url in links if urlsplit(url).scheme.lower() == "https"][:MAX_PREVIEWS]


# --- Reading a page ---------------------------------------------------------


def _clean(value: str | None, length: int) -> str | None:
    """Plain text on one line: no control or format characters, no markup."""
    if not value:
        return None
    text = "".join(" " if unicodedata.category(char)[0] in "CZ" else char for char in value)
    text = re.sub(r"<[^>]*>", "", " ".join(text.split()))
    text = " ".join(text.split())
    if not text:
        return None
    return text if len(text) <= length else text[: length - 1].rstrip() + "…"


class _Head(HTMLParser):
    """Collects ``<title>`` and the meta tags of a document head."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title = ""
        self._in_title = False
        self.done = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            values = {key.lower(): value or "" for key, value in attrs}
            key = (values.get("property") or values.get("name") or "").lower()
            if key and "content" in values:
                self.meta.setdefault(key, values["content"])
        elif tag == "body":
            self.done = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "head":
            self.done = True

    def handle_data(self, data: str) -> None:
        if self._in_title and len(self.title) < 4 * TITLE_LENGTH:
            self.title += data


def read_preview(html: str) -> dict[str, str | None]:
    head = _Head()
    # Malformed markup gives what was read so far.
    with contextlib.suppress(Exception):
        head.feed(html)
    meta = head.meta
    return {
        "title": _clean(
            meta.get("og:title") or meta.get("twitter:title") or head.title, TITLE_LENGTH
        ),
        "description": _clean(
            meta.get("og:description")
            or meta.get("twitter:description")
            or meta.get("description"),
            DESCRIPTION_LENGTH,
        ),
        "site_name": _clean(meta.get("og:site_name"), SITE_LENGTH),
    }


def client() -> httpx.AsyncClient:
    """The client of every fetch: public addresses only (replaced in tests)."""
    return net.guarded_client(net.Allowlist(), timeout=httpx.Timeout(FETCH_TIMEOUT))


async def _fetch(
    url: str, kinds: tuple[str, ...], limit: int
) -> tuple[str, bytes, httpx.Response] | None:
    """The address reached, the first ``limit`` bytes and the answer for a file of one of these
    types, following checked redirects; None when there is none to read."""
    async with client() as http:
        for _ in range(MAX_REDIRECTS + 1):
            net.check_url(url, allow=net.Allowlist())
            async with http.stream(
                "GET",
                url,
                headers={
                    "User-Agent": "Syna-LinkPreview/1",
                    "Accept": ", ".join(kinds),
                    # What is read is what is held: never a body that expands in memory.
                    "Accept-Encoding": "identity",
                },
            ) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        return None
                    url = urljoin(url, location)
                    if urlsplit(url).scheme.lower() != "https":
                        return None
                    continue
                if response.status_code != 200:
                    return None
                kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
                if kind not in kinds:
                    return None
                encoding = response.headers.get("content-encoding", "identity").strip().lower()
                if encoding not in ("", "identity"):
                    return None
                body = bytearray()
                async for chunk in response.aiter_raw():
                    body.extend(chunk)
                    if len(body) >= limit:
                        break
                return url, bytes(body[:limit]), response
    return None


async def _fetch_html(url: str) -> tuple[str, str] | None:
    """The HTML at ``url`` and the address it was found at."""
    found = await _fetch(url, ("text/html", "application/xhtml+xml"), MAX_BYTES)
    if found is None:
        return None
    address, body, response = found
    charset = _text_charset(response.charset_encoding)
    return (address, body.decode(charset, "replace")) if charset is not None else None


def _text_charset(name: str | None) -> str | None:
    """The charset a page declares if it is a known text encoding, UTF-8 when it declares
    none, otherwise None (``hex`` or ``base64`` are codecs, not charsets)."""
    if name is None:
        return "utf-8"
    try:
        info = codecs.lookup(name)
    except LookupError:
        return None
    return info.name if info._is_text_encoding else None


_UNREADABLE = (
    TimeoutError,
    net.BlockedDestination,
    httpx.HTTPError,
    OSError,
    ValueError,
    LookupError,
)


async def fetch(url: str) -> dict[str, str | None] | None:
    """The preview of a page, or None when nothing could be read."""
    try:
        page = await asyncio.wait_for(_fetch_html(url), FETCH_TIMEOUT)
    except _UNREADABLE:
        return None
    if page is None:
        return None
    found = read_preview(page[1])
    return found if found["title"] or found["description"] else None


def _small(data: bytes) -> str | None:
    """A picture reduced to the size of a card, as a ``data:`` address."""
    try:
        with Image.open(io.BytesIO(data), formats=list(_PICTURES.values())) as image:
            if image.width * image.height > PICTURE_MAX_PIXELS:
                return None
            image.thumbnail(PICTURE_SIZE)
            kept = image.convert("RGBA" if image.has_transparency_data else "RGB")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    output = io.BytesIO()
    kept.save(output, "WEBP", quality=72)
    if output.tell() > PICTURE_KEPT_BYTES:
        return None
    return "data:image/webp;base64," + base64.b64encode(output.getvalue()).decode()


async def _picture(html: str, base: str) -> str | None:
    head = _Head()
    with contextlib.suppress(Exception):
        head.feed(html)
    named = head.meta.get("og:image") or head.meta.get("twitter:image")
    if not named:
        return None
    url = urljoin(base, named.strip())
    if len(url) > MAX_URL_LENGTH or urlsplit(url).scheme.lower() != "https" or _is_internal(url):
        return None
    found = await asyncio.wait_for(_fetch(url, tuple(_PICTURES), PICTURE_MAX_BYTES), FETCH_TIMEOUT)
    return await asyncio.to_thread(_small, found[1]) if found is not None else None


def _url_hash(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


async def _cached_or_fetched(url: str) -> dict[str, str | None] | None:
    async with SessionLocal() as session:
        cached = await session.scalar(
            select(LinkPreviewCache).where(
                LinkPreviewCache.url_hash == _url_hash(url),
                LinkPreviewCache.fetched_at > datetime.now(UTC) - CACHE_LIFETIME,
            )
        )
    if cached is not None:
        if not cached.ok:
            return None
        return {
            "title": cached.title,
            "description": cached.description,
            "site_name": cached.site_name,
        }
    found = await fetch(url)
    values = {
        "url_hash": _url_hash(url),
        "url": url,
        "ok": found is not None,
        "title": (found or {}).get("title"),
        "description": (found or {}).get("description"),
        "site_name": (found or {}).get("site_name"),
        "fetched_at": datetime.now(UTC),
    }
    async with SessionLocal() as session:
        await session.execute(
            insert(LinkPreviewCache)
            .values(**values)
            .on_conflict_do_update(index_elements=["url_hash"], set_=values)
        )
        await session.commit()
    return found


async def card_of(url: str) -> dict[str, str | None] | None:
    """What the page at an address says of itself, with a small picture, for a card in a page;
    None when the address is not one to read or gave nothing."""
    if len(url) > MAX_URL_LENGTH or urlsplit(url).scheme.lower() != "https" or _is_internal(url):
        return None
    try:
        page = await asyncio.wait_for(_fetch_html(url), FETCH_TIMEOUT)
    except _UNREADABLE:
        return None
    if page is None:
        return None
    address, html = page
    found = read_preview(html)
    if not found["title"] and not found["description"]:
        return None
    # A picture that cannot be read leaves the card without one.
    picture = None
    with contextlib.suppress(*_UNREADABLE):
        picture = await _picture(html, address)
    return {**found, "image": picture}


# --- Messages ---------------------------------------------------------------


async def _wanted(session: AsyncSession, message: Message) -> bool:
    """Whether the workspace lets this message get previews."""
    conversation = await session.get_one(Conversation, message.conversation_id)
    workspace = await session.get_one(Workspace, conversation.workspace_id)
    settings = workspace_settings(workspace)
    if not settings.link_previews:
        return False
    if message.author_kind is AuthorKind.ASSISTANT:
        # Its answers are cleaned of links; were one left, the server would not fetch it.
        return False
    if message.author_kind in (AuthorKind.BOT, AuthorKind.INTEGRATION):
        return settings.integration_link_previews
    return True


async def _on_message(session: AsyncSession, event: events.Event) -> None:
    """Enqueue the previews of a message that was posted or edited with links."""
    message = await session.get(Message, uuid.UUID(str(event.target_id)))
    if message is None or message.deleted_at is not None:
        return
    links = external_links(message.body)
    if not links and not message.link_previews:
        return
    if links and not await _wanted(session, message):
        return
    await jobs.enqueue(
        session,
        FETCH_TASK,
        idempotency_key=f"link-previews:{message.id}",
        message_id=message.id,
    )


events.subscribe(_on_message, actions=("message.create", "message.update"))


async def refresh(message_id: uuid.UUID) -> None:
    """Fetch what is missing and store the previews of the links the message has now."""
    async with SessionLocal() as session:
        message = await session.get(Message, message_id)
        if message is None or message.deleted_at is not None:
            return
        links = external_links(message.body)
        wanted = await _wanted(session, message) if links else False
    found = {}
    if wanted:
        for url in links:
            found[url] = await _cached_or_fetched(url)
    async with SessionLocal() as session:
        message = await session.get(Message, message_id, with_for_update={"key_share": True})
        if message is None or message.deleted_at is not None:
            return
        # The body may have changed while fetching: keep to what it links to now.
        current = external_links(message.body)
        removed = {entry["url"] for entry in message.link_previews if entry.get("removed")} & set(
            current
        )
        previews: list[dict[str, Any]] = []
        for url in current:
            if url in removed:
                previews.append({"url": url, "removed": True})
            elif found.get(url):
                previews.append({"url": url, **found[url]})
        if previews == message.link_previews:
            return
        message.link_previews = previews
        await session.flush()
        conversation = await session.get_one(Conversation, message.conversation_id)
        from syna.messaging.messages import publish_updated

        await publish_updated(session, conversation, message)
        await session.commit()


async def remove(session: AsyncSession, message: Message, author_id: uuid.UUID, url: str) -> None:
    """The author removes the preview of a link; an edit does not bring it back.

    The message is locked and read again first, as an edit does (``messages``): a
    deletion committed meanwhile is seen."""
    from syna.messaging.conversations import ROW_LOCK

    await session.refresh(message, with_for_update=ROW_LOCK)
    if message.deleted_at is not None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "message.not_found", "Message not found")
    if message.author_id != author_id:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "message.not_author",
            "Only its author can remove a preview",
        )
    if not any(entry["url"] == url and not entry.get("removed") for entry in message.link_previews):
        raise ApiError(status.HTTP_404_NOT_FOUND, "message.preview_not_found", "Preview not found")
    message.link_previews = [
        {"url": entry["url"], "removed": True} if entry["url"] == url else entry
        for entry in message.link_previews
    ]
    await session.flush()


@jobs.task(FETCH_TASK)
async def fetch_link_previews(*, message_id: str) -> None:
    await refresh(uuid.UUID(message_id))


@jobs.periodic("messaging.prune_link_previews", cron="17 3 * * *")
async def prune_link_previews() -> None:
    async with SessionLocal() as session:
        await session.execute(
            LinkPreviewCache.__table__.delete().where(
                LinkPreviewCache.fetched_at < datetime.now(UTC) - CACHE_LIFETIME
            )
        )
        await session.commit()
