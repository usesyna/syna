"""Telling people that the prep of a meeting is ready, shortly before it starts."""

from syna import jobs
from syna.db import SessionLocal
from syna.meeting_prep import service


@jobs.periodic("meeting_prep.notify_upcoming", cron="*/5 * * * *")
async def notify_upcoming() -> None:
    async with SessionLocal() as session:
        await service.notify_upcoming(session)
        await session.commit()
