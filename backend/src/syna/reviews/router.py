"""The periodic check of who has access: of the owners, and of who answers."""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from syna.auth.models import User
from syna.auth.principal import SessionPrincipalDep
from syna.db import SessionDep
from syna.errors import ApiError, responses
from syna.permissions import Role, WorkspaceAccess, require_workspace_role
from syna.reviews import answers, lists, record, running
from syna.reviews.models import (
    AccessReview,
    AccessReviewEntry,
    AccessReviewList,
    AccessReviewPlan,
    Answer,
)
from syna.workspaces import ends
from syna.workspaces.changes import retried
from syna.workspaces.models import Workspace

router = APIRouter(prefix="/workspaces/{workspace_id}/access-reviews", tags=["access reviews"])

AsMember = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.VIEWER))]
AsOwner = Annotated[WorkspaceAccess, Depends(require_workspace_role(Role.OWNER))]

#: The past ones that are listed.
SHOWN = 20


class ReviewSchedule(BaseModel):
    months: Literal[3, 6, 12] | None = Field(description="Null: only when an owner starts one.")


class ReviewSummary(BaseModel):
    id: uuid.UUID
    started_at: datetime
    finished_at: datetime | None
    with_owners: bool = Field(description="It passed to the owners after two reminders.")
    people: int
    answered: int = Field(description="Kept or removed by somebody.")
    removed: int
    trashed: int = Field(description="Of a project in the trash, not checked.")
    gone: int = Field(description="Lost it in another way: nobody answered for them.")


class ReviewsOut(BaseModel):
    months: int | None
    next_on: date | None
    reviews: list[ReviewSummary] = Field(description="The last first: at most one is open.")


class ReviewToAnswer(BaseModel):
    started_at: datetime | None = Field(description="Null: no review is open.")
    lists: list[lists.ReviewList]


class ReviewAnswer(BaseModel):
    answer: Literal["keep", "remove"]


async def _reviews(session: SessionDep, workspace_id: uuid.UUID) -> ReviewsOut:
    plan = await session.scalar(
        select(AccessReviewPlan).where(AccessReviewPlan.workspace_id == workspace_id)
    )
    answer = AccessReviewEntry.answer
    rows = await session.execute(
        select(
            AccessReview,
            func.count(AccessReviewEntry.id),
            func.count().filter(answer.in_((Answer.KEEP, Answer.REMOVE))),
            func.count().filter(answer == Answer.REMOVE),
            func.count().filter(answer == Answer.GONE),
            func.count().filter(answer == Answer.TRASHED),
        )
        .outerjoin(AccessReviewList, AccessReviewList.review_id == AccessReview.id)
        .outerjoin(AccessReviewEntry, AccessReviewEntry.list_id == AccessReviewList.id)
        .where(AccessReview.workspace_id == workspace_id)
        .group_by(AccessReview.id)
        .order_by(AccessReview.created_at.desc())
        .limit(SHOWN)
    )
    return ReviewsOut(
        months=plan.months if plan else None,
        next_on=plan.next_on if plan else None,
        reviews=[
            ReviewSummary(
                id=review.id,
                started_at=review.created_at,
                finished_at=review.finished_at,
                with_owners=review.stage >= lists.OWNERS,
                people=people,
                answered=answered,
                removed=removed,
                gone=gone,
                trashed=trashed,
            )
            for review, people, answered, removed, gone, trashed in rows
        ],
    )


@router.get("")
async def list_access_reviews(
    access: AsOwner, _: SessionPrincipalDep, session: SessionDep
) -> ReviewsOut:
    """How often the accesses are checked, and how the last reviews went."""
    return await _reviews(session, access.workspace_id)


@router.put("/schedule")
async def schedule_access_reviews(
    payload: ReviewSchedule, access: AsOwner, _: SessionPrincipalDep, session: SessionDep
) -> ReviewsOut:
    """Check the accesses every so many months, or no longer. An open review goes on."""
    await running.schedule(session, access.workspace_id, payload.months)
    await session.commit()
    return await _reviews(session, access.workspace_id)


@router.post("", status_code=status.HTTP_201_CREATED, responses=responses(409))
async def start_access_review(
    access: AsOwner, principal: SessionPrincipalDep, session: SessionDep
) -> ReviewsOut:
    """Start a review now. Who has to answer is told."""
    await running.start(session, access.workspace_id, principal.user_id)
    await session.commit()
    return await _reviews(session, access.workspace_id)


@router.get("/mine")
async def get_access_review_to_answer(
    access: AsMember, principal: SessionPrincipalDep, session: SessionDep
) -> ReviewToAnswer:
    """The lists of the open review the caller answers for. An owner reads all of them."""
    review = await running.open_review(session, access.workspace_id)
    if review is None:
        return ReviewToAnswer(started_at=None, lists=[])
    found = await lists.lists_of(session, principal, access, review)
    return ReviewToAnswer(started_at=review.created_at if found else None, lists=found)


@router.post(
    "/entries/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=responses(403, 404, 409),
)
async def answer_access_review(
    entry_id: uuid.UUID,
    payload: ReviewAnswer,
    access: AsMember,
    principal: SessionPrincipalDep,
    session: SessionDep,
) -> None:
    """Keep a person, or remove them: from the group, from the project, or from the
    administration of the workspace, where they stay as an editor."""
    await retried(
        session,
        principal,
        access,
        Role.VIEWER,
        lambda access: answers.give(
            session, principal, access, entry_id, keep=payload.answer == "keep"
        ),
    )


@router.get(
    "/{review_id}/file",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}, **responses(404)},
)
async def download_access_review(
    review_id: uuid.UUID, access: AsOwner, principal: SessionPrincipalDep, session: SessionDep
) -> Response:
    """Who had what, what was answered, by whom and when, as CSV."""
    review = await record.find(session, access.workspace_id, review_id)
    if review is None:
        raise ApiError(404, "access_review.not_found", "Review not found")
    user = await session.get_one(User, principal.user_id)
    zone = ends.zone_of(await session.get_one(Workspace, access.workspace_id))
    content = await record.as_csv(session, review, zone, user.language)
    name = f"access-review-{review.created_at.astimezone(zone).date().isoformat()}.csv"
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
