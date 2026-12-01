"""Counting what a key does over a sliding window, in the memory of the process.

A :class:`RateLimiter` admits ``limit`` hits per key in ``window`` seconds and
answers the seconds to wait beyond that. The counters live in the API process:
enough for a single process, to be moved to a shared store before scaling out.
The sign-in throttle (``syna.auth.throttle``) counts failures its own way.
"""

import time
from collections import deque

# Above this many tracked keys, idle ones are dropped before adding more.
_PRUNE_THRESHOLD = 10_000


class RateLimiter:
    def __init__(self, limit: int, window: float) -> None:
        self.limit = limit
        self.window = window
        self._hits: dict[str, deque[float]] = {}

    def _recent(self, key: str, now: float) -> deque[float]:
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        return hits

    def hit(self, key: str) -> int | None:
        """Count a hit; returns the seconds to wait when the limit is reached."""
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

    def waiting(self, key: str) -> int | None:
        """The seconds to wait when ``key`` has reached the limit, without counting a hit."""
        if key not in self._hits:
            return None
        now = time.monotonic()
        hits = self._recent(key, now)
        if len(hits) >= self.limit:
            return max(1, round(hits[0] + self.window - now))
        return None

    def clear(self) -> None:
        self._hits.clear()
