"""Who reads which issue: pure functions over what the backup says.

In Jira two things say it, and both have to let somebody in: the permission to browse the
project, and the security level of the issue when it has one. Each names people, groups and roles,
who are the same for every issue, and the reporter, the assignee or whoever a field of the issue
names, who are not: so it is asked of each issue (:meth:`Access.readers`).

Before both, somebody has to be able to log in: whoever has no access to an application of Jira
reads nothing, whatever names them (``people.Entrance``). It is asked where a holder becomes
people, and nowhere else: :meth:`Access.holder` and :meth:`Access.in_issue`.

As in :mod:`syna.atlassian_import.access`, what is not understood grants nobody anything.
"""

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from syna.atlassian_import.access import EVERYONE, NOBODY, Kept, PlaceAccess, Readers, named
from syna.atlassian_import.model import Field, Holder, HolderKind, Issue, Project

BROWSE = "BROWSE_PROJECTS"
EDIT = "EDIT_ISSUES"
ADMINISTER = "ADMINISTER_PROJECTS"
SEE_WATCHERS = "VIEW_VOTERS_AND_WATCHERS"

K = HolderKind
# Who they are depends on the issue.
_OF_THE_ISSUE = frozenset({K.REPORTER, K.ASSIGNEE, K.USER_FIELD, K.GROUP_FIELD})


@dataclass(frozen=True, slots=True)
class Who:
    """The people a list of holders names together: the same for all issues, and those an issue
    names."""

    always: Readers
    by_issue: tuple[Holder, ...] = ()

    def of(self, issue: Issue, access: "Access") -> Readers:
        found = self.always
        for holder in self.by_issue:
            found |= access.in_issue(holder, issue)
        return found


