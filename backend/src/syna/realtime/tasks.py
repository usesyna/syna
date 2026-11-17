"""Housekeeping of the event log and of the connection rows."""

from sqlalchemy import delete, func, select

from syna import jobs
from syna.db import SessionLocal
from syna.realtime import presence
from syna.realtime.models import RealtimeEvent
from syna.realtime.publishing import EVENT_RETENTION


@jobs.periodic("realtime.prune", cron="*/5 * * * *")
async def prune() -> None:
    """Forget the events nobody can resume from any more and the dead connections."""
    async with SessionLocal() as session:
        expired = (
            select(func.max(RealtimeEvent.seq))
            .where(RealtimeEvent.created_at < func.now() - EVENT_RETENTION)
            .scalar_subquery()
        )
        newest = select(func.max(RealtimeEvent.seq)).scalar_subquery()
        # Always a prefix of the log, so a cursor is either before a gap or after
        # it. The newest event stays: it tells a resuming client nothing was lost.
        await session.execute(
            delete(RealtimeEvent).where(RealtimeEvent.seq <= expired, RealtimeEvent.seq < newest)
        )
        await presence.prune(session)
        await session.commit()
