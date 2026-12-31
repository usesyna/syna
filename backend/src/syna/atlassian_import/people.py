"""The people of a backup and the accounts of the workspace.

Two questions, never mixed (as in ``syna.slack_import``):

* who wrote something (:meth:`People.author`): the member an admin matched, by address or by
  hand. It gives a name to what they wrote and opens nothing;
* who may read something (:meth:`People.accounts`): only the member whose own account has the
  address the source knows for that person. A person the source had shut out reads nothing.
"""

import uuid
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.atlassian_import.access import USE_SITE, Readers
from syna.atlassian_import.model import Backup, Group, HolderKind, Person
from syna.auth.models import User
from syna.workspaces.models import WorkspaceMember


@dataclass(frozen=True, slots=True)
class Author:
    user_id: uuid.UUID | None
    # As the source writes it: kept on what they wrote when they have no account.
    name: str


UNKNOWN = Author(None, "")


@dataclass(frozen=True, slots=True)
class Entrance:
    """Who may log in to the source at all: a grant that names anybody else opens nothing."""

    # The groups whose people may. None: whoever has an account.
    groups: frozenset[str] | None
    # Whether the reader asked it already: of the people it names, who may not is inactive.
    asked: bool = False

    def dump(self) -> dict[str, Any]:
        groups = None if self.groups is None else sorted(self.groups)
        return {"groups": groups, "asked": self.asked}

    @classmethod
    def read(cls, kept: Mapping[str, Any] | None) -> "Entrance | None":
        """From what :meth:`dump` gave to the analysis; None as :func:`entrance_of`."""
        if kept is None:
            return None
        groups = kept["groups"]
        return cls(None if groups is None else frozenset(groups), kept["asked"])


def entrance_of(backup: Backup) -> Entrance | None:
    """None when the backup does not say it, as that of one space: it knows nobody as shut
    out, and only an admin says who was in its groups."""
    if backup.product == "jira":
        return Entrance(frozenset(backup.entrance()))  # type: ignore[attr-defined]
    holders = [
        grant.holder
        for grant in backup.site_grants()  # type: ignore[attr-defined]
        if grant.permission == USE_SITE
    ]
    if not holders:
        return None
    if any(one.kind in (HolderKind.LOGGED_IN, HolderKind.ANONYMOUS) for one in holders):
        return Entrance(None, asked=True)
    groups = {one.value for one in holders if one.kind is HolderKind.GROUP and one.value}
    return Entrance(frozenset(groups), asked=True)


def barred(backup: Backup) -> frozenset[str]:
    """Of who a reader says is not active, those it only did not find among who may log in:
    unlike who had left, they come in when the admin says by hand that a group that may has
    them."""
    return frozenset(getattr(backup, "barred", tuple)())


def status_assumed(backup: Backup) -> bool:
    """Whether the backup does not say who had left, as that of one space, and took everybody as
    active: only an admin knows, and until they say so nobody it names comes in."""
    return any(one.code == "person.status_assumed" for one in backup.lost())


def address(email: str | None) -> str | None:
    """An address as an account has it: in lower case; None for what is not one."""
    email = (email or "").strip().lower()
    return email if "@" in email and len(email) <= 320 else None


async def accounts_by_address(
    session: AsyncSession, workspace_id: uuid.UUID, emails: Iterable[str] | None = None
) -> dict[str, uuid.UUID]:
    """The members of the workspace by the address of their account, guests left out."""
    members = permissions.workspace_members_with_access(workspace_id).with_only_columns(
        WorkspaceMember.user_id
    )
    found = await session.execute(select(User.email, User.id).where(User.id.in_(members)))
    wanted = None if emails is None else set(emails)
    return {row.email: row.id for row in found if wanted is None or row.email in wanted}


