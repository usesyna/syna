"""Make a page look untouched for a number of days, for the knowledge health checks.

    uv run --directory ../backend python ../frontend/e2e/age_page.py <page id> <days>

The database is ``SYNA_E2E_DATABASE`` on the server of ``SYNA_DATABASE_URL`` when set,
otherwise ``SYNA_DATABASE_URL`` itself.
"""

import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import make_url, update

if os.environ.get("SYNA_E2E_DATABASE"):
    from syna.config import Settings

    server = make_url(Settings().database_url)
    os.environ["SYNA_DATABASE_URL"] = server.set(
        database=os.environ["SYNA_E2E_DATABASE"]
    ).render_as_string(hide_password=False)

from syna.db import SessionLocal
from syna.pages.models import Page


async def main(page_id: UUID, days: int) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(Page)
            .where(Page.id == page_id)
            .values(updated_at=datetime.now(UTC) - timedelta(days=days))
        )
        await session.commit()


if __name__ == "__main__":
    asyncio.run(main(UUID(sys.argv[1]), int(sys.argv[2])))
