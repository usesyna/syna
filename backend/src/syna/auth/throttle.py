"""Sign-in throttling.

Failed sign-ins are counted over a sliding window, per email and per client IP
address. Once a counter reaches its limit, further attempts are refused with
429 and a ``Retry-After`` header until old failures leave the window; the
password is not even checked. Every admitted attempt counts as a failure until
it succeeds, so concurrent attempts are limited too. A successful sign-in
clears the email counter.

The counters live in the memory of the API process: with several processes
each one counts on its own, and a restart clears them. That is enough to make
guessing impractical on a single-process deployment; move the counters to a
shared store before scaling out.
"""

import time
from collections import deque
from datetime import timedelta

MAX_FAILURES_PER_EMAIL = 5
MAX_FAILURES_PER_IP = 20
WINDOW = timedelta(minutes=15)

# Above this many tracked keys, expired ones are dropped before adding more.
_PRUNE_THRESHOLD = 10_000


class LoginThrottle:
    def __init__(self) -> None:
        self._failures: dict[tuple[str, str], deque[float]] = {}

    def _keys(self, email: str, ip: str | None) -> list[tuple[tuple[str, str], int]]:
        keys = [(("email", email), MAX_FAILURES_PER_EMAIL)]
        if ip:
            keys.append((("ip", ip), MAX_FAILURES_PER_IP))
        return keys

    def _recent(self, key: tuple[str, str], now: float) -> deque[float]:
        failures = self._failures.get(key)
        if failures is None:
            return deque()
        while failures and now - failures[0] >= WINDOW.total_seconds():
            failures.popleft()
        if not failures:
            del self._failures[key]
        return failures

    def retry_after(self, email: str, ip: str | None) -> int | None:
        """Seconds to wait before the next attempt, or None if one is allowed now."""
        now = time.monotonic()
        waits = []
        for key, limit in self._keys(email, ip):
            failures = self._recent(key, now)
            if len(failures) >= limit:
                # The attempt that frees a slot is the oldest of the last `limit`.
                waits.append(failures[-limit] + WINDOW.total_seconds() - now)
        return max(1, round(max(waits))) if waits else None

    def record_failure(self, email: str, ip: str | None) -> None:
        now = time.monotonic()
        if len(self._failures) >= _PRUNE_THRESHOLD:
            for key in list(self._failures):
                self._recent(key, now)
        for key, _ in self._keys(email, ip):
            self._failures.setdefault(key, deque()).append(now)

    def attempt(self, email: str, ip: str | None) -> int | None:
        """Admit an attempt, or return the seconds to wait as :meth:`retry_after` does.

        An admitted attempt counts as a failure right away, before the password
        is checked, so concurrent attempts cannot all pass the limit. A successful
        one takes it back with :meth:`record_success`.
        """
        wait = self.retry_after(email, ip)
        if wait is None:
            self.record_failure(email, ip)
        return wait

    def record_success(self, email: str, ip: str | None = None) -> None:
        self._failures.pop(("email", email), None)
        if ip and (failures := self._failures.get(("ip", ip))):
            # Take back the failure counted when the attempt was admitted.
            failures.pop()
            if not failures:
                del self._failures[("ip", ip)]

    def clear(self) -> None:
        self._failures.clear()


login_throttle = LoginThrottle()
