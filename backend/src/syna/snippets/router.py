import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.permissions import Role, WorkspaceAccess, require_workspace_role
from syna.snippets import service
from syna.snippets.service import SnippetCreate, SnippetIn, SnippetOut

router = APIRouter(tags=["snippets"])

AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]


@router.get("/workspaces/{workspace_id}/snippets")
async def list_snippets(
    principal: PrincipalDep, access: AsMember, session: SessionDep
) -> list[SnippetOut]:
    """The caller's own snippets, then those of the workspace, each by name. A token limited
    to projects reaches only those of the workspace."""
    return await service.list_snippets(session, principal, access)


@router.post(
    "/workspaces/{workspace_id}/snippets",
    status_code=status.HTTP_201_CREATED,
    responses=responses(403, 409, 422),
)
async def create_snippet(
    payload: SnippetCreate, principal: PrincipalDep, access: AsMember, session: SessionDep
) -> SnippetOut:
    """Keep a text to insert again. One of the workspace is kept by its admins."""
    snippet = await service.create(session, principal, access, payload)
    await session.commit()
    return service.out(access, snippet)


@router.put(
    "/workspaces/{workspace_id}/snippets/{snippet_id}", responses=responses(403, 404, 409, 422)
)
async def update_snippet(
    snippet_id: uuid.UUID,
    payload: SnippetIn,
    principal: PrincipalDep,
    access: AsMember,
    session: SessionDep,
) -> SnippetOut:
    """Change the name and the text. What was inserted already stays as it is."""
    snippet = await service.get(session, principal, access, snippet_id)
    await service.update(session, snippet, payload)
    await session.commit()
    return service.out(access, snippet)


@router.delete(
    "/workspaces/{workspace_id}/snippets/{snippet_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404),
)
async def delete_snippet(
    snippet_id: uuid.UUID, principal: PrincipalDep, access: AsMember, session: SessionDep
) -> None:
    await service.remove(session, await service.get(session, principal, access, snippet_id))
    await session.commit()
