"""Trying again the revocations of Google grants that Google has not confirmed."""

from syna import jobs
from syna.db import SessionLocal
from syna.google import accounts


@jobs.periodic("google.retry_revocations", cron="*/15 * * * *")
async def retry_revocations() -> None:
    async with SessionLocal() as session:
        await accounts.retry_revocations(session)
