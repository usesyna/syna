"""Requests per client address on the public endpoints, over a sliding window.

The limiter is the shared one of ``syna.ratelimit``, re-exported here.
"""

from syna.ratelimit import RateLimiter

__all__ = ["REQUESTS_PER_WINDOW", "WINDOW_SECONDS", "RateLimiter", "public_limiter"]

REQUESTS_PER_WINDOW = 120
WINDOW_SECONDS = 60.0

public_limiter = RateLimiter(REQUESTS_PER_WINDOW, WINDOW_SECONDS)
