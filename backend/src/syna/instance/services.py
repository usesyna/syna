"""Optional services of the instance and whether they are configured.

``GET /api/v1/instance`` reports them so the interface can explain what is
missing instead of failing. The module that owns a service registers how to
tell if it is configured, replacing the default answer ("not configured")::

    services.register("chat_model", lambda: get_settings().chat_model is not None)
"""

from collections.abc import Callable

_checks: dict[str, Callable[[], bool]] = dict.fromkeys(
    ("chat_model", "fast_model", "embedding_model", "email"), lambda: False
)


def register(name: str, is_configured: Callable[[], bool]) -> None:
    _checks[name] = is_configured


def configured() -> dict[str, bool]:
    return {name: is_configured() for name, is_configured in sorted(_checks.items())}
