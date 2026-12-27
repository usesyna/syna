"""Looking for what was asked for, and closing the requests nobody needs to answer."""

import uuid

from sqlalchemy import select

from syna import jobs
from syna.db import SessionLocal
from syna.requests import asking
from syna.requests.models import AccessRequest, RequestStatus


@jobs.task(asking.ASK)
async def ask(user_id: str, path: str, note: str | None) -> None:
    async with SessionLocal() as session:
        await asking.ask(session, uuid.UUID(user_id), path, note)
        await session.commit()


@jobs.task(asking.CLOSE)
async def close(request_id: str) -> None:
    async with SessionLocal() as session:
        await asking.close(session, uuid.UUID(request_id))
        await session.commit()


@jobs.periodic("requests.look_again", cron="*/10 * * * *")
async def look_again() -> None:
    """What changed without a word, and who answers for something since the request was made."""
    async with SessionLocal() as session:
        await asking.forget_old(session)
        await session.commit()
        waiting = list(
            await session.scalars(
                select(AccessRequest.id)
                .where(AccessRequest.status == RequestStatus.OPEN)
                .order_by(AccessRequest.created_at)
            )
        )
    for request_id in waiting:
        async with SessionLocal() as session:
            if not await asking.close(session, request_id):
                request = await session.get(AccessRequest, request_id)
                if request is not None and request.status is RequestStatus.OPEN:
                    await asking.tell(session, request)
            await session.commit()
