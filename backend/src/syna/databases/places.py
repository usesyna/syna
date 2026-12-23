"""Finding where a place is, for the place properties of databases and their maps.

An address is looked up only when a person or an agent asks, one at a time, by the
service of ``SYNA_GEOCODER_URL``: OpenStreetMap's Nominatim unless the instance runs its
own. Only the text searched leaves the instance, and not when the database is above the
external processing ceiling of its workspace.
"""

import asyncio
import time
from collections import OrderedDict
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from syna import net
from syna.config import get_settings
from syna.databases.access import DatabaseAccess
from syna.errors import ApiError
from syna.ratelimit import RateLimiter
from syna.workspaces.models import Workspace
from syna.workspaces.settings import get_settings as workspace_settings

MAX_RESULTS = 5
_CACHED = 500
# The public service answers one request a second to an instance.
_SPACING = 1.1

throttle = RateLimiter(40, 60)
transport: httpx.AsyncBaseTransport | None = None
_cache: OrderedDict[tuple[str, str], list["Found"]] = OrderedDict()
_turn = asyncio.Lock()
_last = 0.0


@dataclass(frozen=True, slots=True)
class Found:
    name: str
    lat: float
    lng: float


def _failed() -> ApiError:
    return ApiError(502, "place.search_failed", "The address service did not answer.")


async def _ask(url: str, text: str, language: str) -> list[Found]:
    global _last
    # The operator chose this address: it may be on their own network.
    allow = net.Allowlist.parse([urlsplit(url).hostname or ""])
    options = {"transport": transport} if transport is not None else {}
    client = (
        httpx.AsyncClient(timeout=10, **options)
        if options
        else net.guarded_client(allow, timeout=10)
    )
    async with client, _turn:
        await asyncio.sleep(max(0.0, _last + _SPACING - time.monotonic()) if not options else 0)
        try:
            answer = await client.get(
                url,
                params={"q": text, "format": "jsonv2", "limit": MAX_RESULTS},
                headers={"User-Agent": "Syna (self-hosted)", "Accept-Language": language},
            )
            answer.raise_for_status()
            entries = answer.json()
        except (httpx.HTTPError, ValueError) as error:
            raise _failed() from error
        finally:
            _last = time.monotonic()
    found = []
    for entry in entries if isinstance(entries, list) else []:
        try:
            lat, lng = float(entry["lat"]), float(entry["lon"])
            name = " ".join(str(entry["display_name"]).split())[:300]
        except (KeyError, TypeError, ValueError):
            continue
        if name and -90 <= lat <= 90 and -180 <= lng <= 180:
            found.append(Found(name, lat, lng))
    return found


async def search(
    session: AsyncSession,
    database: DatabaseAccess,
    text: str,
    language: str = "en",
    *,
    release: bool = True,
) -> list[Found]:
    """``release`` ends the transaction first: none waits for the service."""
    url = get_settings().geocoder_url.strip()
    if not url:
        raise ApiError(409, "place.search_off", "Looking up addresses is off on this instance.")
    workspace = await session.get(Workspace, database.page.workspace_id)
    ceiling = workspace_settings(workspace).external_processing_max_rank
    if ceiling is not None and database.page.level_rank > ceiling:
        raise ApiError(
            403, "place.ceiling", "This database is above the external processing ceiling."
        )
    key = (language, text.casefold())
    if (known := _cache.get(key)) is not None:
        _cache.move_to_end(key)
        return known
    if (wait := throttle.hit(str(database.principal.user_id))) is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many searches: wait a moment",
            headers={"Retry-After": str(wait)},
        )
    if release:
        await session.commit()
    found = await _ask(url, text, language)
    _cache[key] = found
    if len(_cache) > _CACHED:
        _cache.popitem(last=False)
    return found
