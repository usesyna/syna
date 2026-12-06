"""Routing rules: where the new items of a connection go.

The rules of a connection are tried by position and the first whose conditions
match an item decides its workspace, project, level and audience. What no rule
takes goes to the connection's own target, or waits as an unrouted item in the
connection's workspace when it has none (an instance connection). A connection
without rules writes exactly as before.

Routing only places new items: an item already imported keeps its place, and an
item whose parent was imported goes where its parent went, at the stricter level
of the two, as long as the connection may still file there and the author of the
rule that takes it administers that project at that level; one whose parent is
not imported yet waits for it until it arrives or a person files it. What waits
keeps the level and the privacy its rule asks for, wherever it waits. A parent the
source marks as a scope (a repository, a channel) is no item: nothing waits for it,
and its items go where their own rules send them. An item that waits is filed in the workspace it
waits in or nowhere, and what the source restricts never leaves the connection's
workspace through a rule (see ``syna.connections.engine.Writer``).

A rule files with the access of its author: they must manage the connection,
administer the target project and be cleared for its level, never below the
level of the connection, checked when the rule is saved
(``syna.connections.rules``) and here in every transaction that writes. An author
who lost that access pauses the rule with the reason. What a pending or paused
rule takes waits as unrouted instead of falling through to a later rule, so it
never reaches people the rule did not mean: a pending rule's in the workspace it files
into, for its admins to see before they accept it; a paused rule's in the workspace of
the connection, released to the rule only once it is saved again, as is what it held
elsewhere once it is removed. An admin sees what waits where a rule holds it only while
that rule may still send it there.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Self

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events, permissions
from syna.auth.models import User
from syna.auth.principal import Principal, principal_of_user
from syna.connections.errors import Sentence
from syna.connections.models import (
    Connection,
    ConnectionScope,
    RoutedItem,
    RouteState,
    RouteVia,
    RoutingRule,
    UnroutedItem,
)
from syna.memory.content import SourceItem
from syna.memory.models import MemoryItem
from syna.permissions import Role
from syna.workspaces.models import ConfidentialityLevel

#: Values one condition may list, and fields one rule may test.
MAX_VALUES = 50
MAX_FIELDS = 20

Pattern = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
FieldName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
Values = Annotated[list[Pattern], Field(max_length=MAX_VALUES)]


class RouteConditions(BaseModel):
    """What an item must have for a rule to take it.

    Every condition given must hold; within one, any of its values will do. Values
    ignore case and ``*`` stands for any text (``syna-*``). A rule without conditions
    takes every item that reaches it.
    """

    model_config = ConfigDict(extra="forbid")

    labels: Values = Field(default_factory=list, description="Any of these labels.")
    item_types: Values = Field(
        default_factory=list, description="Any of these item types, such as issue or comment."
    )
    authors: Values = Field(
        default_factory=list,
        description=(
            "The name or id of the author in the source: who opened an issue, who sent a mail."
        ),
    )
    fields: dict[FieldName, Values] = Field(
        default_factory=dict,
        max_length=MAX_FIELDS,
        description=(
            "A field the source describes the item with (repository, channel, mailbox, "
            "project...) and the values it may have."
        ),
    )
    text_contains: Pattern | None = Field(
        default=None, description="In the title or the text, ignoring case; no wildcard."
    )


@dataclass(frozen=True, slots=True)
class Glob:
    """A value with ``*`` for any text, matched without backtracking.

    The literal parts are found left to right, each at its first place after the one
    before, which is enough when ``*`` is the only wildcard: a match takes time linear
    in the parts times the text, whatever the pattern.
    """

    parts: tuple[str, ...]

    @classmethod
    def of(cls, pattern: str) -> Self:
        return cls(tuple(pattern.casefold().split("*")))

    def fullmatch(self, text: str) -> bool:
        if len(self.parts) == 1:
            return text == self.parts[0]
        first, *middle, last = self.parts
        if len(text) < len(first) + len(last) or not text.startswith(first):
            return False
        end = len(text) - len(last)
        if not text.endswith(last):
            return False
        position = len(first)
        for part in middle:
            found = text.find(part, position, end)
            if found < 0:
                return False
            position = found + len(part)
        return True


def field_texts(value: Any) -> list[str]:
    """What a field of the source holds, as the texts a condition compares, folded."""
    if isinstance(value, bool):
        return ["true" if value else "false"]
    if isinstance(value, str | int | float):
        return [str(value).casefold()]
    if isinstance(value, list):
        return [
            text
            for element in value
            if not isinstance(element, list | dict)
            for text in field_texts(element)
        ]
    return []


def _any(patterns: tuple[Glob, ...], texts: list[str]) -> bool:
    return any(pattern.fullmatch(text) for pattern in patterns for text in texts)


@dataclass(frozen=True, slots=True)
class Matcher:
    """The conditions of a rule, compiled once per run."""

    labels: tuple[Glob, ...]
    item_types: tuple[Glob, ...]
    authors: tuple[Glob, ...]
    fields: tuple[tuple[str, tuple[Glob, ...]], ...]
    text: str | None

    @classmethod
    def of(cls, conditions: RouteConditions | Mapping[str, Any]) -> Self:
        """Raises ``ValidationError`` for conditions that cannot be read."""
        if not isinstance(conditions, RouteConditions):
            conditions = RouteConditions.model_validate(conditions)

        def compiled(values: list[str]) -> tuple[Glob, ...]:
            return tuple(Glob.of(value) for value in values)

        return cls(
            labels=compiled(conditions.labels),
            item_types=compiled(conditions.item_types),
            authors=compiled(conditions.authors),
            fields=tuple((name, compiled(values)) for name, values in conditions.fields.items()),
            text=conditions.text_contains.casefold() if conditions.text_contains else None,
        )

    def matches(self, item: SourceItem) -> bool:
        if self.labels and not _any(self.labels, [label.casefold() for label in item.labels]):
            return False
        if self.item_types and not _any(self.item_types, [item.type.casefold()]):
            return False
        if self.authors:
            author = item.author
            names = (
                [value for value in (author.name, author.external_id) if value] if author else []
            )
            if not _any(self.authors, [name.casefold() for name in names]):
                return False
        for name, patterns in self.fields:
            if not _any(patterns, field_texts(item.metadata.get(name))):
                return False
        text = f"{item.title or ''}\n{item.body}"
        return self.text is None or self.text in text.casefold()


# --- Destinations -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Destination:
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    level_rank: int
    audience_id: uuid.UUID | None
    via: RouteVia
    rule_id: uuid.UUID | None = None
    # Who files with it: the author of its rule; None for the connection's own target.
    author_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class Hold:
    """No destination yet: the item waits, unrouted, in this workspace.

    ``awaiting_parent``: the item names a parent the connection has not imported yet; it
    waits for it, or for a person who files it.
    ``level_rank`` and ``private``: the lowest level it may be filed at and whether only
    the owner of the connection may file it, as what held it says; the item keeps them.
    """

    workspace_id: uuid.UUID
    rule_id: uuid.UUID | None = None
    awaiting_parent: bool = False
    level_rank: int | None = None
    private: bool = False


@dataclass(frozen=True, slots=True)
class _Loaded:
    id: uuid.UUID
    # None when its conditions cannot be read: it takes every item, and holds them.
    matcher: Matcher | None
    # None while it cannot file: pending, paused, or its project is in the trash.
    destination: Destination | None
    # Where what it takes waits meanwhile, at its level and privacy.
    hold: Hold


def privacy_problem(rule: RoutingRule, connection: Connection) -> Sentence | None:
    """A rule that would publish what a private personal connection keeps for its owner."""
    if connection.audience_id is not None and rule.audience_id is None:
        return Sentence(
            "connection.rule.not_private",
            "Paused because the connection keeps what it imports private and this rule "
            "would share it with the project.",
        )
    return None


async def rule_problem(
    session: AsyncSession, rule: RoutingRule, connection: Connection
) -> Sentence | None:
    """Why the rule can no longer file what it takes, or None.

    Its author must still manage the connection the items come from, and still
    administer the project they go to at the rule's level: losing either pauses it.
    """
    if rule.project_id is None:
        return Sentence(
            "connection.rule.project_gone", "Paused because its project no longer exists."
        )
    if connection.level_rank is not None and rule.level_rank < connection.level_rank:
        # The connection went up a level since the rule was saved.
        return Sentence(
            "connection.rule.below_connection_level",
            "Paused because it files below the level of the connection.",
        )
    problem = privacy_problem(rule, connection)
    if problem is not None:
        return problem
    active = rule.created_by_id is not None and await session.scalar(
        select(User.is_active).where(User.id == rule.created_by_id)
    )
    if not active:
        return _cannot_file()
    assert rule.created_by_id is not None
    author = await principal_of_user(session, rule.created_by_id)
    if not await _manages(session, author, connection):
        return Sentence(
            "connection.rule.author_cannot_manage",
            "Paused because its author no longer manages the connection.",
        )
    access = await permissions.get_project_access(session, author, rule.project_id)
    if (
        access is None
        or not access.role.at_least(Role.ADMIN)
        or access.clearance_rank < rule.level_rank
    ):
        return _cannot_file()
    return None


def _cannot_file() -> Sentence:
    return Sentence(
        "connection.rule.author_cannot_file",
        "Paused because its author can no longer file into the target project at this level.",
    )


async def _manages(session: AsyncSession, author: Principal, connection: Connection) -> bool:
    """Whether the author of a rule still manages the connection, as the service decides."""
    from syna.connections import service  # The service imports the engine, which imports this.

    try:
        await service.get_connection(session, author, connection.id, manage=True)
    except HTTPException:
        return False
    return True


async def audit(
    session: AsyncSession,
    connection: Connection,
    rule: RoutingRule,
    verb: str,
    **metadata: Any,
) -> None:
    """Record a change of a rule in the workspace of the connection and in the one it targets."""
    for workspace_id in dict.fromkeys((connection.workspace_id, rule.workspace_id)):
        await events.emit(
            session,
            f"connection.rule_{verb}",
            workspace_id=workspace_id,
            target_type="connection",
            target_id=connection.id,
            metadata={
                "rule_id": rule.id,
                "connector": connection.connector_key,
                "project_id": rule.project_id,
                "level_rank": rule.level_rank,
                **metadata,
            },
        )


async def pause_rule(
    session: AsyncSession, connection: Connection, rule: RoutingRule, sentence: Sentence
) -> None:
    """Stop a rule from filing: what it takes waits as unrouted until someone fixes it.

    What it held in another workspace goes back to the connection's: nobody there files
    what the rule may no longer send, until someone who manages the connection saves it
    again."""
    rule.state = RouteState.PAUSED
    rule.state_message = sentence.text
    rule.state_message_code = sentence.code
    await session.flush()
    await session.execute(
        update(UnroutedItem)
        .where(
            UnroutedItem.rule_id == rule.id,
            UnroutedItem.workspace_id != connection.workspace_id,
        )
        .values(workspace_id=connection.workspace_id, home=True)
    )
    await audit(session, connection, rule, "pause", reason=sentence.code)


async def reclaim_holds(session: AsyncSession, connection: Connection, rule: RoutingRule) -> None:
    """What a rule held in another workspace goes back to the connection's before the rule
    goes: nobody files there what no rule may send there any more."""
    await session.execute(
        update(UnroutedItem)
        .where(
            UnroutedItem.rule_id == rule.id,
            UnroutedItem.workspace_id != connection.workspace_id,
            ~UnroutedItem.home,
        )
        .values(workspace_id=connection.workspace_id, home=True)
    )


def default_destination(connection: Connection) -> Destination | None:
    if connection.project_id is None or connection.level_rank is None:
        return None
    return Destination(
        connection.workspace_id,
        connection.project_id,
        connection.level_rank,
        connection.audience_id,
        RouteVia.DEFAULT,
    )


class Routes:
    """The rules of one connection as a run applies them."""

    def __init__(self, connection: Connection, rules: list[_Loaded]) -> None:
        self.connection_id = connection.id
        self.workspace_id = connection.workspace_id
        self.default = default_destination(connection)
        self._levels: dict[uuid.UUID, list[int]] = {}
        self._access: dict[tuple[uuid.UUID, uuid.UUID], Any] = {}
        self.rules = rules
        # Where the connection may file right now: a child follows its parent only there.
        self.destinations = [
            destination
            for destination in (*(rule.destination for rule in rules), self.default)
            if destination is not None
        ]

    @classmethod
    async def load(cls, session: AsyncSession, connection: Connection) -> "Routes | None":
        """The rules, with their authors checked; None when the connection never routed
        anything and writes everything to its own target, as connections always did.

        Once it has, it keeps routing without rules too: what waits, and what follows a
        parent filed elsewhere, still need it.
        """
        rules = list(
            await session.scalars(
                select(RoutingRule)
                .where(RoutingRule.connection_id == connection.id)
                .order_by(RoutingRule.position, RoutingRule.created_at, RoutingRule.id)
            )
        )
        if (
            not rules
            and connection.project_id is not None
            # An instance connection's fallback moves: what it filed may be elsewhere.
            and connection.scope is not ConnectionScope.INSTANCE
        ):
            routed = await session.scalar(
                select(
                    exists().where(RoutedItem.connection_id == connection.id)
                    | exists().where(UnroutedItem.connection_id == connection.id)
                )
            )
            if not routed:
                return None
        loaded = []
        for rule in rules:
            try:
                matcher: Matcher | None = Matcher.of(rule.conditions)
            except ValidationError:
                matcher = None
            destination = None
            if rule.state is not RouteState.PAUSED and matcher is not None:
                # A pending rule is checked too: what it holds waits in its workspace.
                problem = await rule_problem(session, rule, connection)
                if problem is not None:
                    await pause_rule(session, connection, rule, problem)
                elif rule.state is RouteState.ACTIVE and await _project_active(
                    session, rule.workspace_id, rule.project_id
                ):
                    assert rule.project_id is not None
                    destination = Destination(
                        rule.workspace_id,
                        rule.project_id,
                        rule.level_rank,
                        rule.audience_id,
                        RouteVia.RULE,
                        rule.id,
                        rule.created_by_id,
                    )
            # What a rule its author may still file with takes waits where it files; what
            # any other takes waits in the workspace of the connection, until someone who
            # manages the connection saves the rule again.
            authorized = rule.state is not RouteState.PAUSED and matcher is not None
            workspace_id = rule.workspace_id if authorized else connection.workspace_id
            # It keeps the level and the privacy of its rule wherever it waits.
            hold = Hold(
                workspace_id,
                rule.id,
                level_rank=rule.level_rank,
                private=rule.audience_id is not None,
            )
            loaded.append(_Loaded(rule.id, matcher, destination, hold))
        return cls(connection, loaded)

    def match(self, item: SourceItem) -> Destination | Hold:
        """Where the rules send the item, its parent aside: the first that takes it."""
        for rule in self.rules:
            if rule.matcher is None or rule.matcher.matches(item):
                return rule.destination or rule.hold
        return self.default or Hold(self.workspace_id)

    async def decide(self, session: AsyncSession, item: SourceItem) -> Destination | Hold:
        """Where a new item goes.

        A child goes where its parent is, at the stricter of the two places, as long as
        the connection may still file there; it waits with a parent that waits, and for a
        parent not imported yet.
        """
        own = self.match(item)
        if item.parent_external_id is None or item.parent_is_scope:
            return own
        parent = (
            await session.execute(
                select(
                    MemoryItem.workspace_id,
                    MemoryItem.project_id,
                    MemoryItem.level_rank,
                    MemoryItem.audience_id,
                ).where(
                    MemoryItem.connection_id == self.connection_id,
                    MemoryItem.external_id == item.parent_external_id,
                )
            )
        ).one_or_none()
        if parent is not None:
            return await self._follow(session, parent, own)
        held = (
            await session.execute(
                select(
                    UnroutedItem.workspace_id,
                    UnroutedItem.rule_id,
                    UnroutedItem.min_level_rank,
                    UnroutedItem.private,
                ).where(
                    UnroutedItem.connection_id == self.connection_id,
                    UnroutedItem.external_id == item.parent_external_id,
                )
            )
        ).one_or_none()
        if held is not None:
            floor = _highest(held.min_level_rank, own.level_rank)
            if isinstance(own, Hold):
                # The rule that takes the child cannot send it anywhere: it waits where
                # that rule holds it, at the floor of both.
                return Hold(
                    own.workspace_id,
                    own.rule_id,
                    level_rank=floor,
                    private=own.private or held.private,
                )
            # It waits with its parent, at the floor of both.
            return Hold(
                held.workspace_id,
                held.rule_id,
                level_rank=floor,
                private=held.private or _private(own),
            )
        # It waits for its parent with what its own rule asks for.
        return Hold(
            self.workspace_id,
            awaiting_parent=True,
            level_rank=own.level_rank,
            private=_private(own),
        )

    async def _follow(
        self, session: AsyncSession, parent: Any, own: Destination | Hold
    ) -> Destination | Hold:
        """The child goes with its parent, never below the level or outside the privacy its
        own rule asks for, wherever that rule files; it waits with its parent's workspace
        when that place cannot give it either."""
        if isinstance(own, Hold):
            # The rule that takes the child cannot file: it waits, whatever its parent did.
            return own
        allowed = [
            destination
            for destination in self.destinations
            if destination.project_id == parent.project_id
        ]
        same = [*allowed, own] if own.workspace_id == parent.workspace_id else allowed
        level = max(parent.level_rank, own.level_rank, *(place.level_rank for place in same))
        audiences = [parent.audience_id, *(place.audience_id for place in same)]
        audience = next((audience for audience in audiences if audience is not None), None)
        rank = await self._level_from(session, parent.workspace_id, level)
        private = parent.audience_id is not None or own.audience_id is not None
        if not allowed or rank is None or (own.audience_id is not None and audience is None):
            # Nothing the connection may still file with goes there any more, or the
            # parent's workspace has no such level or no audience for the owner alone.
            return Hold(parent.workspace_id, own.rule_id, level_rank=level, private=private)
        authority = await self._authority(session, own, allowed, parent.project_id, rank)
        if authority is None:
            # Nobody who may file there at that level sends it: it waits where its own
            # rule files, for a person, at the level it would have had with its parent.
            return Hold(own.workspace_id, own.rule_id, level_rank=level, private=private)
        return Destination(
            parent.workspace_id,
            parent.project_id,
            rank,
            audience,
            RouteVia.PARENT,
            authority.rule_id,
            authority.author_id,
        )

    async def _authority(
        self,
        session: AsyncSession,
        own: Destination,
        allowed: list[Destination],
        project_id: uuid.UUID,
        rank: int,
    ) -> Destination | None:
        """What files the child with its parent: its own rule, whose author must administer
        the parent's project and be cleared for the level it gets there; for what no rule
        takes, the connection's own target when the parent is there, or a rule into that
        project whose author may file at that level."""
        if own.via is RouteVia.RULE:
            return own if await self._may_file(session, own, project_id, rank) else None
        for place in allowed:
            if place.via is RouteVia.DEFAULT or await self._may_file(
                session, place, project_id, rank
            ):
                return place
        return None

    async def _may_file(
        self, session: AsyncSession, place: Destination, project_id: uuid.UUID, rank: int
    ) -> bool:
        if place.author_id is None:
            return False
        key = (place.author_id, project_id)
        if key not in self._access:
            author = await principal_of_user(session, place.author_id)
            self._access[key] = await permissions.get_project_access(session, author, project_id)
        access = self._access[key]
        return (
            access is not None
            and access.role.at_least(Role.ADMIN)
            and access.clearance_rank >= rank
        )

    async def _level_from(
        self, session: AsyncSession, workspace_id: uuid.UUID, rank: int
    ) -> int | None:
        """The first level of a workspace at or above a rank."""
        if workspace_id not in self._levels:
            self._levels[workspace_id] = sorted(
                await session.scalars(
                    select(ConfidentialityLevel.rank).where(
                        ConfidentialityLevel.workspace_id == workspace_id
                    )
                )
            )
        return next((level for level in self._levels[workspace_id] if level >= rank), None)


def _highest(*levels: int | None) -> int | None:
    return max((level for level in levels if level is not None), default=None)


def _private(place: Destination | Hold) -> bool:
    if isinstance(place, Hold):
        return place.private
    return place.audience_id is not None


async def _project_active(
    session: AsyncSession, workspace_id: uuid.UUID, project_id: uuid.UUID | None
) -> bool:
    """Whether the project and its workspace are out of the trash, locked so that neither
    goes there before what is filed into it now is committed."""
    if project_id is None:
        return False
    return await permissions.lock_active_tenancy(session, workspace_id, project_id)
