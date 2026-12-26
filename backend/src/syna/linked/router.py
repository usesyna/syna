"""The servers a person linked: adding and removing them, and what can be asked of them.

Every route needs a browser session, and every one about a server needs it to be the
caller's own. There is no route that takes a path of the other server: what each one asks is
written in it.
"""

import asyncio
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from functools import partial
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import RedirectResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from syna import oauth as syna_oauth
from syna.auth.principal import OptionalPrincipalDep, Principal, SessionPrincipalDep
from syna.auth.sso import app_url
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.icons import StandardIcon
from syna.instance import settings as instance_settings
from syna.linked import accepting, client, schemas, service
from syna.linked.client import LinkFailure
from syna.linked.document import safe_document
from syna.linked.files import LinkedFileResponse
from syna.linked.limits import Slots
from syna.linked.models import LinkedServer
from syna.linked.schemas import read, reading
from syna.linked.service import Link, ask, ensure_offered, failure
from syna.pages.models import DOCUMENT_KINDS
from syna.ratelimit import RateLimiter

SETTINGS_PATH = "/settings/you/servers"

# What one person may ask of their linked servers: in a minute, and at the same time.
requests = RateLimiter(limit=300, window=60.0)
starts = RateLimiter(limit=10, window=600.0)
per_link = Slots(12)
# More than one link takes: a server that hangs leaves room for the others.
per_person = Slots(48)
# A page with many pictures asks for all of them together: they wait their turn this long.
WAIT_FOR_A_SLOT = 8.0


class _LinkRoute(APIRoute):
    """Answers what went wrong with the other server like any other error."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                response = await handler(request)
            except LinkFailure as failed:
                raise failure(failed.reason) from None
            if "cache-control" not in response.headers:
                response.headers["Cache-Control"] = "private, no-store"
            return response

        return handle


router = APIRouter()
router.include_router(accepting.router)
servers = APIRouter(prefix="/linked-servers", tags=["linked servers"], route_class=_LinkRoute)
ERRORS = responses(403, 404, 409, 422, 429, 502)


def _too_many(wait: int) -> ApiError:
    return ApiError(
        status.HTTP_429_TOO_MANY_REQUESTS,
        "linked.too_many",
        "Too many requests to linked servers",
        params={"retry_after": wait},
        headers={"Retry-After": str(wait)},
    )


async def _link(
    server_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> AsyncIterator[Link]:
    """The caller's own link to that server, within what one person may ask at once."""
    user_id = principal.user_id
    if (wait := requests.hit(str(user_id))) is not None:
        raise _too_many(wait)
    # No connection to the database is held while waiting.
    await session.commit()
    async with AsyncExitStack() as slots:
        try:
            async with asyncio.timeout(WAIT_FOR_A_SLOT):
                await slots.enter_async_context(per_link.one((user_id, server_id)))
                await slots.enter_async_context(per_person.one(user_id))
        except TimeoutError:
            raise _too_many(1) from None
        yield await service.open_link(session, user_id, server_id)


LinkDep = Annotated[Link, Depends(_link)]


# --- The links ----------------------------------------------------------------


async def _out(session: SessionDep, server: LinkedServer) -> schemas.LinkedServerOut:
    settings = await instance_settings.get_settings(session)
    allowed = service.permitted(settings, server.origin)
    return schemas.LinkedServerOut(
        id=server.id,
        origin=server.origin,
        host=server.origin.split("://", 1)[1],
        name=server.name,
        icon=server.icon,
        account_name=server.account_name,
        account_email=server.account_email,
        read_only=server.read_only,
        abilities=server.abilities,
        state="not_allowed" if not allowed else "ended" if server.ended_at else "linked",
        linked_at=server.created_at,
    )


@servers.get("")
async def list_linked_servers(
    principal: SessionPrincipalDep, session: SessionDep
) -> list[schemas.LinkedServerOut]:
    """The servers the caller linked, as last known: no other server is asked anything."""
    found = await service.list_servers(session, principal.user_id)
    return [await _out(session, server) for server in found]


def _session_id(principal: Principal) -> uuid.UUID:
    if principal.session_id is None:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "auth.session_required",
            "This endpoint requires a browser session",
        )
    return principal.session_id


