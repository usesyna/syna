"""How much a person sends: message posts, typing signals and changes of status, per minute.

Far above what someone typing does, low enough to stop a runaway client or a
script from flooding the people of a conversation, or everyone who sees a
person with changes of status. The counters live in the memory of the API
process (``syna.ratelimit``).
"""

import uuid

from fastapi import status

from syna import limits
from syna.errors import ApiError
from syna.ratelimit import RateLimiter

posts = RateLimiter(limit=60, window=60.0)
typing = RateLimiter(limit=60, window=60.0)
# Status, away and the pause of notifications together: each change reaches everyone who
# sees the person.
status_changes = RateLimiter(limit=limits.STATUS_CHANGES_PER_MINUTE, window=60.0)


def admit(limiter: RateLimiter, user_id: uuid.UUID) -> None:
    """Count one more from the person, or refuse it with the seconds to wait."""
    wait = limiter.hit(str(user_id))
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "messaging.rate_limited",
            "Too many messages in a short time: try again in a moment",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )


def admit_status_change(user_id: uuid.UUID) -> None:
    """Count one more change of status, away or pause, or refuse it."""
    wait = status_changes.hit(str(user_id))
    if wait is not None:
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "status.rate_limited",
            "Your status changed too often in a short time: try again in a moment",
            params={"retry_after": wait},
            headers={"Retry-After": str(wait)},
        )
