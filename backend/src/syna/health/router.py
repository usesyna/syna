"""Knowledge health: stale pages, and "still accurate" reviews of a page."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from syna.auth.principal import PrincipalDep
from syna.db import SessionDep
from syna.errors import responses
from syna.health import service
from syna.pages import service as pages
from syna.pages.models import PageKind, VerificationState
from syna.pages.verification import state_of
from syna.permissions import (
    ProjectAccess,
    Role,
    WorkspaceAccess,
    require_project_role,
    require_workspace_role,
)

router = APIRouter(tags=["health"])


class PageReviewOut(BaseModel):
    """The last time someone confirmed the page is still accurate."""

    page_id: uuid.UUID
    reviewed_at: datetime | None = Field(description="Null: the page was never reviewed.")
    reviewed_by_id: uuid.UUID | None
    reviewed_by_name: str | None = Field(description="Null when the account no longer exists.")


class StalePageOut(BaseModel):
    page_id: uuid.UUID
    project_id: uuid.UUID
    title: str
    icon: str | None
    kind: PageKind
    level_rank: int
    updated_at: datetime = Field(description="Last edit of the title or the content.")
    reviewed_at: datetime | None
    reviewed_by_name: str | None
    backlinks: int = Field(description="Pages you can read that link to it or cite it.")
    verification_state: VerificationState = VerificationState.UNVERIFIED
    verification_expires_at: datetime | None = None
    citations: int = Field(description="Facts you can read that were derived from it.")


class StalePagesOut(BaseModel):
    threshold_days: int = Field(description="The workspace setting `stale_page_days`.")
    total: int
    items: list[StalePageOut]


Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


def _out(threshold: int, total: int, rows: list[service.StalePage]) -> StalePagesOut:
    return StalePagesOut(
        threshold_days=threshold,
        total=total,
        items=[
            StalePageOut(
                page_id=row.page.id,
                project_id=row.page.project_id,
                title=row.page.title,
                icon=row.page.icon,
                kind=row.page.kind,
                level_rank=row.page.level_rank,
                updated_at=row.page.updated_at,
                reviewed_at=row.reviewed_at,
                reviewed_by_name=row.reviewed_by,
                backlinks=row.backlinks,
                citations=row.citations,
                verification_state=state_of(row.page),
                verification_expires_at=row.page.verification_expires_at,
            )
            for row in rows
        ],
    )


@router.get("/workspaces/{workspace_id}/health/stale-pages")
async def list_stale_pages(
    access: Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.EDITOR))],
    principal: PrincipalDep,
    session: SessionDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> StalePagesOut:
    """Pages without an edit or a review for longer than the workspace threshold.

    Only pages of projects where the caller is an editor; ranked by how much
    they are still linked and cited (counted among what the caller can read),
    then oldest first.
    """
    threshold, total, rows = await service.stale_pages(
        session, principal, access.workspace_id, limit=limit, offset=offset
    )
    return _out(threshold, total, rows)


@router.get("/projects/{project_id}/health/stale-pages")
async def list_project_stale_pages(
    access: Annotated[ProjectAccess, Depends(require_project_role(Role.EDITOR))],
    principal: PrincipalDep,
    session: SessionDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> StalePagesOut:
    """The stale pages of one project (see the workspace list)."""
    threshold, total, rows = await service.stale_pages(
        session,
        principal,
        access.workspace_id,
        project_id=access.project_id,
        limit=limit,
        offset=offset,
    )
    return _out(threshold, total, rows)


def _review_out(page_id: uuid.UUID, review: service.Review | None) -> PageReviewOut:
    return PageReviewOut(
        page_id=page_id,
        reviewed_at=review.reviewed_at if review else None,
        reviewed_by_id=review.reviewed_by_id if review else None,
        reviewed_by_name=review.reviewed_by if review else None,
    )


@router.get("/pages/{page_id}/review", responses=responses(404))
async def get_page_review(
    page_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> PageReviewOut:
    """When the page was last confirmed as still accurate, and by whom."""
    found = await pages.get_page(session, principal, page_id)
    return _review_out(page_id, await service.get_review(session, principal, found.page.id))


@router.post("/pages/{page_id}/review", responses=responses(404, 409))
async def review_page(
    page_id: uuid.UUID, principal: PrincipalDep, session: SessionDep
) -> PageReviewOut:
    """Mark the page as still accurate (editors): it leaves the stale list for a full period."""
    found = await pages.get_page(session, principal, page_id, Role.EDITOR, in_trash=False)
    review = await service.mark_reviewed(session, found)
    await session.commit()
    return _review_out(page_id, review)