@servers.post("", responses=ERRORS)
async def start_linking_server(
    payload: schemas.LinkedServerStart, principal: SessionPrincipalDep, session: SessionDep
) -> schemas.LinkedServerRedirect:
    """Start linking the server at `address`: the browser then goes to `url`, where the
    person signs in and approves on the other server.

    It comes back to `/linked-servers/callback`, which lands on the settings with
    `linked=<id>` or `link_error=<reason>`. Each start is used once, for ten minutes, by the
    browser session it was made in. Linking a server again renews its link."""
    session_id = _session_id(principal)
    if (wait := starts.hit(str(principal.user_id))) is not None:
        raise _too_many(wait)
    url = await service.begin(session, principal.user_id, session_id, payload.address)
    await session.commit()
    return schemas.LinkedServerRedirect(url=url)


def _back(**params: str) -> RedirectResponse:
    return RedirectResponse(
        f"{app_url(SETTINGS_PATH)}?{urlencode(params)}",
        status_code=status.HTTP_302_FOUND,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@servers.get("/callback", response_class=RedirectResponse, status_code=status.HTTP_302_FOUND)
async def complete_linking_server(
    principal: OptionalPrincipalDep,
    session: SessionDep,
    code: Annotated[str | None, Query(max_length=1000)] = None,
    state: Annotated[str | None, Query(max_length=1000)] = None,
    iss: Annotated[str | None, Query(max_length=1000)] = None,
    error: Annotated[str | None, Query(max_length=1000)] = None,
) -> RedirectResponse:
    """Where the other server sends the browser back."""
    if principal is None or principal.session_id is None:
        return _back(link_error="expired")
    attempt = await service.take_attempt(session, state, principal.user_id, principal.session_id)
    # Used once, however it ends.
    await session.commit()
    # RFC 9207: the answer must come from the server this attempt was sent to.
    if attempt is None or iss != attempt.origin:
        return _back(link_error="expired")
    if error or not code:
        return _back(link_error="denied")
    try:
        server = await service.complete(
            session, principal.user_id, principal.session_id, attempt, code
        )
    except LinkFailure as failed:
        return _back(link_error=failed.reason)
    except ApiError as refused:
        await session.rollback()
        return _back(link_error=refused.code.removeprefix("linked."))
    return _back(linked=str(server.id))


class LinkedServerChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    icon: StandardIcon | None = None


@servers.patch("/{server_id}", responses=responses(404))
async def update_linked_server(
    server_id: uuid.UUID,
    payload: LinkedServerChange,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> schemas.LinkedServerOut:
    """Change the name and the icon the caller gave it. Nothing is told to the other server."""
    server = await service.own_server(session, principal.user_id, server_id, lock=True)
    changes = payload.model_dump(exclude_unset=True)
    if name := " ".join((changes.get("name") or "").split()):
        server.name = name
    if "icon" in changes:
        server.icon = changes["icon"]
    await session.commit()
    return await _out(session, server)


@servers.delete("/{server_id}", responses=responses(404))
async def unlink_server(
    server_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> schemas.LinkedServerUnlinked:
    """Forget the link here, at once, and end it on the other server."""
    server = await service.own_server(session, principal.user_id, server_id, lock=True)
    revocation = await service.unlink(session, server)
    await session.commit()
    return schemas.LinkedServerUnlinked(told=revocation is None or await service.settle(revocation))


# --- What can be asked --------------------------------------------------------


@servers.post("/{server_id}/check", responses=ERRORS)
async def check_linked_server(
    link: LinkDep, principal: SessionPrincipalDep, session: SessionDep
) -> schemas.LinkedServerOut:
    """Ask the server whether it is there, and what it offers now."""
    server = await service.check(session, principal.user_id, link)
    await session.commit()
    return await _out(session, server)


def _nothing(_: Any) -> None:
    """What is made of an answer nobody reads."""


@servers.get("/{server_id}/workspaces", responses=ERRORS)
async def list_linked_workspaces(link: LinkDep) -> list[schemas.LinkedWorkspace]:
    return await ask(
        link, "browse", "GET", "/api/v1/workspaces", reading(list[schemas.LinkedWorkspace])
    )


@servers.get("/{server_id}/workspaces/{workspace_id}", responses=ERRORS)
async def get_linked_workspace(
    link: LinkDep, workspace_id: uuid.UUID
) -> schemas.LinkedWorkspaceDetail:
    """The projects of a workspace the person sees there, and its levels."""
    base = f"/api/v1/workspaces/{workspace_id}"
    projects, levels = await _together(
        ask(link, "browse", "GET", f"{base}/projects", reading(list[schemas.LinkedProject])),
        ask(link, "browse", "GET", f"{base}/levels", reading(list[schemas.LinkedLevel])),
    )
    return schemas.LinkedWorkspaceDetail(
        projects=[project for project in projects if not project.archived], levels=levels
    )


async def _together(*calls: Any) -> list[Any]:
    """The answers of some calls made at once; the first that fails stops the others."""
    tasks = [asyncio.ensure_future(call) for call in calls]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@servers.get("/{server_id}/projects/{project_id}/pages", responses=ERRORS)
async def list_linked_pages(link: LinkDep, project_id: uuid.UUID) -> list[schemas.LinkedNode]:
    return await ask(
        link, "browse", "GET", f"/api/v1/projects/{project_id}/pages",
        reading(list[schemas.LinkedNode]),
    )  # fmt: skip


def _children(body: Any) -> list[schemas.LinkedNode]:
    """The pages under a page: whiteboards nested in it open on their own server."""
    pages = [
        node
        for node in body if not (isinstance(node, dict) and node.get("node") == "whiteboard")
    ] if isinstance(body, list) else body  # fmt: skip
    return read(list[schemas.LinkedNode], pages)


@servers.get("/{server_id}/pages/{page_id}/children", responses=ERRORS)
async def list_linked_page_children(link: LinkDep, page_id: uuid.UUID) -> list[schemas.LinkedNode]:
    return await ask(link, "browse", "GET", f"/api/v1/pages/{page_id}/children", _children)


@servers.get("/{server_id}/pages/{page_id}", responses=ERRORS)
async def get_linked_page(link: LinkDep, page_id: uuid.UUID) -> schemas.LinkedPage:
    """A page to read, made safe to show here. It is changed on its own server."""
    base = f"/api/v1/pages/{page_id}"
    info = await ask(link, "pages", "GET", base, reading(schemas.LinkedPageInfo))
    document, children, mentions = None, [], {}

    def content(body: Any) -> dict[str, Any] | None:
        return safe_document(body.get("content") if isinstance(body, dict) else None, link.id)

    if info.kind in DOCUMENT_KINDS:
        document, children, references = await _together(
            ask(link, "pages", "GET", f"{base}/content", content, limit=client.MAX_PAGE_BYTES),
            ask(link, "browse", "GET", f"{base}/children", _children),
            ask(link, "pages", "GET", f"{base}/references", reading(_References)),
        )
        mentions = {
            mention.page_id: mention.title for mention in references.mentions if mention.title
        }
    return schemas.LinkedPage(
        **info.model_dump(), content=document, children=children, mentions=mentions
    )


class _Mention(BaseModel):
    page_id: uuid.UUID
    title: schemas.Name | None = None


class _References(BaseModel):
    mentions: list[_Mention] = []


@servers.get(
    "/{server_id}/files/{attachment_id}",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}, **ERRORS},
)
async def download_linked_file(link: LinkDep, attachment_id: uuid.UUID) -> Response:
    """A file of the linked server, passed on as it arrives and not kept."""
    ensure_offered(link, "files")
    return LinkedFileResponse(link, f"/api/v1/attachments/{attachment_id}/content")


@servers.get("/{server_id}/databases/{database_id}", responses=ERRORS)
async def get_linked_database(link: LinkDep, database_id: uuid.UUID) -> schemas.LinkedDatabase:
    read_only = link.read_only or "edit_rows" not in link.abilities
    return await ask(
        link, "databases", "GET", f"/api/v1/databases/{database_id}",
        partial(schemas.database_out, read_only=read_only),
    )  # fmt: skip


@servers.get("/{server_id}/databases/{database_id}/rows", responses=ERRORS)
async def list_linked_rows(
    link: LinkDep,
    database_id: uuid.UUID,
    view_id: uuid.UUID | None = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    cursor: Annotated[str | None, Query(max_length=4000)] = None,
) -> schemas.LinkedRows:
    """The rows of a database in the order and with the filter of a view."""
    query: dict[str, Any] = {"limit": 50}
    if view_id is not None:
        query["view_id"] = str(view_id)
    if search:
        query["search"] = search
    if cursor:
        query["cursor"] = cursor
    return await ask(
        link,
        "databases",
        "GET",
        f"/api/v1/databases/{database_id}/query",
        schemas.rows_out,
        params={"q": json.dumps(query)},
    )


@servers.get("/{server_id}/rows/{row_id}", responses=ERRORS)
async def get_linked_row(link: LinkDep, row_id: uuid.UUID) -> schemas.LinkedRow:
    return await ask(link, "databases", "GET", f"/api/v1/database-rows/{row_id}", schemas.row_out)


@servers.patch("/{server_id}/rows/{row_id}", responses=ERRORS)
async def update_linked_row(
    link: LinkDep, row_id: uuid.UUID, payload: schemas.LinkedRowUpdate
) -> schemas.LinkedRow:
    """Change values of a row on its server, as its person. 409 `linked.refused` when it
    changed since `base_version`: nothing is written over."""
    return await ask(
        link,
        "edit_rows",
        "PATCH",
        f"/api/v1/database-rows/{row_id}",
        schemas.row_out,
        body=payload.model_dump(mode="json", exclude_unset=True),
    )


@servers.get("/{server_id}/search", responses=ERRORS)
async def search_linked_server(
    link: LinkDep,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    cursor: Annotated[str | None, Query(max_length=4000)] = None,
) -> schemas.LinkedSearch:
    """Search inside that server alone. The words go to it."""
    params: dict[str, str | int | bool] = {"q": q, "limit": 20}
    if cursor:
        params["cursor"] = cursor
    return await ask(
        link, "search", "GET", "/api/v1/search", reading(schemas.LinkedSearch), params=params
    )


@servers.get("/{server_id}/notifications", responses=ERRORS)
async def list_linked_notifications(
    link: LinkDep, before: uuid.UUID | None = None
) -> schemas.LinkedNotifications:
    params: dict[str, str | int | bool] = {"limit": 30}
    if before is not None:
        params["before"] = str(before)
    return await ask(
        link, "notifications", "GET", "/api/v1/notifications",
        reading(schemas.LinkedNotifications), params=params,
    )  # fmt: skip


@servers.get("/{server_id}/notifications/count", responses=ERRORS)
async def count_linked_notifications(link: LinkDep) -> schemas.LinkedCount:
    return await ask(
        link, "notifications", "GET", "/api/v1/notifications/counts", reading(schemas.LinkedCount)
    )


@servers.post(
    "/{server_id}/notifications/read",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=ERRORS,
)
async def mark_linked_notifications_read(link: LinkDep, payload: schemas.LinkedReadUpdate) -> None:
    if payload.notification_id is not None:
        path = f"/api/v1/notifications/{payload.notification_id}"
        await ask(link, "notifications", "PATCH", path, _nothing, body={"read": True})
    else:
        await ask(link, "notifications", "POST", "/api/v1/notifications/read", _nothing, body={})


router.include_router(servers)
accepting.open_routes()


# --- Logs ---------------------------------------------------------------------

_CALLBACK_QUERY = re.compile(re.escape(syna_oauth.LINK_CALLBACK_PATH) + r"\?[^\s\"]*")


class RedactLinkCallback(logging.Filter):
    """Keeps the code and state the other server sends back out of the access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        hidden = syna_oauth.LINK_CALLBACK_PATH + "?<redacted>"
        if isinstance(record.args, tuple):
            record.args = tuple(
                _CALLBACK_QUERY.sub(hidden, arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        return True


logging.getLogger("uvicorn.access").addFilter(RedactLinkCallback())
