"""Which people of a backup come in at all, whatever else names them (``people.People``)."""

import uuid
from random import Random

import pytest

from syna.atlassian_import.access import EVERYONE
from syna.atlassian_import.model import Group, Person
from syna.atlassian_import.people import Entrance, People

# Whoever has the last one has no account here yet.
EMAILS = [f"{n}@example.com" for n in range(6)]
ACCOUNTS = {email: uuid.uuid5(uuid.NAMESPACE_DNS, email) for email in EMAILS[:5]}
ENTRANCES = {
    "not said": None,
    "anybody": Entrance(None, asked=True),
    # The reader of Confluence asks it of the people it names; that of Jira does not.
    "confluence": Entrance(frozenset({"enters"}), asked=True),
    "jira": Entrance(frozenset({"may", "enters"})),
}


@pytest.mark.parametrize("which", ENTRANCES)
def test_who_comes_in(which: str) -> None:
    """All the rules at once, against the same said plainly for one address at a time."""
    for seed in range(400):
        _who_comes_in(which, seed)


def _who_comes_in(which: str, seed: int) -> None:
    random, entrance = Random(seed), ENTRANCES[which]
    people = [
        Person(f"k{n}", f"u{n}", f"U{n}", random.choice([*EMAILS, None]), random.random() < 0.6)
        for n in range(8)
    ]
    keys = [one.key for one in people]
    barred = {
        one.key for one in people if not one.active and which != "jira" and random.random() < 0.5
    }
    may = frozenset(random.sample(keys, 4))
    groups = [Group("may", may), *(Group(name, frozenset(), False) for name in ("hand", "enters"))]
    matched = {
        name: {email: ACCOUNTS[email] for email in random.sample(EMAILS[:5], 2)}
        for name in ("hand", "enters")
        if random.random() < 0.7
    }
    unsaid = which == "not said" and all(one.active for one in people[:2]) and seed % 2 == 0
    found = People(people, groups, ACCOUNTS, {}, matched, entrance, barred=barred, unsaid=unsaid)

    def comes(email: str) -> bool:
        having = [one for one in people if one.email == email]
        active = [one.key for one in having if one.active]
        gated = which in ("confluence", "jira")
        said = any(email in matched.get(name, ()) for name in (("enters",) if gated else matched))
        if having and not active and not barred.intersection(one.key for one in having):
            # Who had left: nothing brings them back, but that nobody knows who had.
            return unsaid and said
        # Somebody by themselves: an address of two of them is of neither.
        alone = len(active) == 1 and not unsaid and (which != "jira" or active[0] in may)
        return alone or said

    assert found.accounts(EVERYONE) == {ACCOUNTS[one] for one in EMAILS[:5] if comes(one)}
    assert found.waiting(EVERYONE) == {one for one in EMAILS[5:] if comes(one)}
    assert {found.account(key) for key in found.entering} - {None} == found.accounts(EVERYONE)
