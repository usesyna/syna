"""Reading and keeping snippets. ``access`` always comes from ``syna.permissions``."""

import uuid
from typing import Annotated, Literal

from fastapi import status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.errors import ApiError, raise_on_unique
from syna.permissions import Principal, Role, WorkspaceAccess
from syna.snippets.models import Snippet
from syna.workspaces import hold

MAX_BODY = 10_000
# Of the workspace, and of each person in it.
MAX_SNIPPETS = 200

Scope = Literal["personal", "workspace"]
SnippetName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
SnippetBody = Annotated[str, Field(max_length=MAX_BODY, description="The text, in Markdown.")]


class SnippetIn(BaseModel):
    name: SnippetName
    body: SnippetBody


class SnippetCreate(SnippetIn):
    scope: Scope = Field(
        default="personal",
        description="`personal`: only you read it. `workspace`: every member reads it; only "
        "its admins add one.",
    )


class SnippetOut(BaseModel):
    id: uuid.UUID
    scope: Scope
    name: str
    body: str
    can_edit: bool


def out(access: WorkspaceAccess, snippet: Snippet) -> SnippetOut:
    personal = snippet.owner_id is not None
    return SnippetOut(
        id=snippet.id,
        scope="personal" if personal else "workspace",
        name=snippet.name,
        body=snippet.body,
        can_edit=personal or access.role.at_least(Role.ADMIN),
    )


def _reaches_personal(principal: Principal) -> bool:
    """A person's own snippets are of no project: a token limited to some never reaches them."""
    return principal.project_ids is None


def _readable(principal: Principal, access: WorkspaceAccess):
    owner = Snippet.owner_id.is_(None)
    if _reaches_personal(principal):
        owner = or_(owner, Snippet.owner_id == access.user_id)
    return Snippet.workspace_id == access.workspace_id, owner


async def list_snippets(
    session: AsyncSession, principal: Principal, access: WorkspaceAccess
) -> list[SnippetOut]:
    """The person's own, then those of the workspace, each by name."""
    rows = await session.scalars(
        select(Snippet)
        .where(*_readable(principal, access))
        .order_by(Snippet.owner_id.is_(None), func.lower(Snippet.name), Snippet.id)
    )
    return [out(access, snippet) for snippet in rows]


def _name_taken() -> ApiError:
    return ApiError(status.HTTP_409_CONFLICT, "snippet.name_taken", "Another snippet has this name")


UNIQUE_NAMES = {
    "uq_snippets_workspace_name": _name_taken,
    "uq_snippets_owner_name": _name_taken,
}


def _body(body: str) -> str:
    body = body.replace("\r\n", "\n").strip("\n")
    if not body.strip():
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "snippet.empty", "A snippet needs some text"
        )
    return body


async def get(
    session: AsyncSession, principal: Principal, access: WorkspaceAccess, snippet_id: uuid.UUID
) -> Snippet:
    """One the person may change. Someone else's personal one does not exist for them."""
    snippet = await session.scalar(
        select(Snippet)
        .where(Snippet.id == snippet_id, *_readable(principal, access))
        .with_for_update()
    )
    if snippet is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "snippet.not_found", "Snippet not found")
    if snippet.owner_id is None:
        permissions.ensure_role(access, Role.ADMIN)
    return snippet


async def _emit(session: AsyncSession, snippet: Snippet, action: str) -> None:
    """Those of the workspace are in its audit log; a person's own are nobody else's matter."""
    if snippet.owner_id is None:
        await events.emit(
            session,
            f"snippet.{action}",
            workspace_id=snippet.workspace_id,
            target_type="snippet",
            target_id=snippet.id,
            metadata={"name": snippet.name},
        )


async def create(
    session: AsyncSession, principal: Principal, access: WorkspaceAccess, payload: SnippetCreate
) -> Snippet:
    owner_id = access.user_id if payload.scope == "personal" else None
    if owner_id is None:
        permissions.ensure_role(access, Role.ADMIN)
    elif not _reaches_personal(principal):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "permission.token_limited",
            "A token limited to projects cannot keep personal snippets",
        )
    # Those added at the same time count one after the other.
    key = f"snippets:{access.workspace_id}:{owner_id or 'workspace'}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    kept = await session.scalar(
        select(func.count()).where(
            Snippet.workspace_id == access.workspace_id,
            Snippet.owner_id.is_(None) if owner_id is None else Snippet.owner_id == owner_id,
        )
    )
    if (kept or 0) >= MAX_SNIPPETS:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "snippet.too_many",
            f"There can be at most {MAX_SNIPPETS} snippets",
            params={"max": MAX_SNIPPETS},
        )
    snippet = Snippet(
        workspace_id=access.workspace_id,
        owner_id=owner_id,
        name=payload.name,
        body=_body(payload.body),
    )
    session.add(snippet)
    with raise_on_unique(UNIQUE_NAMES):
        await session.flush()
    await _emit(session, snippet, "create")
    return snippet


async def update(session: AsyncSession, snippet: Snippet, payload: SnippetIn) -> None:
    snippet.name = payload.name
    snippet.body = _body(payload.body)
    with raise_on_unique(UNIQUE_NAMES):
        await session.flush()
    await _emit(session, snippet, "update")


async def remove(session: AsyncSession, snippet: Snippet) -> None:
    await hold.ensure_not_held(session, snippet.workspace_id)
    await session.delete(snippet)
    await session.flush()
    await _emit(session, snippet, "delete")