class Access:
    """Of one project."""

    def __init__(
        self,
        project: Project,
        groups: Mapping[str, frozenset[str]],
        fields: Iterable[Field] = (),
        *,
        entering: frozenset[str],
        entrance_told: bool = True,
        opened: bool = False,
    ) -> None:
        """``entering``: who may log in (``People.entering``); ``entrance_told``: whether the
        backup says who may. ``opened``: the admin said that everybody browsed it, where the
        backup does not say who did (:attr:`untold`). Who reads an issue with a level is still
        for the level."""
        self.project = project
        self.groups = groups
        self._entering = Readers(entering)
        self._roles: dict[str, Readers] = {}
        self._role_names: dict[str, str] = {}
        for actor in project.roles:
            self._role_names[actor.role_id] = actor.role_name
            self._roles[actor.role_id] = self._roles.get(actor.role_id, NOBODY) | self.holder(
                actor.holder
            )
        # A list whose options are the names of groups says who reads an issue, too.
        self._options = {
            field.id: {option["id"]: option["name"] for option in field.options}
            for field in fields
            if field.options
        }
        self.browse = self.granted(BROWSE)
        # The backup names only groups here, and not who is in them, or does not say who may
        # log in at all: then an application is somebody unknown, too.
        self.untold = not self._somebody(self.browse.always) and any(
            holder.kind not in _OF_THE_ISSUE
            if not entrance_told
            else holder.kind is K.GROUP and holder.value not in groups
            for holder in self.browsing()
        )
        # Read there by anyone, also without logging in: here by who could, since nothing of an
        # import is public.
        self.public = any(holder.kind is K.ANONYMOUS for holder in self.browsing())
        self.chosen = opened and self.untold
        if self.chosen:
            self.browse = Who(EVERYONE)
        self._levels = {level.id: self.who(level.holders) for level in project.security_levels}
        # The same people again and again: one object for them, which is what is kept and sent.
        self._same: dict[Readers, Readers] = {}
        self._found: dict[tuple[Any, ...], Readers] = {}
        self._asked = tuple(
            dict.fromkeys(
                holder.value
                for who in (self.browse, *self._levels.values())
                for holder in who.by_issue
                if holder.kind in (K.USER_FIELD, K.GROUP_FIELD) and holder.value
            )
        )

    def _in(self, found: Readers) -> Readers:
        """Those of them who may log in. Everybody stays everybody: of them, ``People`` gives an
        account to nobody else."""
        return found if found.everyone else found & self._entering

    def _somebody(self, readers: Readers) -> bool:
        return bool(self._entering if readers.everyone else readers)

    def browsing(self) -> Iterator[Holder]:
        """Who may browse, with those in a role in the place of the role."""
        for grant in self.project.grants:
            if grant.permission != BROWSE:
                continue
            if grant.holder.kind is not K.PROJECT_ROLE:
                yield grant.holder
                continue
            for actor in self.project.roles:
                if actor.role_id == grant.holder.value:
                    yield actor.holder

    def who(self, holders: Iterable[Holder]) -> Who:
        always, by_issue = NOBODY, []
        for holder in holders:
            if holder.kind in _OF_THE_ISSUE:
                by_issue.append(holder)
            else:
                always |= self.holder(holder)
        return Who(always, tuple(dict.fromkeys(by_issue)))

    def holder(self, holder: Holder) -> Readers:
        """The people of one holder that does not depend on an issue."""
        if holder.kind is K.PROJECT_ROLE:
            return self._roles.get(holder.value or "", NOBODY)
        if holder.kind is K.PROJECT_LEAD:
            lead = self.project.lead
            return self._in(Readers(frozenset({lead}))) if lead else NOBODY
        if holder.kind in _OF_THE_ISSUE:
            return NOBODY
        return self._in(named((holder,), self.groups))

    def granted(self, permission: str) -> Who:
        return self.who(g.holder for g in self.project.grants if g.permission == permission)

    def in_issue(self, holder: Holder, issue: Issue) -> Readers:
        """The people a holder names in this issue."""
        if holder.kind is K.REPORTER:
            keys = [issue.reporter]
        elif holder.kind is K.ASSIGNEE:
            keys = [issue.assignee]
        else:
            value = issue.fields.get(holder.value or "")
            keys = value if isinstance(value, list) else [value]
            if holder.kind is K.GROUP_FIELD:
                names = self._options.get(holder.value or "", {})
                members = (
                    self.groups.get(names.get(one, one), frozenset())
                    for one in keys
                    if isinstance(one, str)
                )
                return self._in(Readers(frozenset().union(*members)))
        return self._in(Readers(frozenset(key for key in keys if isinstance(key, str) and key)))

    def readers(self, issue: Issue) -> Readers:
        """Who reads the issue. A level the project does not know keeps it from everybody."""
        key = (
            issue.security_level_id,
            issue.reporter,
            issue.assignee,
            *(repr(issue.fields.get(field)) for field in self._asked),
        )
        found = self._found.get(key)
        if found is None:
            found = self.browse.of(issue, self)
            if issue.security_level_id is not None:
                level = self._levels.get(issue.security_level_id)
                found &= level.of(issue, self) if level is not None else NOBODY
            found = self._found[key] = self._same.setdefault(found, found)
        return found

    def place(self, readers: Iterable[Readers]) -> PlaceAccess:
        """Who is let in the project: whoever reads any of its issues, and whoever browses it
        whatever is in it. ``readers``: of all its issues."""
        viewers = self.browse.always
        for one in readers:
            viewers |= one
        return PlaceAccess(
            viewers=viewers,
            # Who edits only what they reported, or only what is theirs, reads here: a role is
            # for everything a project has.
            editors=viewers & self.granted(EDIT).always,
            admins=viewers & self.granted(ADMINISTER).always,
            told=not self.chosen,
        )

    def names(self, holders: Iterable[Holder]) -> tuple[list[str], list[str]]:
        """The people, by key, and the groups and roles, by name, to show whom it was for."""
        people: dict[str, None] = {}
        groups: dict[str, None] = {}
        for holder in holders:
            if holder.kind is K.USER and holder.value:
                people[holder.value] = None
            elif holder.kind is K.PROJECT_LEAD and self.project.lead:
                people[self.project.lead] = None
            elif holder.kind is K.GROUP and holder.value:
                groups[holder.value] = None
            elif holder.kind is K.PROJECT_ROLE and holder.value:
                groups[self._role_names.get(holder.value, holder.value)] = None
        return list(people), list(groups)

    def holders_of(self, issue: Issue | None) -> tuple[Holder, ...]:
        """Those that say who reads an issue: of its level, or of the project."""
        if issue is not None and issue.security_level_id is not None:
            for level in self.project.security_levels:
                if level.id == issue.security_level_id:
                    return level.holders
        return tuple(g.holder for g in self.project.grants if g.permission == BROWSE)


__all__ = ["EVERYONE", "NOBODY", "Access", "Kept", "Readers", "Who"]
