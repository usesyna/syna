"""Errors a connector raises so the engine can act on them and explain them to an admin.

Every error carries a ``message`` written for a workspace admin (what happened, in plain
language) and an optional ``fix`` (what to do next). Neither may contain secrets.
"""


class ConnectorError(Exception):
    """Base class. Raised directly for failures that fit no subclass; never retried."""

    #: Whether running the same operation again later can succeed without human action.
    retryable = False

    def __init__(self, message: str, *, fix: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.fix = fix


class AuthenticationError(ConnectorError):
    """The source rejected the credentials (expired, revoked or mistyped)."""


class PermissionLostError(ConnectorError):
    """The credentials are valid but can not, or can no longer, reach a resource."""


class InvalidConfigurationError(ConnectorError):
    """The configuration or the secrets of the connection are missing or wrong."""


class TransientError(ConnectorError):
    """The source is temporarily unavailable; the engine retries with backoff."""

    retryable = True


class RateLimitedError(ConnectorError):
    """The source asked to slow down; the engine retries after ``retry_after`` seconds."""

    retryable = True

    def __init__(
        self,
        message: str = "The source is limiting the number of requests.",
        *,
        fix: str | None = "Nothing to do: the sync resumes on its own.",
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, fix=fix)
        self.retry_after = retry_after


class WebhookRejectedError(ConnectorError):
    """An incoming webhook request must be refused: bad signature, malformed or too large.

    The engine answers the sender with ``status_code`` and drops the request. It says nothing
    about the health of the connection, since anyone can send a forged request.
    """

    def __init__(self, message: str, *, fix: str | None = None, status_code: int = 401) -> None:
        super().__init__(message, fix=fix)
        self.status_code = status_code


class UnsupportedOperationError(ConnectorError):
    """The connector was asked for an operation it does not declare in its capabilities."""
