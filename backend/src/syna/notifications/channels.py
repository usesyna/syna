"""Which ways out of the app this instance offers: e-mail and push notifications.

Push is signed with a key pair of the instance (VAPID): the one of the configuration, or else
one made the first time an instance admin turns push on (``push_enabled`` of the instance
settings), stored with its private half encrypted (``syna.crypto``). The pair stays when push
is turned off: devices subscribed with it, and would have to subscribe again to another one.
"""

from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from syna import crypto, mail
from syna.config import get_settings
from syna.instance import settings as instance_settings
from syna.notifications import webpush

# The row of ``instance_settings`` with the pair made here. No endpoint returns it.
PUSH_KEYS = "push_keys"


@dataclass(frozen=True)
class PushKeys:
    public: str
    private: str = field(repr=False)


def email_available() -> bool:
    return mail.configured()


def _configured_keys() -> PushKeys | None:
    settings = get_settings()
    private = settings.vapid_private_key.get_secret_value() if settings.vapid_private_key else ""
    if not settings.vapid_public_key or not private:
        return None
    return PushKeys(settings.vapid_public_key, private)


async def push_keys(session: AsyncSession) -> PushKeys | None:
    """What push notifications are signed with; None while push is off."""
    enabled = await instance_settings.get_value(session, "push_enabled")
    if enabled is False:
        return None
    configured = _configured_keys()
    if configured is not None or not enabled:
        return configured
    stored = await instance_settings.get_value(session, PUSH_KEYS)
    return PushKeys(stored["public"], crypto.decrypt(stored["private"])) if stored else None


async def make_push_keys(session: AsyncSession) -> None:
    """Make the pair of the instance, unless it has one."""
    if _configured_keys() is not None:
        return
    public, private = webpush.generate_keys()
    await instance_settings.set_value(
        session,
        PUSH_KEYS,
        {"public": public, "private": crypto.encrypt(private)},
        overwrite=False,
    )


def push_relay_url() -> str | None:
    """The push service of the Syna app (``relay/``), without a slash at the end; None when the
    operator turned it off."""
    return get_settings().push_relay_url.strip().rstrip("/") or None


async def app_relay(session: AsyncSession) -> str | None:
    """The relay while the devices of the app may be reached through it; else None."""
    settings = await instance_settings.get_settings(session)
    if not (settings.app_enabled and settings.app_push_enabled):
        return None
    return push_relay_url() if await push_keys(session) is not None else None


def vapid_subject() -> str:
    return get_settings().vapid_subject or get_settings().public_base_url


async def available(session: AsyncSession) -> dict[str, bool]:
    return {
        "email_available": email_available(),
        "push_available": await push_keys(session) is not None,
    }
