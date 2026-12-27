"""Looking for what was asked for, and closing the requests nobody needs to answer."""

import logging
import uuid

from syna import jobs
from syna.db import SessionLocal
from syna.requests import asking
from syna.requests.models import AccessRequest, RequestStatus

logger = logging.getLogger(__name__)

#: Looked at each time.
BATCH = 200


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
    """What changed without a word, and who answers for something since the request was made:
    a few requests at a time, each in its turn."""
    async with SessionLocal() as session:
        await asking.forget_old(session)
        waiting = await asking.next_to_look_at(session, BATCH)
        await session.commit()
    for request_id in waiting:
        try:
            async with SessionLocal() as session:
                if not await asking.close(session, request_id):
                    # Nobody waits for the request while people are told.
                    await session.commit()
                    request = await session.get(AccessRequest, request_id)
                    if request is not None and request.status is RequestStatus.OPEN:
                        await asking.tell(session, request)
                await session.commit()
        except Exception:
            # Its turn comes again. The others do not wait for it.
            logger.exception("Could not look at the access request %s", request_id)
