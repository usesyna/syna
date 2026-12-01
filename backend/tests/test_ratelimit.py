"""The shared sliding-window limiter."""

import pytest

from syna import ratelimit
from syna.messaging import throttle
from syna.ratelimit import RateLimiter
from syna.sharing import limits


def test_a_key_is_admitted_up_to_the_limit_within_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: now)
    limiter = RateLimiter(limit=2, window=10.0)

    assert [limiter.hit("a"), limiter.hit("a")] == [None, None]
    # Refused with the seconds until the oldest hit leaves the window; others are not affected.
    assert limiter.hit("a") == 10
    assert limiter.hit("b") is None

    now = 104.0
    assert limiter.hit("a") == 6
    now = 110.0
    assert limiter.hit("a") is None
    limiter.clear()
    assert limiter.hit("a") is None


def test_waiting_tells_the_wait_without_counting(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 100.0
    monkeypatch.setattr(ratelimit.time, "monotonic", lambda: now)
    limiter = RateLimiter(limit=2, window=10.0)

    assert limiter.waiting("a") is None
    limiter.hit("a")
    assert limiter.waiting("a") is None
    assert limiter.waiting("a") is None
    limiter.hit("a")
    assert limiter.waiting("a") == 10
    now = 110.0
    assert limiter.waiting("a") is None


def test_every_domain_uses_the_same_limiter() -> None:
    assert limits.RateLimiter is RateLimiter
    assert isinstance(limits.public_limiter, RateLimiter)
    assert (limits.public_limiter.limit, limits.public_limiter.window) == (120, 60.0)
    assert isinstance(throttle.posts, RateLimiter)
