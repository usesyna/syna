"""Background work of contradicting facts (see ``syna.contradictions.service``)."""

import uuid

from syna import jobs
from syna.contradictions import service


@jobs.task(service.CHECK_TASK)
async def check_contradictions(fact_id: str) -> None:
    await service.check(uuid.UUID(fact_id))
