"""What can go wrong with a connection, as a stable code and plain sentences.

Errors raised by a connector (``syna_connector_sdk.ConnectorError`` and its
subclasses) and by the engine become a :class:`Problem`: a ``code`` the
interface and other domains can rely on, a ``message`` saying what happened
and a ``fix`` saying what to do. Neither ever contains a secret.

Every sentence the engine writes has a stable dotted code next to it
(``message_code``, ``fix_code``) and the values it states (``params``), so that
an interface can say it in the language of the reader; the English sentence stays
for everything else. A sentence written by a connector keeps its text and gets
the generic code :data:`FROM_CONNECTOR`. Codes never change once published.
"""

import enum
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Self

from fastapi import status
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

from syna.errors import ApiError

logger = logging.getLogger("syna.connections")

# The code of a sentence written by a connector, which the engine cannot say another way.
FROM_CONNECTOR = "connection.from_connector"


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


@dataclass(frozen=True, slots=True)
class Sentence:
    """A sentence the engine says (why a run stopped, why a connection is paused...) with its
    stable code and the values it states."""

    code: str
    text: str
    params: Mapping[str, Any] = field(default_factory=dict)


# The fix of a problem that says none of its own: (sentence, code).
_DEFAULT_FIX = {
    ProblemCode.AUTHENTICATION_FAILED: (
        "Enter valid credentials in the connection settings, then retry.",
        "connection.fix.enter_credentials",
    ),
    ProblemCode.PERMISSION_DENIED: (
        "Give the account used by the connection access to what it imports, then retry.",
        "connection.fix.grant_access",
    ),
    ProblemCode.INVALID_CONFIGURATION: (
        "Correct the connection settings and save them again.",
        "connection.fix.correct_settings",
    ),
    ProblemCode.RATE_LIMITED: (
        "Nothing to do: the import resumes on its own.",
        "connection.fix.resumes_on_its_own",
    ),
    ProblemCode.SOURCE_UNAVAILABLE: (
        "Nothing to do: the import is retried on its own.",
        "connection.fix.retried_on_its_own",
    ),
    ProblemCode.SOURCE_ERROR: (
        "Retry later. If it keeps failing, check the connection settings.",
        "connection.fix.retry_later_check_settings",
    ),
    ProblemCode.INTERNAL_ERROR: (
        "Retry later. If it keeps failing, an operator finds the details in the server log.",
        "connection.fix.retry_later_see_log",
    ),
}


@dataclass(frozen=True, slots=True)
class Problem:
    code: ProblemCode
    message: str
    fix: str | None = None
    # Seconds the source asked to wait, for rate limits.
    retry_after: float | None = None
    # The sentences by code, for an interface that says them in another language: the
    # code of ``message`` (:data:`FROM_CONNECTOR` when a connector wrote it), the code of
    # ``fix``, and the values both state.
    message_code: str = FROM_CONNECTOR
    fix_code: str | None = None
    params: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def of(
        cls,
        code: ProblemCode,
        message: str,
        fix: str | None = None,
        *,
        message_code: str = FROM_CONNECTOR,
        fix_code: str | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> Self:
        if fix:
            fix_code = fix_code or FROM_CONNECTOR
        elif code in _DEFAULT_FIX:
            fix, fix_code = _DEFAULT_FIX[code]
        return cls(
            code, message, fix, message_code=message_code, fix_code=fix_code, params=params or {}
        )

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
            message_code="connection.connector_missing",
            fix_code="connection.fix.install_connector",
            params={"connector": key},
        )
    )


def secrets_unreadable() -> EngineError:
    return EngineError(
        Problem.of(
            ProblemCode.SECRETS_UNREADABLE,
            "The stored credentials of this connection cannot be read with the current "
            "secret key of the instance.",
            "Enter the credentials again in the connection settings.",
            message_code="connection.secrets_unreadable",
            fix_code="connection.fix.enter_credentials_again",
        )
    )


class DestinationBlocked(InvalidConfigurationError):
    """The engine did not connect to an address: it says so with its own codes, which survive
    the connector that sees the error go by."""

    message_code = "connection.destination_blocked"
    fix_code = "connection.fix.allow_destination"

    def __init__(self, host: str) -> None:
        super().__init__(
            f"Syna did not connect to {host}: connections may only reach "
            "public addresses over https.",
            fix=(
                "Check the address in the connection settings. If the source runs on a "
                "private network, the operator of this instance can allow its host with "
                "SYNA_CONNECTOR_ALLOWED_HOSTS."
            ),
        )
        self.params = {"host": host}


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
        problem = Problem.of(
            code or ProblemCode.SOURCE_ERROR,
            error.message,
            error.fix,
            # Only what the engine itself raises states its own codes.
            message_code=getattr(error, "message_code", FROM_CONNECTOR),
            fix_code=getattr(error, "fix_code", None),
            params=getattr(error, "params", None),
        )
        if isinstance(error, RateLimitedError):
            return Problem(
                problem.code,
                problem.message,
                problem.fix,
                error.retry_after,
                problem.message_code,
                problem.fix_code,
                problem.params,
            )
        return problem
    if isinstance(error, ValidationError):
        return Problem.of(
            ProblemCode.INVALID_INPUT,
            describe_validation(error),
            message_code="connection.invalid_input",
            params={"fields": invalid_fields(error)},
        )
    logger.error("A connector failed unexpectedly", exc_info=error)
    return Problem.of(
        ProblemCode.INTERNAL_ERROR,
        "The connector failed unexpectedly.",
        message_code="connection.internal_error",
    )


def invalid_fields(error: ValidationError) -> list[dict[str, str]]:
    """The fields that are wrong and why, without the values: they may be secrets."""
    return [
        {"field": ".".join(str(part) for part in item["loc"]) or "input", "message": item["msg"]}
        for item in error.errors(include_input=False, include_url=False)
    ]


def describe_validation(error: ValidationError) -> str:
    """Which fields are wrong and why, without the values: they may be secrets."""
    problems = "; ".join(
        f"{'.'.join(str(part) for part in item['loc']) or 'input'}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    )
    return f"Some values are not valid ({problems})."


class ConnectionFailure(ApiError):
    """A connector operation asked over the API failed: the problem is in ``detail``.

    The code is ``connection.<problem code>``; the params say the sentences by code
    (``message_code``, ``fix_code``, ``problem_params``) and keep the ``message`` and ``fix``.
    """

    def __init__(self, problem: Problem, status_code: int | None = None) -> None:
        super().__init__(
            status_code or _status_of(problem.code),
            f"connection.{problem.code}",
            problem.sentence,
            params={
                "message": problem.message,
                "message_code": problem.message_code,
                "fix": problem.fix,
                "fix_code": problem.fix_code,
                "problem_params": dict(problem.params),
            },
        )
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