class People:
    def __init__(
        self,
        people: Iterable[Person],
        groups: Iterable[Group],
        by_address: Mapping[str, uuid.UUID],
        chosen: Mapping[str, uuid.UUID],
        matched: Mapping[str, Mapping[str, uuid.UUID]] = MappingProxyType({}),
        entrance: Entrance | None = None,
        *,
        barred: Collection[str] = (),
        unsaid: bool = False,
    ) -> None:
        """``by_address``: the members now. ``chosen``: who the admin said each one is, of those
        who are still members. ``matched``: of the groups the source names without saying who is
        in them, the members the admin said they are, by address. ``entrance``: of
        :func:`entrance_of`. ``barred``: of :func:`barred`. ``unsaid``: :func:`status_assumed`,
        and no admin said that they were still active."""
        self.known = {person.key: person for person in people}
        self._by_username: dict[str, Person] = {}
        for person in self.known.values():
            self._by_username.setdefault(person.username.lower(), person)
        self._chosen = dict(chosen)
        self.unsaid, self.barred = unsaid, frozenset(barred)
        # By key: an address two of them share, or of who had left, says of nobody who they are.
        self._addresses, shut_out = ({}, set()) if unsaid else self._own_addresses()
        self._accounts = {
            key: by_address[email] for key, email in self._addresses.items() if email in by_address
        }
        self.groups: dict[str, frozenset[str]] = {
            group.name: group.members for group in groups if group.known
        }
        # Who is only in those: members the source does not name.
        self._added: list[str] = []
        keys = {account: key for key, account in self._accounts.items()}
        # No group brings back who the source itself had shut out.
        by_hand = [name for name in matched if name not in self.groups]
        for name in by_hand:
            self.groups[name] = frozenset(
                keys[account] if account in keys else self._add(email, account)
                for email, account in matched[name].items()
                if email not in shut_out
            )
        # Who could come in: with an address or without, and those added.
        active = () if unsaid else (key for key, person in self.known.items() if person.active)
        self.entering = self._entering(frozenset(active), entrance, by_hand)
        for key in (self._accounts.keys() | self._addresses.keys()) - self.entering:
            self._accounts.pop(key, None)
            self._addresses.pop(key, None)
        self._added = [key for key in self._added if key in self.entering]
        for name in by_hand:
            self.groups[name] &= self.entering

    def _own_addresses(self) -> tuple[dict[str, str], set[str]]:
        """The address of each one who may come in, and those of who had left. One is first of who
        is active, then of who is only barred."""
        active: dict[str, list[str]] = {}
        barred: dict[str, list[str]] = {}
        left: set[str] = set()
        for key, person in self.known.items():
            email = address(person.email)
            if email is None:
                continue
            if person.active:
                active.setdefault(email, []).append(key)
            elif key in self.barred:
                barred.setdefault(email, []).append(key)
            else:
                left.add(email)
        found = {**barred, **active}
        own = {keys[0]: email for email, keys in found.items() if len(keys) == 1}
        return own, left - found.keys()

    def _entering(
        self, active: frozenset[str], entrance: Entrance | None, by_hand: Collection[str]
    ) -> frozenset[str]:
        def members(names: Iterable[str]) -> frozenset[str]:
            return frozenset().union(*(self.groups.get(name, ()) for name in names))

        if entrance is None or entrance.groups is None:
            return active.union(self._added) | (members(by_hand) & self.barred)
        found = members(entrance.groups) & active.union(self._added, self.barred)
        return found | active if entrance.asked else found

    def _add(self, email: str, account: uuid.UUID) -> str:
        key = f"member:{email}"
        if key not in self._accounts:
            self._accounts[key], self._addresses[key] = account, email
            self._added.append(key)
        return key

    def added(self) -> dict[str, str]:
        """The members the source does not name, who come in by a group: their addresses."""
        return {key: self._addresses[key] for key in self._added}

    def everybody(self) -> Iterator[str]:
        """Everybody there may be among some readers."""
        yield from self.known
        yield from self._added

    def person(self, key_or_username: str | None) -> Person | None:
        if key_or_username is None:
            return None
        return self.known.get(key_or_username) or self._by_username.get(key_or_username.lower())

    def author(self, key: str | None) -> Author:
        if key is None:
            return UNKNOWN
        person = self.known.get(key)
        return Author(self._chosen.get(key), person.name if person else key)

    def account(self, key: str) -> uuid.UUID | None:
        return self._accounts.get(key)

    def address(self, key: str) -> str | None:
        """Where to know them by when they arrive; None for who cannot be told, or was shut
        out."""
        return self._addresses.get(key)

    def accounts(self, readers: Readers) -> set[uuid.UUID]:
        """The members among them. Of everybody, everybody of the source who is one."""
        if readers.everyone:
            return set(self._accounts.values())
        return {self._accounts[key] for key in readers.keys if key in self._accounts}

    def waiting(self, readers: Readers) -> set[str]:
        """The addresses of those among them who are not members yet."""
        keys = self._addresses.keys() if readers.everyone else readers.keys
        return {
            self._addresses[key]
            for key in keys
            if key in self._addresses and key not in self._accounts
        }
