"""Estimated cost of a call, from list prices in US dollars per million tokens.

Models missing here have an unknown cost (``None``) rather than a guessed one.
The estimate ignores discounts and long-context surcharges.
"""

from decimal import Decimal

# model: (input, output)
PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-fable-5-2": (Decimal("8"), Decimal("40")),
    "claude-opus-5-6": (Decimal("4"), Decimal("20")),
    "claude-opus-5-5": (Decimal("4"), Decimal("20")),
    "claude-opus-5": (Decimal("5"), Decimal("25")),
    "claude-opus-4-8": (Decimal("5"), Decimal("25")),
    "claude-sonnet-5-6": (Decimal("2"), Decimal("10")),
    "claude-sonnet-5-5": (Decimal("2"), Decimal("10")),
    "claude-sonnet-5": (Decimal("2"), Decimal("10")),
    "claude-sonnet-4-6": (Decimal("3"), Decimal("15")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    "claude-haiku-4-5": (Decimal("1"), Decimal("5")),
    "text-embedding-3-small": (Decimal("0.02"), Decimal("0")),
    "text-embedding-3-large": (Decimal("0.13"), Decimal("0")),
}

# What a token read from the cache costs, as a part of an input token.
CACHE_READ: dict[str, Decimal] = {
    "claude-fable-5-2": Decimal("0.025"),
    "claude-opus-5-6": Decimal("0.05"),
    "claude-opus-5-5": Decimal("0.05"),
    "claude-sonnet-5-6": Decimal("0.05"),
    "claude-sonnet-5-5": Decimal("0.05"),
}
_CACHE_READ = Decimal("0.1")
# And one written to it, for five minutes.
CACHE_WRITE = Decimal("1.25")

_MILLION = Decimal(1_000_000)


def estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    *,
    cache_read: int = 0,
    cache_written: int = 0,
) -> Decimal | None:
    """``input_tokens`` counts everything sent, with what the cache held and what it took."""
    price = PRICES.get(model)
    if price is None:
        return None
    sent = (
        input_tokens
        - cache_read
        - cache_written
        + cache_read * CACHE_READ.get(model, _CACHE_READ)
        + cache_written * CACHE_WRITE
    )
    return (sent * price[0] + output_tokens * price[1]) / _MILLION
