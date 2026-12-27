"""Reports nobody closed yet are looked at again."""

import logging

from syna import jobs
from syna.db import SessionLocal
from syna.reports import service

logger = logging.getLogger(__name__)

#: Looked at each time.
BATCH = 200


@jobs.periodic("reports.look_again", cron="*/30 * * * *")
async def look_again() -> None:
    async with SessionLocal() as session:
        waiting = await service.waiting(session, BATCH)
    for report_id in waiting:
        try:
            async with SessionLocal() as session:
                await service.look_again(session, report_id)
                await session.commit()
        except Exception:
            # Its turn comes again. The others do not wait for it.
            logger.exception("Could not look at the report %s", report_id)
