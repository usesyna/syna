"""Who opened a page and when, for the people who edit it.

A person opening the page in Syna counts, an agent or a public link does not. Coming back
within half an hour is the same visit.
"""

import uuid
from datetime import datetime, timedelta

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from syna.pages.models import PageVisit

SAME_VISIT = timedelta(minutes=30)
MAX_LISTED = 200


class PageVisitorOut(BaseModel):
    user_id: uuid.UUID
    visits: int
    last_at: datetime


class PageVisitsOut(BaseModel):
    people: int = Field(description="How many people opened the page.")
    visits: int
    visitors: list[PageVisitorOut] = Field(description="The latest first, at most 200.")


async def record(session: AsyncSession, page_id: uuid.UUID, user_id: uuid.UUID) -> None:
    await session.execute(
        insert(PageVisit)
        .values(page_id=page_id, user_id=user_id)
        .on_conflict_do_update(
            index_elements=[PageVisit.page_id, PageVisit.user_id],
            set_={"visits": PageVisit.visits + 1, "last_at": func.now()},
            where=PageVisit.last_at < func.now() - SAME_VISIT,
        )
    )


async def summary(session: AsyncSession, page_id: uuid.UUID) -> PageVisitsOut:
    people, visits = (
        await session.execute(
            select(func.count(), func.coalesce(func.sum(PageVisit.visits), 0)).where(
                PageVisit.page_id == page_id
            )
        )
    ).one()
    listed = await session.scalars(
        select(PageVisit)
        .where(PageVisit.page_id == page_id)
        .order_by(PageVisit.last_at.desc(), PageVisit.user_id)
        .limit(MAX_LISTED)
    )
    return PageVisitsOut(
        people=people,
        visits=visits,
        visitors=[
            PageVisitorOut(user_id=item.user_id, visits=item.visits, last_at=item.last_at)
            for item in listed
        ],
    )
