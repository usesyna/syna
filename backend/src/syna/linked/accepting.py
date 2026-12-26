"""This server as the other one: what it tells, which routes a link reaches, ending links.

A route is open to links only when it is named in :func:`open_routes`. Everything else
answers 403, whoever asks. Each route still decides what the person may read or change, as
for any token of theirs.
"""

import contextlib
import uuid

from fastapi import APIRouter, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import oauth as syna_oauth
from syna.auth import service as auth_service
from syna.auth.models import PersonalAccessToken, User
from syna.auth.principal import PrincipalDep, allow_links
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.instance import settings as instance_settings
from syna.linked import ABILITIES, OLDEST_PROTOCOL, PROTOCOL
from syna.oauth import LINK_SCOPE
from syna.oauth.models import OAuthAuthorization, OAuthGrant

router = APIRouter(prefix="/linked", tags=["linked servers"])


class LinkedHello(BaseModel):
    product: str = "syna"
    issuer: str = Field(description="The public address of this server.")
    protocol: int = PROTOCOL
    oldest_protocol: int = Field(
        default=OLDEST_PROTOCOL, description="The oldest version this server still speaks."
    )
    abilities: list[str] = Field(
        default=list(ABILITIES), description="What a linked server can do here."
    )


class LinkedMe(LinkedHello):
    name: str
    email: str
    read_only: bool


@router.get("/hello", responses=responses(404))
async def greet_linked_server(session: SessionDep) -> LinkedHello:
    """Public. What another Syna server reads before it sends a person here to link this one.
    404 `linked.not_accepting` while the instance does not accept links."""
    settings = await instance_settings.get_settings(session)
    if not settings.accept_links or not syna_oauth.available():
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "linked.not_accepting",
            "This server does not accept links from other servers",
        )
    return LinkedHello(issuer=syna_oauth.issuer())


@router.get("/me", responses=responses(403))
async def get_linked_account(principal: PrincipalDep, session: SessionDep) -> LinkedMe:
    """Whose link this is, for the server that holds it. Only with the token of a link."""
    if not principal.is_linked:
        raise ApiError(
            status.HTTP_403_FORBIDDEN, "linked.link_required", "Only a linked server asks this"
        )
    user = await session.get_one(User, principal.user_id)
    return LinkedMe(
        issuer=syna_oauth.issuer(),
        name=user.name,
        email=user.email,
        read_only=principal.read_only,
    )


def open_routes() -> None:
    """The routes another server reaches. Reading, but for the values of a row and which
    notifications were read. No conversations, no people, no settings, nothing that shares,
    deletes or creates."""
    from syna.databases import router as databases
    from syna.notifications import router as notifications
    from syna.pages import router as pages
    from syna.search import router as search
    from syna.storage import router as storage
    from syna.workspaces import projects
    from syna.workspaces import router as workspaces

    allow_links(
        get_linked_account,
        # browse
        workspaces.list_workspaces,
        projects.list_projects,
        workspaces.list_levels,
        pages.list_pages,
        pages.list_page_children,
        # pages, files
        pages.get_page,
        pages.get_page_content,
        pages.get_page_references,
        storage.download_attachment,
        # databases, edit_rows
        databases.get_database_detail,
        databases.query_database_by_get,
        databases.get_database_row,
        databases.update_database_row,
        # search, notifications
        search.search_memory,
        notifications.list_notification_centre,
        notifications.count_notifications,
        notifications.mark_centre_notifications_read,
        notifications.update_centre_notification,
    )


async def end_grants(session: AsyncSession, user_id: uuid.UUID | None = None) -> None:
    """End the links other servers hold here: those of a person, or all of them."""
    linked = OAuthGrant.scopes == [LINK_SCOPE]
    waiting = OAuthAuthorization.scopes == [LINK_SCOPE]
    query = (
        select(PersonalAccessToken.id, PersonalAccessToken.user_id)
        .join(OAuthGrant, OAuthGrant.token_id == PersonalAccessToken.id)
        .where(linked)
    )
    if user_id is not None:
        query = query.where(PersonalAccessToken.user_id == user_id)
        waiting &= OAuthAuthorization.user_id == user_id
    # Also what was approved and not collected yet.
    await session.execute(delete(OAuthAuthorization).where(waiting))
    for token_id, owner_id in (await session.execute(query.order_by(PersonalAccessToken.id))).all():
        with contextlib.suppress(ApiError):
            await auth_service.delete_access_token(session, owner_id, token_id)
