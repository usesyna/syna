"""What Jira and Confluence Data Center cost in a year, by the public list of Atlassian.

A small table copied on a day, with where it comes from: the page that shows it says both. It is
the price of the list, not what a company pays: discounts, apps and other products are not in
it. Only what is known is said: what Syna costs to run is asked for, never supposed.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any


@dataclass(frozen=True, slots=True)
class Prices:
    source: str
    # Since when they are asked, and the day this table was copied.
    valid_from: date
    read_on: date
    currency: str
    # Up to how many people, and how much in a year. The last one, 0, is for any number.
    tiers: Mapping[str, tuple[tuple[int, int], ...]]


def _thousands(text: str) -> tuple[tuple[int, int], ...]:
    pairs = (pair.split(":") for pair in text.split())
    return tuple((int(users), int(price) * 1000) for users, price in pairs)


ATLASSIAN = Prices(
    source="https://www.atlassian.com/licensing/future-list-pricing/data-center-pricing/pricing-tables",
    valid_from=date(2026, 2, 17),
    read_on=date(2026, 12, 31),
    currency="USD",
    tiers={
        "jira": _thousands(
            "500:59 1000:100 2000:182 3000:251 4000:319 5000:388 6000:496 7000:570 8000:645 "
            "9000:719 10000:794 15000:868 20000:943 25000:1017 30000:1091 35000:1166 40000:1241 "
            "45000:1314 50000:1389 60000:1594 70000:1820 80000:2044 90000:2263 100000:2479 "
            "110000:2692 120000:2903 130000:3111 140000:3317 150000:3520 0:3723"
        ),
        "confluence": _thousands(
            "500:37 1000:67 2000:127 3000:192 4000:255 5000:319 10000:381 15000:414 20000:447 "
            "25000:481 30000:513 35000:546 40000:580 45000:664 50000:726 60000:848 70000:966 "
            "80000:1082 90000:1197 100000:1309 110000:1419 120000:1528 130000:1635 140000:1742 "
            "150000:1847 0:1952"
        ),
    },
)
NAMES = {"jira": "Jira Data Center", "confluence": "Confluence Data Center"}


def list_price(product: str, users: int, prices: Prices = ATLASSIAN) -> tuple[int, int]:
    """The tier these people are in, 0 for the one without a limit, and what it costs."""
    return next((tier, price) for tier, price in prices.tiers[product] if tier >= users or not tier)


def cost(
    product: str,
    *,
    users: int | None,
    counted: int,
    yearly: float | None = None,
    currency: str = "USD",
    syna_yearly: float | None = None,
) -> dict[str, Any] | None:
    """What the source costs in a year. ``users``: who pays a licence, when somebody said it;
    ``counted``: the active accounts of the backup, taken otherwise. A price somebody gives is
    taken as it is; without one it is that of the list, for both products: a backup holds one,
    so the other is said apart and never added."""
    people = users or counted
    if not people:
        return None
    found: dict[str, Any] = {
        "users": people, "users_said": users is not None, "syna_yearly": syna_yearly,
    }  # fmt: skip
    if yearly is not None:
        mine = {"product": NAMES[product], "tier": None, "listed": False, "yearly": yearly}
        return {**found, "currency": currency, "today": mine, "other": None}
    listed = {}
    for key in NAMES:
        tier, price = list_price(key, people)
        listed[key] = {"product": NAMES[key], "tier": tier, "listed": True, "yearly": price}
    mine = listed.pop(product)
    [other] = listed.values()
    return {
        **found,
        "currency": ATLASSIAN.currency,
        "today": mine,
        "other": other,
        "source": ATLASSIAN.source,
        "valid_from": ATLASSIAN.valid_from.isoformat(),
        "read_on": ATLASSIAN.read_on.isoformat(),
    }
