"""Which ways out of the app this instance offers: e-mail and push notifications."""

from syna import mail


def email_available() -> bool:
    return mail.configured()


def push_available() -> bool:
    return False


def available() -> dict[str, bool]:
    return {"email_available": email_available(), "push_available": push_available()}
