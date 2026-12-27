"""First-time setup and the token that protects it.

While the instance has no account, anyone who can reach it could claim it. The
setup endpoint therefore requires a token only the operator knows:

* ``SYNA_SETUP_TOKEN`` when it is set;
* otherwise a random token, generated at API startup and written to the log.
  Only its SHA-256 hash is stored, in ``instance_settings``, so that every API
  process agrees on it and a copy of the database does not reveal it. Since
  it cannot be read back, ``syna admin setup-token`` replaces it with a new
  one and prints that.

The stored hash is deleted when setup completes.
"""

import logging
import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna.auth.models import User
from syna.config import get_settings
from syna.instance import settings as instance_settings
from syna.security import hash_token, new_token

SETUP_TOKEN_HASH_KEY = "setup_token_hash"

logger = logging.getLogger("syna.setup")


async def setup_required(session: AsyncSession) -> bool:
    return await session.scalar(select(User.id).where(User.deleted_at.is_(None)).limit(1)) is None


def _configured_token() -> str | None:
    token = get_settings().setup_token
    return token.get_secret_value() if token else None


async def new_setup_token(session: AsyncSession) -> str:
    """Generate a token, store its hash in place of the previous one and return it."""
    token = new_token()
    await instance_settings.set_value(session, SETUP_TOKEN_HASH_KEY, hash_token(token))
    return token


async def verify_setup_token(session: AsyncSession, candidate: str) -> bool:
    configured = _configured_token()
    if configured:
        return secrets.compare_digest(candidate.encode(), configured.encode())
    expected = await instance_settings.get_value(session, SETUP_TOKEN_HASH_KEY)
    return expected is not None and secrets.compare_digest(
        hash_token(candidate).encode(), expected.encode()
    )


async def complete_setup(session: AsyncSession) -> None:
    await instance_settings.delete_value(session, SETUP_TOKEN_HASH_KEY)


async def announce_setup_token(session: AsyncSession) -> None:
    """At API startup: tell the operator how to claim a fresh instance."""
    if not await setup_required(session):
        return
    if _configured_token():
        logger.warning("First-time setup is pending: use the token from SYNA_SETUP_TOKEN.")
        return
    token = new_token()
    # Two processes starting together keep the token of the first one.
    await instance_settings.set_value(
        session, SETUP_TOKEN_HASH_KEY, hash_token(token), overwrite=False
    )
    stored = await instance_settings.get_value(session, SETUP_TOKEN_HASH_KEY)
    await session.commit()
    if stored != hash_token(token):
        logger.warning(
            "First-time setup is pending. A setup token was generated earlier and only its hash "
            "is stored: print a new one with `syna admin setup-token`."
        )
        return
    logger.warning(
        "First-time setup is pending. Setup token: %s (a new one can be printed with "
        "`syna admin setup-token`)",
        token,
    )
