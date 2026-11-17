"""Makes the second step of a person's sessions old, so the next sensitive change asks for a code.

A confirmed code stays valid for ten minutes, longer than a test wants to wait.

    uv run --directory ../backend python ../frontend/e2e/age_confirmation.py <email>

The database is ``SYNA_E2E_DATABASE`` on the server of ``SYNA_DATABASE_URL`` when set.
"""

import asyncio
import os
import sys

from sqlalchemy import make_url, text

if os.environ.get("SYNA_E2E_DATABASE"):
    from syna.config import Settings

    server = make_url(Settings().database_url)
    os.environ["SYNA_DATABASE_URL"] = server.set(
        database=os.environ["SYNA_E2E_DATABASE"]
    ).render_as_string(hide_password=False)

from syna.db import SessionLocal


async def main(email: str) -> None:
    async with SessionLocal() as session:
        await session.execute(
            text(
                "UPDATE sessions SET two_step_at = now() - interval '1 hour' "
                "WHERE two_step_at IS NOT NULL "
                "AND user_id = (SELECT id FROM users WHERE email = :email)"
            ),
            {"email": email},
        )
        await session.commit()


asyncio.run(main(sys.argv[1]))
