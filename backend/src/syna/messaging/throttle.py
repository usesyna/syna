"""How much a person sends: message posts and typing signals, per minute.

Far above what someone typing does, low enough to stop a runaway client or a
script from flooding the people of a conversation. The counters live in the
memory of the API process, like those of ``syna.sharing.limits``.
"""

import uuid

from fastapi import status

from syna.errors import ApiError
from syna.sharing.limits import RateLimiter

posts = RateLimiter(limit=60, window=60.0)
typing = RateLimiter(limit=60, window=60.0)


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
