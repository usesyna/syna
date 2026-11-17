"""Which ways out of the app this instance offers: e-mail and push notifications."""


def email_available() -> bool:
    return False


def push_available() -> bool:
    return False


def available() -> dict[str, bool]:
    return {"email_available": email_available(), "push_available": push_available()}
