"""A large import whose items wait for the rules, as a first import of a connection leaves them.

    uv run --directory ../backend python ../frontend/e2e/seed_waiting_items.py \
        <project_id> <user_id> <how_many>

The database is ``SYNA_E2E_DATABASE`` on the server of ``SYNA_DATABASE_URL``
when set, otherwise ``SYNA_DATABASE_URL`` itself.
"""

import asyncio
import os
import sys
import uuid

from sqlalchemy import make_url

if os.environ.get("SYNA_E2E_DATABASE"):
    from syna.config import Settings

    server = make_url(Settings().database_url)
    os.environ["SYNA_DATABASE_URL"] = server.set(
        database=os.environ["SYNA_E2E_DATABASE"]
    ).render_as_string(hide_password=False)

from syna.auth.principal import principal_of_user
from syna.automations.gradual import Import, importing
from syna.db import SessionLocal
from syna.memory import service
from syna.memory.content import SourceItem

BODY = "The office moves to Lyon in May, as the board decided. " * 40


async def main(project_id: uuid.UUID, user_id: uuid.UUID, count: int) -> None:
    async with SessionLocal() as session:
        principal = await principal_of_user(session, user_id)
        with importing(Import()):
            for number in range(count):
                await service.ingest(
                    session,
                    principal,
                    project_id=project_id,
                    item=SourceItem(
                        external_id=f"archive-{number}",
                        type="document",
                        title=f"Archived document {number}",
                        body=f"{number}. {BODY}",
                    ),
                )
        await session.commit()


if __name__ == "__main__":
    asyncio.run(main(uuid.UUID(sys.argv[1]), uuid.UUID(sys.argv[2]), int(sys.argv[3])))
