"""First-time setup and the token that protects it.

While the instance has no account, anyone who can reach it could claim it. The
setup endpoint therefore requires a token only the operator knows:

* ``SYNA_SETUP_TOKEN`` when it is set;
* otherwise a random token, generated at API startup, stored in
  ``instance_settings`` so that every API process agrees on it, and written to
  the log. ``syna admin setup-token`` prints it again or rotates it.

The stored token is deleted when setup completes.
"""

import logging
import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.config import get_settings
from syna.instance import settings as instance_settings
from syna.security import new_token

SETUP_TOKEN_KEY = "setup_token"

logger = logging.getLogger("syna.setup")


async def setup_required(session: AsyncSession) -> bool:
    return await session.scalar(select(User.id).limit(1)) is None


def _configured_token() -> str | None:
    token = get_settings().setup_token
    return token.get_secret_value() if token else None


async def get_setup_token(session: AsyncSession, *, rotate: bool = False) -> str:
    """The token setup currently accepts, generating and storing one if needed."""
    configured = _configured_token()
    if configured:
        return configured
    # Two processes starting together must end up with the same token.
    await instance_settings.set_value(session, SETUP_TOKEN_KEY, new_token(), overwrite=rotate)
    return await instance_settings.get_value(session, SETUP_TOKEN_KEY)


async def verify_setup_token(session: AsyncSession, candidate: str) -> bool:
    expected = _configured_token() or await instance_settings.get_value(session, SETUP_TOKEN_KEY)
    return expected is not None and secrets.compare_digest(candidate.encode(), expected.encode())


async def complete_setup(session: AsyncSession) -> None:
    await instance_settings.delete_value(session, SETUP_TOKEN_KEY)


async def announce_setup_token(session: AsyncSession) -> None:
    """At API startup: tell the operator how to claim a fresh instance."""
    if not await setup_required(session):
        return
    if _configured_token():
        logger.warning("First-time setup is pending: use the token from SYNA_SETUP_TOKEN.")
        return
    token = await get_setup_token(session)
    await session.commit()
    logger.warning(
        "First-time setup is pending. Setup token: %s (print it again with "
        "`syna admin setup-token`)",
        token,
    )
