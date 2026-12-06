"""Where an item that waits might go, and rules worth adding, from where similar items went.

A suggestion only proposes a destination shown next to an item: it never files it. It
rests on the items of the same connection the caller reads, in the workspace where the
item waits, that share a field of the source with it (the same repository, the same
channel...), and names a project the caller administers there. Its level is never below
the project's own, the level those items have there, or the lowest level the item may be
filed at; a level the caller is not cleared for gives no suggestion. What it quotes (a
field and its value) is data of the source, never instructions.

Patterns are looked up for a whole page of items at once, one query per source and field,
and kept for the request.
"""

import uuid
from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Sequence
from contextlib import aclosing
from dataclasses import dataclass, replace
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.auth.principal import Principal
from syna.connections import rules, service
from syna.connections.models import Connection, RoutingRule
from syna.connections.routing import Matcher, RouteConditions, field_texts
from syna.memory import access as memory_access
from syna.memory.content import SourceItem
from syna.memory.models import MemoryItem, MemoryKind
from syna.permissions import ProjectAccess, Role
from syna.workspaces.models import ConfidentialityLevel, Project

#: Fields of the source that group its items, tried in this order.
GROUP_FIELDS = (
    "repository",
    "project",
    "channel",
    "space",
    "team",
    "mailbox",
    "folder",
    "sender",
    "from",
)
MAX_VALUE = 200
#: Rules suggested for one connection at once.
MAX_RULE_SUGGESTIONS = 5


def group_fields(item: dict[str, Any]) -> dict[str, str]:
    """The fields that group an item, as the source describes it, with their values."""
    metadata = item.get("metadata")
    if not isinstance(metadata, dict):
        return {}
    found = {}
    for name in GROUP_FIELDS:
        value = metadata.get(name)
        if isinstance(value, str) and 0 < len(value.strip()) <= MAX_VALUE:
            found[name] = value.strip()
    return found


@dataclass(frozen=True, slots=True)
class Suggestion:
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    # Why: the items of this field and value already there.
    field: str
    value: str
    count: int


@dataclass(frozen=True, slots=True)
class _Pattern:
    project_id: uuid.UUID
    level_rank: int
    count: int


