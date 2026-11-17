"""Requests per client address on the public endpoints, over a sliding window.

The counters live in the memory of the API process, like the sign-in throttle
(``syna.auth.throttle``): enough for a single process, to be moved to a shared
store before scaling out.
"""

import time
from collections import deque

REQUESTS_PER_WINDOW = 120
WINDOW_SECONDS = 60.0

# Above this many tracked addresses, idle ones are dropped before adding more.
_PRUNE_THRESHOLD = 10_000


class RateLimiter:
    def __init__(self, limit: int = REQUESTS_PER_WINDOW, window: float = WINDOW_SECONDS) -> None:
        self.limit = limit
        self.window = window
        self._hits: dict[str, deque[float]] = {}

    def _recent(self, key: str, now: float) -> deque[float]:
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        return hits

    def hit(self, key: str) -> int | None:
        """Count a request; returns the seconds to wait when the limit is reached."""
        now = time.monotonic()
        if len(self._hits) >= _PRUNE_THRESHOLD:
            for other in list(self._hits):
                if not self._recent(other, now):
                    del self._hits[other]
        hits = self._recent(key, now)
        if len(hits) >= self.limit:
            return max(1, round(hits[0] + self.window - now))
        hits.append(now)
        return None

    def clear(self) -> None:
        self._hits.clear()


public_limiter = RateLimiter()
