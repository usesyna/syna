"""Who reads what in the source: pure functions over what a backup says.

People are the keys the source gives them, never accounts of Syna: who has one is asked
afterwards (``people``). What is not understood grants nobody anything, so every mistake here
leaves somebody out.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from syna.atlassian_import.model import Content, Grant, Holder, HolderKind, Space

VIEW_SPACE = "VIEWSPACE"
# Of the whole site: what lets somebody use Confluence at all. To administer it is not said to.
USE_SITE = "USECONFLUENCE"
# Any of these writes the pages of a space.
EDIT_SPACE = frozenset({"EDITSPACE", "CREATEEDITPAGE", "EDITBLOG", "CREATEEDITBLOG"})
ADMINISTER_SPACE = frozenset({"SETSPACEPERMISSIONS", "ADMINISTERSPACE"})


@dataclass(frozen=True, slots=True)
class Readers:
    """Some people of the source: these keys, or everybody with an account (who comes without
    one counts as them: nothing of an import is ever public)."""

    keys: frozenset[str] = frozenset()
    everyone: bool = False

    def __and__(self, other: "Readers") -> "Readers":
        if self.everyone:
            return other
        return self if other.everyone else Readers(self.keys & other.keys)

    def __or__(self, other: "Readers") -> "Readers":
        if self.everyone or other.everyone:
            return EVERYONE
        return Readers(self.keys | other.keys)

    def __contains__(self, key: str) -> bool:
        return self.everyone or key in self.keys

    def __bool__(self) -> bool:
        return self.everyone or bool(self.keys)

    def __le__(self, other: "Readers") -> bool:
        return other.everyone or (not self.everyone and self.keys <= other.keys)


NOBODY = Readers()
EVERYONE = Readers(everyone=True)
_ANYONE = (HolderKind.ANONYMOUS, HolderKind.LOGGED_IN)


def named(holders: Iterable[Holder], groups: Mapping[str, frozenset[str]]) -> Readers:
    """The people one list of holders names together: a user, or anybody of a group. The other
    kinds depend on an issue: ``jira.access`` answers for them."""
    keys: set[str] = set()
    for holder in holders:
        if holder.kind in _ANYONE:
            return EVERYONE
        if holder.value is None:
            continue
        if holder.kind is HolderKind.USER:
            keys.add(holder.value)
        elif holder.kind is HolderKind.GROUP:
            keys |= groups.get(holder.value, frozenset())
    return Readers(frozenset(keys))


def granted(
    grants: Iterable[Grant], permissions: Iterable[str], groups: Mapping[str, frozenset[str]]
) -> Readers:
    """Who has any of these permissions."""
    wanted = set(permissions)
    return named((grant.holder for grant in grants if grant.permission in wanted), groups)


@dataclass(frozen=True, slots=True)
class PlaceAccess:
    """Of a space or a project: who reads it and, of them, who writes and who runs it."""

    viewers: Readers
    editors: Readers
    admins: Readers
    # False: the backup does not say who, and an admin said that everybody did.
    told: bool = True


@dataclass(frozen=True, slots=True)
class Kept:
    """Who reads something of a place, as the source has it."""

    readers: Readers
    # The people and the groups named there: only to be shown (``Audience.origin``).
    people: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    # Source keys, best first, of who may share it further.
    owners: tuple[str | None, ...] = field(default=(), compare=False)


def without_account(site: Iterable[Grant]) -> bool:
    """Whether who has no account may use the site at all: where they may not, what a space
    grants them opens it to nobody."""
    return any(
        grant.permission == USE_SITE and grant.holder.kind is HolderKind.ANONYMOUS for grant in site
    )


def of_space(
    space: Space, groups: Mapping[str, frozenset[str]], *, anonymous: bool = False
) -> PlaceAccess:
    """``anonymous``: :func:`without_account`, False also when the backup does not say it."""
    grants = [
        grant
        for grant in space.grants
        if anonymous or grant.holder.kind is not HolderKind.ANONYMOUS
    ]
    # Nobody does anything in a space they may not see.
    viewers = granted(grants, (VIEW_SPACE,), groups)
    return PlaceAccess(
        viewers=viewers,
        editors=viewers & granted(grants, EDIT_SPACE, groups),
        admins=viewers & granted(grants, ADMINISTER_SPACE, groups),
    )


def restricted_to(
    content: Content, mode: str, groups: Mapping[str, frozenset[str]]
) -> Readers | None:
    """Who the page itself is kept for, users and groups of one set together; None when it is
    not. Two sets of the same mode, which Confluence never writes, both apply."""
    kept = None
    for restriction in content.restrictions:
        if restriction.mode == mode:
            these = named(restriction.holders, groups)
            kept = these if kept is None else kept & these
    return kept


def of_page(content: Content, above: Readers, groups: Mapping[str, frozenset[str]]) -> Readers:
    """Who reads a page, from who reads the page above it, or the space at the top of the tree:
    a restriction applies to everything below it, and one below only narrows."""
    own = restricted_to(content, "view", groups)
    return above if own is None else above & own
