"""Run the page jobs the end-to-end stack has no worker for.

The worker mirrors an edited page into the memory and refreshes its
references a few seconds after the change. The suite serves the API only, so
this does the same for every page waiting for it:

    uv run --directory ../backend python ../frontend/e2e/sync_pages.py

The database is ``SYNA_E2E_DATABASE`` on the server of ``SYNA_DATABASE_URL``
when set, otherwise ``SYNA_DATABASE_URL`` itself. Prints how many pages it synced.
"""

import asyncio
import os

from sqlalchemy import make_url, select

if os.environ.get("SYNA_E2E_DATABASE"):
    from syna.config import Settings

    server = make_url(Settings().database_url)
    os.environ["SYNA_DATABASE_URL"] = server.set(
        database=os.environ["SYNA_E2E_DATABASE"]
    ).render_as_string(hide_password=False)

from syna.db import SessionLocal
from syna.pages import mirror
from syna.pages.models import Page


async def main() -> None:
    async with SessionLocal() as session:
        waiting = await session.scalars(
            select(Page.id).where(Page.memory_sync_requested_at.is_not(None))
        )
        page_ids = list(waiting)
        for page_id in page_ids:
            await mirror.sync_page(session, page_id)
        await session.commit()
    print(len(page_ids))


if __name__ == "__main__":
    asyncio.run(main())
