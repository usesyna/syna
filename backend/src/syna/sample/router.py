"""Onboarding: offer, create and remove the sample workspace."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.models import User
from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.permissions import Principal, WorkspaceAccess, require_workspace_role
from syna.sample import service
from syna.sample.models import SampleState, SampleWorkspace
from syna.workspaces.models import Role

router = APIRouter(tags=["sample"])

AsOwner = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.OWNER))]


class SampleWorkspaceProgress(BaseModel):
    workspace_id: uuid.UUID
    state: SampleState = Field(
        description=(
            "`creating` while the content is added (a few seconds), `ready`, or `failed`: "
            "then remove it and create it again."
        )
    )
    steps_done: int
    steps_total: int


class SampleWorkspaceStatus(BaseModel):
    sample: SampleWorkspaceProgress | None = Field(
        description="The sample workspace the caller created, while it exists."
    )
    offered: bool = Field(
        description=(
            "Whether the caller can create a sample workspace now: they have none and may "
            "create workspaces on this instance."
        )
    )


class SampleWorkspaceCreate(BaseModel):
    language: Literal["en", "it"] | None = Field(
        default=None,
        description="Language of the sample content. Null: the caller's language, else English.",
    )


def _progress(sample: SampleWorkspace) -> SampleWorkspaceProgress:
    return SampleWorkspaceProgress(
        workspace_id=sample.workspace_id,
        state=sample.state,
        steps_done=sample.steps_done,
        steps_total=sample.steps_total,
    )


async def _can_create(session: AsyncSession, principal: Principal) -> bool:
    try:
        await permissions.ensure_can_create_workspace(session, principal)
    except HTTPException:
        return False
    return True


@router.get("/sample-workspace")
async def get_sample_workspace(
    principal: PrincipalDep, session: SessionDep
) -> SampleWorkspaceStatus:
    """Whether to offer the sample workspace to the caller, or how far theirs is."""
    sample = await service.find_sample(session, principal.user_id)
    if sample is not None:
        return SampleWorkspaceStatus(sample=_progress(sample), offered=False)
    return SampleWorkspaceStatus(sample=None, offered=await _can_create(session, principal))


@router.post(
    "/sample-workspace", status_code=status.HTTP_202_ACCEPTED, responses=responses(403, 409)
)
async def create_sample_workspace(
    payload: SampleWorkspaceCreate, principal: PrincipalDep, session: SessionDep
) -> SampleWorkspaceStatus:
    """Create a company workspace with sample content, owned by the caller.

    It shows projects, confidentiality levels, connected sources, facts and
    pages with citations, so that Syna can be explored before connecting
    anything. The workspace exists at once, marked `is_sample`; its content is
    added in the background in a few seconds: follow `GET /sample-workspace`
    until the state is `ready`. One per person.
    """
    await permissions.ensure_can_create_workspace(session, principal)
    user = await session.get_one(User, principal.user_id)
    language = payload.language or (user.language if user.language in ("en", "it") else "en")
    sample = await service.start_sample_workspace(session, user, language=language)
    await service.enqueue_fill(session, sample)
    await session.commit()
    return SampleWorkspaceStatus(sample=_progress(sample), offered=False)


# The removal deletes what the jobs of a sample just loaded (embeddings, mirrors) are
# writing, in another order than theirs: Postgres ends such a deadlock by aborting one
# side, sometimes the removal. Nothing of it was done then, so it is simply done again.
REMOVAL_ATTEMPTS = 3
DEADLOCK = "40P01"


@router.delete(
    "/workspaces/{workspace_id}/sample",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(409),
)
async def remove_sample_workspace(access: AsOwner, session: SessionDep) -> None:
    """Delete a sample workspace with all its content, for good. Owners only.

    Refused for any workspace that is not a sample. While its content is still being
    written in the background the removal is tried again; 409 `sample.busy` when it
    keeps losing: ask again in a moment.
    """
    workspace_id = access.workspace_id
    for attempt in range(1, REMOVAL_ATTEMPTS + 1):
        try:
            await service.remove_sample_workspace(session, workspace_id)
            await session.commit()
            return
        except DBAPIError as error:
            await session.rollback()
            if getattr(error.orig, "sqlstate", None) != DEADLOCK:
                raise
            if attempt == REMOVAL_ATTEMPTS:
                raise ApiError(
                    status.HTTP_409_CONFLICT,
                    "sample.busy",
                    "The sample workspace is still being prepared: try again in a moment",
                ) from error
