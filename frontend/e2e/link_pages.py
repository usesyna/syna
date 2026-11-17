"""Link pages to each other the way typing a page link in the editor does, for the graph checks.

    uv run --directory ../backend python ../frontend/e2e/link_pages.py \
        <from id> <to id> [<from id> <to id> ...]

Each pair becomes a reference of the first page to the second. The database is
``SYNA_E2E_DATABASE`` on the server of ``SYNA_DATABASE_URL`` when set, otherwise
``SYNA_DATABASE_URL`` itself.
"""

import asyncio
import os
import sys
import uuid

from sqlalchemy import make_url
from sqlalchemy.dialects.postgresql import insert

if os.environ.get("SYNA_E2E_DATABASE"):
    from syna.config import Settings

    server = make_url(Settings().database_url)
    os.environ["SYNA_DATABASE_URL"] = server.set(
        database=os.environ["SYNA_E2E_DATABASE"]
    ).render_as_string(hide_password=False)

from syna.db import SessionLocal
from syna.pages.models import PageReference, ReferenceTarget


async def main(ids: list[str]) -> None:
    pairs = [(uuid.UUID(ids[i]), uuid.UUID(ids[i + 1])) for i in range(0, len(ids) - 1, 2)]
    async with SessionLocal() as session:
        for source, target in pairs:
            await session.execute(
                insert(PageReference)
                .values(page_id=source, target_type=ReferenceTarget.PAGE, target_id=target)
                .on_conflict_do_nothing()
            )
        await session.commit()
    print(len(pairs))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