class Suggester:
    """Suggestions for one caller, within one request."""

    def __init__(self, session: AsyncSession, principal: Principal) -> None:
        self.session = session
        self.principal = principal
        self._patterns: dict[tuple[uuid.UUID, uuid.UUID, str, str], _Pattern | None] = {}
        self._admin: dict[uuid.UUID, ProjectAccess] | None = None
        self._defaults: dict[uuid.UUID, int] = {}
        self._levels: dict[uuid.UUID, list[int]] = {}
        self._manages: dict[uuid.UUID, bool] = {}

    async def _projects(self) -> dict[uuid.UUID, ProjectAccess]:
        """The projects the caller administers: only there can they file."""
        if self._admin is None:
            self._admin = {
                access.project_id: access
                for access in await permissions.list_project_access(self.session, self.principal)
                if access.role.at_least(Role.ADMIN)
            }
        return self._admin

    async def prepare(self, waiting: Sequence[Any]) -> None:
        """Look up the patterns of these items that wait at once: one query per connection,
        workspace and field, whatever the number of values."""
        wanted: dict[tuple[uuid.UUID, uuid.UUID, str], set[str]] = defaultdict(set)
        for one in waiting:
            row = one.item
            if row.restricted or row.awaiting_parent:
                continue
            for field, value in group_fields(row.item).items():
                key = (row.connection_id, row.workspace_id, field, value.casefold())
                if key not in self._patterns:
                    wanted[row.connection_id, row.workspace_id, field].add(value)
        for (connection_id, workspace_id, field), values in wanted.items():
            await self._load(connection_id, workspace_id, field, values)

    async def _load(
        self, connection_id: uuid.UUID, workspace_id: uuid.UUID, field: str, values: set[str]
    ) -> None:
        """Patterns by value as a rule compares it: ignoring case (see ``Glob``)."""
        admin = await self._projects()
        folded = {value.casefold() for value in values}
        # Labelled, so that it is grouped by as selected: the field is a bound parameter.
        found_text = MemoryItem.meta[field].astext
        text = found_text.label("value")
        rows = (
            await self.session.execute(
                memory_access.readable_items(self.principal, workspace_id=workspace_id)
                .with_only_columns(
                    text,
                    MemoryItem.project_id,
                    MemoryItem.level_rank,
                    func.count(),
                )
                .where(
                    MemoryItem.connection_id == connection_id,
                    MemoryItem.kind == MemoryKind.SOURCE,
                    # Narrowed in the database, compared exactly below. lower() there is
                    # casefold() for ASCII text only: text that is not ASCII is compared
                    # below alone, where "Straße" is "STRASSE" as a rule reads it.
                    or_(
                        func.lower(found_text).in_(folded | {value.lower() for value in values}),
                        func.octet_length(found_text) != func.length(found_text),
                    ),
                )
                .group_by(text, MemoryItem.project_id, MemoryItem.level_rank)
            )
        ).all()
        counts: dict[str, Counter[uuid.UUID]] = defaultdict(Counter)
        levels: dict[tuple[str, uuid.UUID], int] = {}
        for found, project_id, level_rank, count in rows:
            value = found.casefold()
            if project_id not in admin or value not in folded:
                continue
            counts[value][project_id] += count
            key = (value, project_id)
            levels[key] = max(levels.get(key, level_rank), level_rank)
        for value in folded:
            ranked = counts[value].most_common(2)
            pattern = None
            if ranked and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
                project_id, count = ranked[0]
                # The highest level those items have there: never below any of them.
                pattern = _Pattern(project_id, levels[value, project_id], count)
            self._patterns[connection_id, workspace_id, field, value] = pattern

    async def _pattern(
        self, connection_id: uuid.UUID, workspace_id: uuid.UUID, field: str, value: str
    ) -> _Pattern | None:
        """The project the caller administers that holds most of the readable items of the
        connection with this value, ignoring case as a rule does, when one does; None on a
        tie."""
        key = (connection_id, workspace_id, field, value.casefold())
        if key not in self._patterns:
            await self._load(connection_id, workspace_id, field, {value})
        return self._patterns[key]

    async def _level(
        self, workspace_id: uuid.UUID, project_id: uuid.UUID, *floors: int
    ) -> int | None:
        """The first level of the workspace at or above the project's own and every floor."""
        if project_id not in self._defaults:
            default = await self.session.scalar(
                select(Project.default_level_rank).where(Project.id == project_id)
            )
            self._defaults[project_id] = default or 0
        if workspace_id not in self._levels:
            self._levels[workspace_id] = sorted(
                await self.session.scalars(
                    select(ConfidentialityLevel.rank).where(
                        ConfidentialityLevel.workspace_id == workspace_id
                    )
                )
            )
        rank = max(self._defaults[project_id], *floors)
        return next((level for level in self._levels[workspace_id] if level >= rank), None)

    async def suggest(
        self,
        connection_id: uuid.UUID,
        workspace_id: uuid.UUID,
        item: dict[str, Any],
        minimum: int = 0,
    ) -> Suggestion | None:
        """Where an item that waits in this workspace might go, and why; None without a
        pattern the caller may follow."""
        for field, value in group_fields(item).items():
            pattern = await self._pattern(connection_id, workspace_id, field, value)
            if pattern is None:
                continue
            suggestion = Suggestion(
                workspace_id, pattern.project_id, pattern.level_rank, field, value, pattern.count
            )
            level = await self.level_for(suggestion, minimum)
            return None if level is None else replace(suggestion, level_rank=level)
        return None

    async def level_for(self, suggestion: Suggestion, floor: int) -> int | None:
        """The level to suggest at or above a floor; None when the caller is not cleared
        for it."""
        level = await self._level(
            suggestion.workspace_id, suggestion.project_id, suggestion.level_rank, floor
        )
        admin = await self._projects()
        if level is None or admin[suggestion.project_id].clearance_rank < level:
            return None
        return level

    async def manages(self, connection: Connection) -> bool:
        """Whether the caller manages the connection: only then can they add a rule to it."""
        if connection.id not in self._manages:
            try:
                await service.get_connection(
                    self.session, self.principal, connection.id, manage=True
                )
            except HTTPException:
                self._manages[connection.id] = False
            else:
                self._manages[connection.id] = True
        return self._manages[connection.id]


