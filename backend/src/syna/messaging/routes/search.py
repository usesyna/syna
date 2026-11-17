"""Search inside the messages of a workspace."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.messaging import search
from syna.messaging.schemas import MessageSearchPage
from syna.permissions import Role, WorkspaceAccess, require_workspace_role

router = APIRouter()


@router.get("/workspaces/{workspace_id}/messages/search")
async def search_messages(
    access: Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))],
    principal: PrincipalDep,
    session: SessionDep,
    q: Annotated[str, Query(min_length=1, max_length=200, description="Words to look for.")],
    conversation_id: uuid.UUID | None = None,
    author_id: uuid.UUID | None = None,
    after: Annotated[AwareDatetime | None, Query(description="Sent at or after.")] = None,
    before: Annotated[AwareDatetime | None, Query(description="Sent before.")] = None,
    has_attachment: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
) -> MessageSearchPage:
    """Full-text search of the messages the caller can read, newest first."""
    return await search.search_messages(
        session,
        principal,
        access.workspace_id,
        query=q,
        conversation_id=conversation_id,
        author_id=author_id,
        after=after,
        before=before,
        has_attachment=has_attachment,
        limit=limit,
        offset=offset,
    )
