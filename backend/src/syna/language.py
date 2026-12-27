"""The language of whoever reads the answer of the current request.

The app writes its sentences itself; the few words the server puts where a name goes are
in the language the app says it speaks, with ``Accept-Language``. A job has none: English.
"""

from contextvars import ContextVar

_language: ContextVar[str] = ContextVar("syna_language", default="en")

current = _language.get
reset = _language.reset


def read_by(accept_language: str):
    """Set the language from the header; returns what :func:`reset` takes."""
    return _language.set("it" if accept_language.strip().lower().startswith("it") else "en")
