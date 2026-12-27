"""When a review starts, reminds, passes to the owners and ends."""

import calendar
import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.errors import ApiError
from syna.reviews import lists, notices
from syna.reviews.models import (
    AccessReview,
    AccessReviewEntry,
    AccessReviewList,
    AccessReviewPlan,
    Answer,
)
from syna.workspaces import ends
from syna.workspaces.models import Workspace

#: Between the start, each of the two reminders, and the passage to the owners.
WAIT = timedelta(days=7)


async def _day(
    session: AsyncSession, workspace_id: uuid.UUID, moment: datetime | None = None
) -> date:
    """Today, or the day of ``moment``, where the workspace is."""
    workspace = await session.get_one(Workspace, workspace_id)
    return (moment or datetime.now(UTC)).astimezone(ends.zone_of(workspace)).date()


def _later(day: date, months: int) -> date:
    years, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + years, month + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


async def _plan(session: AsyncSession, workspace_id: uuid.UUID) -> AccessReviewPlan:
    """How often, locked: reviews of a workspace start one at a time."""
    await session.execute(
        insert(AccessReviewPlan).values(workspace_id=workspace_id).on_conflict_do_nothing()
    )
    return (
        await session.scalars(
            select(AccessReviewPlan)
            .where(AccessReviewPlan.workspace_id == workspace_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).one()


async def schedule(session: AsyncSession, workspace_id: uuid.UUID, months: int | None) -> None:
    """The first one is after that time from the last, or from today when that has passed."""
    plan = await _plan(session, workspace_id)
    if plan.months == months:
        return
    before, plan.months = plan.months, months
    plan.next_on = None
    if months is not None:
        today = await _day(session, workspace_id)
        last = await session.scalar(
            select(func.max(AccessReview.created_at)).where(
                AccessReview.workspace_id == workspace_id
            )
        )
        plan.next_on = _later(await _day(session, workspace_id, last), months)
        if plan.next_on <= today:
            plan.next_on = _later(today, months)
    await session.flush()
    await _record(session, workspace_id, "schedule", {"from": before, "to": months})


async def _record(
    session: AsyncSession, workspace_id: uuid.UUID, verb: str, metadata: dict | None = None
) -> None:
    await events.emit(
        session,
        f"access_review.{verb}",
        workspace_id=workspace_id,
        target_type="workspace",
        target_id=workspace_id,
        metadata=metadata,
    )


async def open_review(
    session: AsyncSession, workspace_id: uuid.UUID, *, lock: bool = False
) -> AccessReview | None:
    """The open review. Who changes it or an answer of it locks it first, so that it does not
    end under an answer and the last two do not miss each other."""
    stmt = select(AccessReview).where(
        AccessReview.workspace_id == workspace_id, AccessReview.finished_at.is_(None)
    )
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return await session.scalar(stmt)


async def start(
    session: AsyncSession, workspace_id: uuid.UUID, started_by: uuid.UUID | None
) -> AccessReview:
    plan = await _plan(session, workspace_id)
    going = await open_review(session, workspace_id, lock=True)
    if going is not None:
        if started_by is not None:
            raise ApiError(409, "access_review.open", "A review is already open")
        # Months have passed: what nobody answered stays written as such.
        await _finish(session, going)
    review = AccessReview(workspace_id=workspace_id, started_by_id=started_by)
    session.add(review)
    if plan.months is not None:
        plan.next_on = _later(await _day(session, workspace_id), plan.months)
    await session.flush()
    await lists.write_down(session, review)
    await _record(session, workspace_id, "start")
    await tell(session, review)
    return review


async def start_due(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    plan = await _plan(session, workspace_id)
    if plan.next_on is not None and plan.next_on <= await _day(session, workspace_id):
        await start(session, workspace_id, None)


async def due(session: AsyncSession) -> list[uuid.UUID]:
    # A day of margin: the workspace is a day ahead at the most.
    return list(
        await session.scalars(
            select(AccessReviewPlan.workspace_id).where(
                AccessReviewPlan.next_on <= func.current_date() + 1,
                permissions.active_workspace(AccessReviewPlan.workspace_id),
            )
        )
    )


async def going(session: AsyncSession) -> list[uuid.UUID]:
    return list(
        await session.scalars(
            select(AccessReview.id).where(
                AccessReview.finished_at.is_(None),
                permissions.active_workspace(AccessReview.workspace_id),
            )
        )
    )


async def go_on(session: AsyncSession, review_id: uuid.UUID) -> None:
    """Close what is done, remind after a week, and look again at who has to answer: somebody
    may have taken the place of who left."""
    review = await session.scalar(
        select(AccessReview)
        .where(AccessReview.id == review_id, AccessReview.finished_at.is_(None))
        .with_for_update()
    )
    if review is None or await finish_if_done(session, review):
        return
    if review.stage < lists.OWNERS and review.stage_at <= datetime.now(UTC) - WAIT:
        review.stage += 1
        review.stage_at = datetime.now(UTC)
        await session.flush()
    await tell(session, review)


async def tell(session: AsyncSession, review: AccessReview) -> None:
    waited = await lists.awaited(session, review, lists.lists_in(review))
    await notices.send(session, review, {who for able in waited.people.values() for who in able})


async def finish_if_done(session: AsyncSession, review: AccessReview) -> bool:
    left = await session.scalar(
        lists.entries_of(AccessReviewEntry.id)
        .where(AccessReview.id == review.id, lists.waiting())
        .limit(1)
    )
    if left is not None:
        return False
    await _finish(session, review)
    return True


async def _finish(session: AsyncSession, review: AccessReview) -> None:
    without = lists.entries_of(AccessReviewEntry.id).where(
        AccessReview.id == review.id, AccessReviewEntry.answer.is_(None), ~lists.still_held()
    )
    for answer, which in ((Answer.TRASHED, lists.in_trash()), (Answer.GONE, true())):
        await session.execute(
            update(AccessReviewEntry)
            .where(AccessReviewEntry.id.in_(without.where(which)))
            .values(answer=answer)
            .execution_options(synchronize_session=False)
        )
    by_group = lists.entries_of(AccessReviewEntry.id).where(
        AccessReview.id == review.id, AccessReviewEntry.answer.is_not(None), lists.by_group()
    )
    await session.execute(
        update(AccessReviewEntry)
        .where(AccessReviewEntry.id.in_(by_group))
        .values(by_group=True)
        .execution_options(synchronize_session=False)
    )
    review.finished_at = datetime.now(UTC)
    await session.flush()
    of_review = select(func.count(AccessReviewEntry.id)).join(
        AccessReviewList, AccessReviewList.id == AccessReviewEntry.list_id
    )
    of_review = of_review.where(AccessReviewList.review_id == review.id)
    removed = await session.scalar(of_review.where(AccessReviewEntry.answer == Answer.REMOVE))
    silent = await session.scalar(of_review.where(AccessReviewEntry.answer.is_(None)))
    await _record(session, review.workspace_id, "finish", {"removed": removed, "no_answer": silent})
    await notices.ended(session, review)
