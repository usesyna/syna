"""Purge of the pages whose time in the trash is over."""

from syna import jobs
from syna.db import SessionLocal
from syna.pages import service


@jobs.periodic("pages.purge_trash", cron="23 3 * * *")
async def purge_trash() -> None:
    async with SessionLocal() as session:
        await service.purge_expired_trash(session)
        await session.commit()
