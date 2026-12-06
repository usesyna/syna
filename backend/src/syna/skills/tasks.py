"""Skills: trash retention."""

from syna import jobs
from syna.db import SessionLocal
from syna.skills import service


@jobs.periodic("skills.purge_trash", cron="53 3 * * *")
async def purge_trash() -> None:
    async with SessionLocal() as session:
        await service.purge_expired_trash(session)
        await session.commit()
