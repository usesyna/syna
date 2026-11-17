"""Errors of the memory service.

They are ``HTTPException`` subclasses, so an endpoint can let them through,
while a job or another domain catches them by type.
"""

from fastapi import HTTPException, status


class MemoryServiceError(HTTPException):
    status_code = status.HTTP_400_BAD_REQUEST

    def __init__(self, detail: str) -> None:
        super().__init__(self.status_code, detail)


class ItemNotFound(MemoryServiceError):
    """The item does not exist or the caller cannot reach it: the two are not told apart."""

    status_code = status.HTTP_404_NOT_FOUND

    def __init__(self, detail: str = "Memory item not found") -> None:
        super().__init__(detail)


class RuleViolation(MemoryServiceError):
    """The request would break a trust rule or does not apply to this kind of item."""

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT


class Conflict(MemoryServiceError):
    status_code = status.HTTP_409_CONFLICT


class Forbidden(MemoryServiceError):
    status_code = status.HTTP_403_FORBIDDEN