@dataclass(frozen=True, slots=True)
class RuleSuggestion:
    conditions: RouteConditions
    suggestion: Suggestion
    # Items that wait which the rule would take.
    waiting: int


def literal(value: str) -> bool:
    """Whether a rule can test for this value alone: ``*`` stands for any text there, and
    the composer reads a comma as a second value."""
    return "*" not in value and "," not in value


async def suggest_rules(
    session: AsyncSession, principal: Principal, connection_id: uuid.UUID
) -> list[RuleSuggestion]:
    """Rules worth adding to a connection, for who manages it: one per field and value
    shared by items that wait, where the items of that value the caller reads already
    are. A new rule is tried after every other: only what no rule takes first counts, and
    every item it would take must agree on where it goes. Nothing is saved. Only in a
    browser session, as what waits that they rest on."""
    permissions.ensure_browser_session(principal)
    connection = await service.get_connection(session, principal, connection_id, manage=True)
    earlier: list[Matcher | None] = []
    for rule in await session.scalars(
        select(RoutingRule)
        .where(RoutingRule.connection_id == connection.id)
        .order_by(RoutingRule.position, RoutingRule.created_at, RoutingRule.id)
    ):
        try:
            earlier.append(Matcher.of(rule.conditions))
        except ValidationError:
            earlier.append(None)  # Unreadable: it takes everything.
    suggester = Suggester(session, principal)

    async def open_items() -> AsyncIterator[tuple[SourceItem, Suggestion | None]]:
        """What a new rule could take among everything that waits, not only the newest,
        with where each item might go."""
        async with aclosing(rules.every_waiting(session, principal, connection.id)) as batches:
            async for batch in batches:
                await suggester.prepare(batch)
                for one in batch:
                    row = one.item
                    if row.restricted or row.awaiting_parent:
                        continue
                    source = SourceItem.model_validate(row.item)
                    if any(rule is None or rule.matches(source) for rule in earlier):
                        continue
                    yield (
                        source,
                        await suggester.suggest(
                            connection.id, row.workspace_id, row.item, one.minimum
                        ),
                    )

    candidates: dict[tuple[str, str], Suggestion] = {}
    async for _, suggestion in open_items():
        if suggestion is not None and literal(suggestion.value):
            candidates.setdefault((suggestion.field, suggestion.value.casefold()), suggestion)
    # Read again rather than kept: what waits may be large. Each candidate counts what it
    # would take, and whether all of it goes to the same place, at the highest level any
    # of it needs. A candidate tests one field for one literal value, which a rule compares
    # ignoring case: an item is matched only against the candidates of the values it holds,
    # looked up by field and folded value, not against every candidate.
    fields = {field for field, _ in candidates}
    taken: Counter[tuple[str, str]] = Counter()
    levels: dict[tuple[str, str], int] = {}
    split: set[tuple[str, str]] = set()
    async for source, found in open_items():
        held = {
            (field, text) for field in fields for text in field_texts(source.metadata.get(field))
        }
        for key in held:
            if key not in candidates or key in split:
                continue
            suggestion = candidates[key]
            if found is None or (found.workspace_id, found.project_id) != (
                suggestion.workspace_id,
                suggestion.project_id,
            ):
                split.add(key)
                continue
            taken[key] += 1
            levels[key] = max(levels.get(key, found.level_rank), found.level_rank)
    agreed = [
        RuleSuggestion(
            RouteConditions(fields={suggestion.field: [suggestion.value]}),
            replace(suggestion, level_rank=levels[key]),
            taken[key],
        )
        for key, suggestion in candidates.items()
        if key not in split and taken[key]
    ]
    result = []
    for found in sorted(agreed, key=lambda one: -one.waiting)[:MAX_RULE_SUGGESTIONS]:
        # A rule never files below the level of the connection.
        level = await suggester.level_for(found.suggestion, connection.level_rank or 0)
        if level is not None:
            result.append(replace(found, suggestion=replace(found.suggestion, level_rank=level)))
    return result
