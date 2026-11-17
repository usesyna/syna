"""Run the background jobs waiting in the end-to-end stack, which has no worker.

Rules run in the worker, a few seconds after what triggers them (they wait for
a burst of changes to settle). This makes every waiting job due now and runs
it, with the jobs it enqueues, the way a worker would:

    uv run --directory ../backend python ../frontend/e2e/run_jobs.py

The database is ``SYNA_E2E_DATABASE`` on the server of ``SYNA_DATABASE_URL``
when set, otherwise ``SYNA_DATABASE_URL`` itself. Model calls go to the
workspace's model settings, which the suite points at ``fake_model.py``.
"""

import asyncio
import os

from sqlalchemy import make_url, text

if os.environ.get("SYNA_E2E_DATABASE"):
    from syna.config import Settings

    server = make_url(Settings().database_url)
    os.environ["SYNA_DATABASE_URL"] = server.set(
        database=os.environ["SYNA_E2E_DATABASE"]
    ).render_as_string(hide_password=False)

from syna.db import SessionLocal
from syna.jobs import worker

ROUNDS = 6


async def main() -> None:
    for _ in range(ROUNDS):
        async with SessionLocal() as session:
            await session.execute(
                text("UPDATE procrastinate_jobs SET scheduled_at = now() WHERE status = 'todo'")
            )
            due = await session.scalar(
                text("SELECT count(*) FROM procrastinate_jobs WHERE status = 'todo'")
            )
            await session.commit()
        if not due:
            return
        await worker.run(wait=False, concurrency=1)


if __name__ == "__main__":
    asyncio.run(main())
