"""Sharing a page with single people, and reading what was shared."""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.principal import SessionPrincipalDep, allow_guests, endpoints_of
from syna.db import SessionDep
from syna.errors import responses
from syna.grants import reading, service
from syna.grants.schemas import (
    GrantCandidate,
    GuestCommentWrite,
    GuestDiscussion,
    PageAccessList,
    PageGrantWrite,
    SharedPage,
    SharedPageRead,
    WorkspaceGrant,
)
from syna.pages import service as pages
from syna.pages.service import PageAccess
from syna.permissions import Role, WorkspaceAccess, require_workspace_role
from syna.sharing.router import (
    PUBLIC_HEADERS,
    public_snapshot,
    read_view,
    stream_public_attachment,
)
from syna.sites.schemas import SiteView

router = APIRouter(tags=["shared pages"])


async def _readable(
    page_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> PageAccess:
    return await pages.get_page(session, principal, page_id)


Readable = Annotated[PageAccess, Depends(_readable)]
AsAdmin = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.ADMIN))]


@router.get("/pages/{page_id}/access", responses=responses(404))
async def list_people_with_access(found: Readable, session: SessionDep) -> PageAccessList:
    """Everyone who can see the page and why, guests it was shared with included."""
    return await service.people_with_access(session, found)


@router.get("/pages/{page_id}/grant-candidates", responses=responses(404))
async def list_grant_candidates(found: Readable, session: SessionDep) -> list[GrantCandidate]:
    """The people the caller may share the page with, one by one: guests, and for a database
    the members who do not have its project. Empty when the caller may not share it."""
    return await service.candidates(session, found)


@router.put("/pages/{page_id}/grants/{user_id}", responses=responses(403, 404, 409, 422))
async def share_page_with_person(
    user_id: uuid.UUID, payload: PageGrantWrite, found: Readable, session: SessionDep
) -> PageAccessList:
    """Share the page with a person, to read or to read and comment, or change what they were
    given. They read this page only, with the pages inside it when `include_inside`."""
    await service.share(session, found, user_id, payload)
    await session.commit()
    found = await pages.get_page(session, found.principal, found.page.id)
    return await service.people_with_access(session, found)


@router.delete("/pages/{page_id}/grants/{user_id}", responses=responses(403, 404))
async def stop_sharing_page_with_person(
    user_id: uuid.UUID, found: Readable, session: SessionDep
) -> PageAccessList:
    """Take back what was shared with the person: they stop reading it at once."""
    await service.take_back(session, found, user_id)
    await session.commit()
    found = await pages.get_page(session, found.principal, found.page.id)
    return await service.people_with_access(session, found)


@router.get("/workspaces/{workspace_id}/page-grants")
async def list_workspace_page_grants(
    access: AsAdmin, principal: SessionPrincipalDep, session: SessionDep
) -> list[WorkspaceGrant]:
    """What was shared with single people, for the admins: only pages the caller can open."""
    return await service.workspace_grants(session, principal, access.workspace_id)


# --- Reading what was shared --------------------------------------------------
# A router of its own: these routes, and no other, are open to guests.

shared = APIRouter(prefix="/shared-pages")


async def _snapshot[T](session: AsyncSession, read: Callable[[], Awaitable[T]]) -> T:
    # The caller was read in a transaction of its own: what is shown is read in a new one.
    await session.commit()
    return await public_snapshot(session, read)


@shared.get("")
async def list_pages_shared_with_me(
    principal: SessionPrincipalDep, session: SessionDep
) -> list[SharedPage]:
    """The pages and databases shared with the caller, one by one."""
    return await service.shared_with_me(session, principal)


@shared.get("/{grant_id}", responses=responses(404))
async def read_shared_page(
    grant_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep, response: Response
) -> SharedPageRead:
    """What was shared, with nothing beyond it."""
    response.headers["Cache-Control"] = PUBLIC_HEADERS["Cache-Control"]
    return await _snapshot(session, lambda: reading.read(session, principal, grant_id, None))


@shared.get("/{grant_id}/pages/{page_id}", responses=responses(404))
async def read_page_inside_shared_page(
    grant_id: uuid.UUID,
    page_id: uuid.UUID,
    principal: SessionPrincipalDep,
    session: SessionDep,
    response: Response,
) -> SharedPageRead:
    """A page inside the one that was shared, or a row of the database."""
    response.headers["Cache-Control"] = PUBLIC_HEADERS["Cache-Control"]
    return await _snapshot(session, lambda: reading.read(session, principal, grant_id, page_id))


@shared.get("/{grant_id}/pages/{page_id}/views/{view_id}", responses=responses(404))
async def read_shared_database_view(
    grant_id: uuid.UUID,
    page_id: uuid.UUID,
    view_id: uuid.UUID,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> SiteView:
    """Another view of a database that was shared."""

    async def read() -> SiteView | None:
        _, opened, wanted = await reading.open_grant(session, principal, grant_id, page_id)
        return await read_view(session, opened, wanted, view_id)

    shown = await _snapshot(session, read)
    if shown is None:
        raise service.not_found()
    return shown


@shared.get(
    "/{grant_id}/pages/{page_id}/attachments/{attachment_id}",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/octet-stream": {}}}, **responses(404)},
)
async def download_shared_attachment(
    grant_id: uuid.UUID,
    page_id: uuid.UUID,
    attachment_id: uuid.UUID,
    principal: SessionPrincipalDep,
    session: SessionDep,
    request: Request,
) -> StreamingResponse:
    """A file shown in a page that was shared."""
    found = await _snapshot(
        session, lambda: reading.attachment(session, principal, grant_id, page_id, attachment_id)
    )
    return await stream_public_attachment(found, service.not_found, request.headers.get("range"))


@shared.get("/{grant_id}/pages/{page_id}/discussions", responses=responses(404))
async def list_shared_page_discussions(
    grant_id: uuid.UUID, page_id: uuid.UUID, principal: SessionPrincipalDep, session: SessionDep
) -> list[GuestDiscussion]:
    """The discussions the caller opened on the page. Those of the team are not listed."""
    return await reading.discussions(session, principal, grant_id, page_id)


@shared.post(
    "/{grant_id}/pages/{page_id}/discussions",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404),
)
async def comment_on_shared_page(
    grant_id: uuid.UUID,
    page_id: uuid.UUID,
    payload: GuestCommentWrite,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> list[GuestDiscussion]:
    """Open a discussion on the page, which everyone who reads it in the workspace sees."""
    await reading.comment(session, principal, grant_id, page_id, payload.text)
    await session.commit()
    return await reading.discussions(session, principal, grant_id, page_id)


@shared.post(
    "/{grant_id}/pages/{page_id}/discussions/{thread_id}/replies",
    status_code=status.HTTP_201_CREATED,
    responses=responses(404),
)
async def reply_on_shared_page(
    grant_id: uuid.UUID,
    page_id: uuid.UUID,
    thread_id: uuid.UUID,
    payload: GuestCommentWrite,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> list[GuestDiscussion]:
    """Answer in a discussion the caller opened."""
    await reading.comment(session, principal, grant_id, page_id, payload.text, thread_id=thread_id)
    await session.commit()
    return await reading.discussions(session, principal, grant_id, page_id)


allow_guests(*endpoints_of(shared))
router.include_router(shared)
