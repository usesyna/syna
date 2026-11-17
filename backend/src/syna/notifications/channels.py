"""Which ways out of the app this instance offers: e-mail and push notifications."""

from syna import mail
from syna.config import get_settings


def email_available() -> bool:
    return mail.configured()


def push_available() -> bool:
    settings = get_settings()
    private = settings.vapid_private_key
    return bool(settings.vapid_public_key and private and private.get_secret_value())


def push_public_key() -> str | None:
    """What the browser subscribes with (``applicationServerKey``), when push is on."""
    return get_settings().vapid_public_key if push_available() else None


def vapid_subject() -> str:
    return get_settings().vapid_subject or get_settings().public_base_url


def available() -> dict[str, bool]:
    return {"email_available": email_available(), "push_available": push_available()}
