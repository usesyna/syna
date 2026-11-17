"""What can go wrong with a connection, as a stable code and plain sentences.

Errors raised by a connector (``syna_connector_sdk.ConnectorError`` and its
subclasses) and by the engine become a :class:`Problem`: a ``code`` the
interface and other domains can rely on, a ``message`` saying what happened
and a ``fix`` saying what to do. Neither ever contains a secret.
"""

import enum
import logging
from dataclasses import dataclass
from typing import Self

from fastapi import HTTPException, status
from pydantic import ValidationError
from syna_connector_sdk import (
    AuthenticationError,
    ConnectorError,
    InvalidConfigurationError,
    PermissionLostError,
    RateLimitedError,
    TransientError,
    UnsupportedOperationError,
    WebhookRejectedError,
)

logger = logging.getLogger("syna.connections")


class ProblemCode(enum.StrEnum):
    AUTHENTICATION_FAILED = "authentication_failed"
    PERMISSION_DENIED = "permission_denied"
    INVALID_CONFIGURATION = "invalid_configuration"
    # The connector's check ran and said the connection does not work.
    CHECK_FAILED = "check_failed"
    RATE_LIMITED = "rate_limited"
    SOURCE_UNAVAILABLE = "source_unavailable"
    UNSUPPORTED = "unsupported"
    WEBHOOK_REJECTED = "webhook_rejected"
    SOURCE_ERROR = "source_error"
    CONNECTOR_MISSING = "connector_missing"
    SECRETS_UNREADABLE = "secrets_unreadable"
    INVALID_INPUT = "invalid_input"
    INTERNAL_ERROR = "internal_error"


# The errors a person must fix before the connection can work again.
NEEDS_ATTENTION = frozenset(
    {
        ProblemCode.AUTHENTICATION_FAILED,
        ProblemCode.PERMISSION_DENIED,
        ProblemCode.INVALID_CONFIGURATION,
        ProblemCode.CONNECTOR_MISSING,
        ProblemCode.SECRETS_UNREADABLE,
    }
)

_DEFAULT_FIX = {
    ProblemCode.AUTHENTICATION_FAILED: (
        "Enter valid credentials in the connection settings, then retry."
    ),
    ProblemCode.PERMISSION_DENIED: (
        "Give the account used by the connection access to what it imports, then retry."
    ),
    ProblemCode.INVALID_CONFIGURATION: "Correct the connection settings and save them again.",
    ProblemCode.RATE_LIMITED: "Nothing to do: the import resumes on its own.",
    ProblemCode.SOURCE_UNAVAILABLE: "Nothing to do: the import is retried on its own.",
    ProblemCode.SOURCE_ERROR: ("Retry later. If it keeps failing, check the connection settings."),
    ProblemCode.INTERNAL_ERROR: (
        "Retry later. If it keeps failing, an operator finds the details in the server log."
    ),
}


@dataclass(frozen=True, slots=True)
class Problem:
    code: ProblemCode
    message: str
    fix: str | None = None
    # Seconds the source asked to wait, for rate limits.
    retry_after: float | None = None

    @classmethod
    def of(cls, code: ProblemCode, message: str, fix: str | None = None) -> Self:
        return cls(code, message, fix or _DEFAULT_FIX.get(code))

    @property
    def needs_attention(self) -> bool:
        return self.code in NEEDS_ATTENTION

    @property
    def sentence(self) -> str:
        return f"{self.message} {self.fix}" if self.fix else self.message


class EngineError(Exception):
    """A problem the engine finds before calling the connector."""

    def __init__(self, problem: Problem) -> None:
        super().__init__(problem.message)
        self.problem = problem


def connector_missing(key: str) -> EngineError:
    return EngineError(
        Problem.of(
            ProblemCode.CONNECTOR_MISSING,
            f"The '{key}' connector is not installed on this instance.",
            "Ask the operator of this instance to install it, then retry.",
        )
    )


def secrets_unreadable() -> EngineError:
    return EngineError(
        Problem.of(
            ProblemCode.SECRETS_UNREADABLE,
            "The stored credentials of this connection cannot be read with the current "
            "secret key of the instance.",
            "Enter the credentials again in the connection settings.",
        )
    )


_CODES: tuple[tuple[type[ConnectorError], ProblemCode], ...] = (
    (AuthenticationError, ProblemCode.AUTHENTICATION_FAILED),
    (PermissionLostError, ProblemCode.PERMISSION_DENIED),
    (InvalidConfigurationError, ProblemCode.INVALID_CONFIGURATION),
    (RateLimitedError, ProblemCode.RATE_LIMITED),
    (TransientError, ProblemCode.SOURCE_UNAVAILABLE),
    (UnsupportedOperationError, ProblemCode.UNSUPPORTED),
    (WebhookRejectedError, ProblemCode.WEBHOOK_REJECTED),
)


def problem_of(error: BaseException) -> Problem:
    """The problem behind an exception. Unexpected exceptions are logged, never shown."""
    if isinstance(error, EngineError):
        return error.problem
    if isinstance(error, ConnectorError):
        code = next((code for kind, code in _CODES if isinstance(error, kind)), None)
        problem = Problem.of(code or ProblemCode.SOURCE_ERROR, error.message, error.fix)
        if isinstance(error, RateLimitedError):
            return Problem(problem.code, problem.message, problem.fix, error.retry_after)
        return problem
    if isinstance(error, ValidationError):
        return Problem.of(ProblemCode.INVALID_INPUT, describe_validation(error))
    logger.error("A connector failed unexpectedly", exc_info=error)
    return Problem.of(ProblemCode.INTERNAL_ERROR, "The connector failed unexpectedly.")


def describe_validation(error: ValidationError) -> str:
    """Which fields are wrong and why, without the values: they may be secrets."""
    problems = "; ".join(
        f"{'.'.join(str(part) for part in item['loc']) or 'input'}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    )
    return f"Some values are not valid ({problems})."


class ConnectionFailure(HTTPException):
    """A connector operation asked over the API failed: the problem is in ``detail``."""

    def __init__(self, problem: Problem, status_code: int | None = None) -> None:
        super().__init__(status_code or _status_of(problem.code), problem.sentence)
        self.problem = problem


def _status_of(code: ProblemCode) -> int:
    if code in (ProblemCode.INVALID_INPUT, ProblemCode.INVALID_CONFIGURATION):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    if code is ProblemCode.UNSUPPORTED:
        return status.HTTP_404_NOT_FOUND
    if code is ProblemCode.INTERNAL_ERROR:
        return status.HTTP_500_INTERNAL_SERVER_ERROR
    # The source failed us: authentication, permissions, rate limits, outages.
    return status.HTTP_502_BAD_GATEWAY
