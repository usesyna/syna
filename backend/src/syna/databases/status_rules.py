"""Rules on a status: which changes of it are allowed, to whom, and what they ask for.

A status property may keep rules in its configuration (``config["rules"]``). Without them a
status goes from any option to any other. With them it goes only where a rule leads::

    {"id": "aB3dE5fG", "name": "Review", "from": ["<option id>"], "to": "<option id>",
     "when": null, "who": [], "required": [], "set": []}

``from``
    The options it starts from; ``null`` for any. ``"none"`` among them stands for a row
    without a status, as a new one is: such a rule also says where new rows start. Where no
    rule says so, a new row starts in the default option of the property, or in any when it
    has none.
``when``
    ``{"property_id", "option_ids"}``: only the rows with one of these options, such as those
    of one type. A row that no rule is about is not limited.
``who``
    Any of these people, or everyone who edits the row when empty: ``{"kind": "user", "id"}``,
    ``{"kind": "group", "id"}``, ``{"kind": "admins"}`` of the project, ``{"kind": "person",
    "property_id"}`` for who a person property names, ``{"kind": "creator"}`` of the row, and
    ``{"kind": "all", "of": [...]}`` for who is all of those.
``required``
    The properties that are filled in, a box ticked, once the change is written.
``set``
    What is written with the change: ``{"property_id", "value"}``, or ``{"property_id",
    "source"}`` with ``mover`` or ``creator`` for people, ``now`` or ``today`` for dates, or
    the id of another property of the same type.

A status that no rule of the row knows, as after the row changed type, counts as none: the
row starts again. Emptying a status that has rules is never allowed.

The people, the row before the change and the row after it decide: :class:`Moves` is asked by
everything in ``syna.databases`` that writes values (``rows``, ``merging``), so that a change
is judged the same from the API, an agent, a rule, a form, an import or an undo. The rules
belong to the admins of the project: nobody else changes the settings of a status that has
some, its type, or deletes it (:func:`ensure_admin`).
"""

import enum
import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import permissions
from syna.databases.properties import (
    OPTION_TYPES,
    REFERENCE_TYPES,
    STORED,
    Property,
    PropertyType,
    Schema,
    clean_value,
    fits,
    invalid,
    is_empty,
    new_id,
    syncing,
)
from syna.errors import ApiError
from syna.permissions import Principal, ProjectAccess
from syna.workspaces import people
from syna.workspaces.models import Group, GroupMember, Role, Workspace, WorkspaceMember
from syna.workspaces.settings import get_settings

type Json = dict[str, Any]

T = PropertyType
MAX_RULES = 500
MAX_WHO = 200
MAX_REQUIRED = 20
MAX_SET = 10
# In ``from``: a row without a status. No option has this id (``properties.new_id``).
NONE = "none"
_KEYS = frozenset({"id", "name", "from", "to", "when", "who", "required", "set"})
_SETTABLE = STORED - REFERENCE_TYPES - {T.STATUS}
_PEOPLE = ("mover", "creator")
_MOMENTS = ("now", "today")


def rules_of(prop: Property) -> list[Json]:
    return (prop.config.get("rules") or []) if prop.type is T.STATUS else []


def ruled(schema: Schema) -> list[Property]:
    return [prop for prop in schema.active if rules_of(prop)]


# --- Settings ---------------------------------------------------------------


def ensure_admin(access: ProjectAccess, prop: Property, now: Property | None = None) -> None:
    """The settings of a status with rules, before the change or after it, are for admins."""
    if rules_of(prop) or (now is not None and rules_of(now)):
        permissions.ensure_role(access, Role.ADMIN)


def ensure_not_named(schema: Schema, property_id: str) -> None:
    """Deleting or converting a property that a rule names is refused: the rule would ask for
    less, or for something else."""
    for prop in ruled(schema):
        if prop.id == property_id:
            continue
        if named := [rule["name"] for rule in rules_of(prop) if property_id in _named(rule)]:
            raise ApiError(
                409,
                "database.property_in_rules",
                f"The rules of {prop.name} name this property: change them first",
                params={"property": prop.name, "rules": named[:20]},
            )


def _named(rule: Json) -> set[str]:
    """The properties a rule reads or writes."""
    found = {*rule["required"], *(entry["property_id"] for entry in rule["set"])}
    found |= {entry["source"] for entry in rule["set"] if "source" in entry}
    found |= {entry["property_id"] for entry in _flat(rule["who"]) if entry["kind"] == "person"}
    if rule["when"]:
        found.add(rule["when"]["property_id"])
    return found


def _flat(who: Iterable[Json]) -> list[Json]:
    return [one for entry in who for one in (entry["of"] if entry["kind"] == "all" else [entry])]


async def complete_config(
    session: AsyncSession,
    principal: Principal,
    workspace_id: uuid.UUID,
    schema: Schema,
    prop: Property,
    options: list[Json],
    config: Mapping[str, Any],
    previous: Property | None,
) -> Json:
    """The rules of a status, checked, with what they name by id; nothing when it has none.

    Options and properties are given by id or by name. Without ``rules`` in ``config``, those
    of before stay, without the options that are gone."""
    before = rules_of(previous) if previous is not None else []
    status = Property(prop.id, prop.name, T.STATUS, {"options": options})
    if "rules" not in config:
        kept = [rule for rule in map(_pruner(status), before) if rule is not None]
        return {"rules": kept} if kept else {}
    raw = config["rules"]
    if raw is None or raw == []:
        return {}
    if prop.synced:
        raise invalid(f"{prop.name} comes from the source this database follows: it has no rules")
    if not isinstance(raw, list) or len(raw) > MAX_RULES:
        raise invalid(f"rules is a list of at most {MAX_RULES} rules")
    known = {rule["id"]: rule for rule in before}
    cleaned: list[Json] = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise invalid("A rule has a name and says from and to which options it leads")
        cleaned.append(_clean_rule(schema, status, item, known))
    if len({rule["id"] for rule in cleaned}) != len(cleaned):
        raise invalid("Two rules have the same id")
    await _check_people(session, workspace_id, cleaned, before)
    return {"rules": cleaned}


def _pruner(status: Property):
    def prune(rule: Json) -> Json | None:
        if status.option(rule["to"]) is None:
            return None
        if rule["from"] is None:
            return rule
        left = [item for item in rule["from"] if item == NONE or status.option(item)]
        return {**rule, "from": left} if left else None

    return prune


def _clean_rule(
    schema: Schema, status: Property, raw: Mapping[str, Any], known: Mapping[str, Json]
) -> Json:
    if unknown := sorted(set(raw) - _KEYS):
        raise invalid(f"A rule has no {', '.join(unknown)}. It has: {', '.join(sorted(_KEYS))}")
    name = raw.get("name")
    if not isinstance(name, str) or not (name := " ".join(name.split())) or len(name) > 100:
        raise invalid("A rule has a name of 1 to 100 characters")
    before = known.get(str(raw.get("id")))
    if raw.get("id") is not None and before is None:
        raise invalid("Unknown rule id: omit the id to add a rule")
    sources = raw.get("from")
    if sources is not None:
        if not isinstance(sources, list) or not sources:
            raise invalid(f"{name}: from is a list of options, or null for any")
        sources = list(
            dict.fromkeys(NONE if item == NONE else _option(status, item) for item in sources)
        )
    who, given = raw.get("who") or [], raw.get("set") or []
    if before is not None and (_is_hidden(who) or _is_hidden(given)):
        # Who does not know of all these people keeps them as they are.
        who, given = before["who"], before["set"]
    if not isinstance(who, list) or len(who) > MAX_WHO:
        raise invalid(f"{name}: who is a list of at most {MAX_WHO} people, groups or roles")
    return {
        "id": before["id"] if before is not None else new_id(),
        "name": name,
        "from": sources,
        "to": _option(status, raw.get("to")),
        "when": _clean_when(schema, status, name, raw.get("when")),
        "who": [_clean_holder(schema, name, entry) for entry in who],
        "required": _clean_required(schema, status, name, raw.get("required") or []),
        "set": _clean_set(schema, name, given),
    }


def _option(prop: Property, value: Any) -> str:
    return clean_value(prop, value if value is not None else "")


def _property(schema: Schema, name: str, value: Any) -> Property:
    prop = None
    if isinstance(value, str):
        prop = schema.get(value) or schema.by_name_folded(value)
    if prop is None:
        raise invalid(f"{name}: unknown property {value!r}")
    return prop


def _clean_when(schema: Schema, status: Property, name: str, raw: Any) -> Json | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or not isinstance(raw.get("option_ids"), list):
        raise invalid(f"{name}: when is a select property and some of its options")
    prop = _property(schema, name, raw.get("property_id"))
    if prop.type not in OPTION_TYPES or prop.id == status.id:
        raise invalid(f"{name}: when reads another select, multi-select or status property")
    options = list(
        dict.fromkeys(
            _option(Property(prop.id, prop.name, T.SELECT, prop.config), item)
            for item in raw["option_ids"]
        )
    )
    if not options:
        raise invalid(f"{name}: when needs at least one option")
    return {"property_id": prop.id, "option_ids": options}


def _clean_holder(schema: Schema, name: str, raw: Any, *, inside: bool = False) -> Json:
    kind = raw.get("kind") if isinstance(raw, Mapping) else None
    if kind in ("user", "group"):
        try:
            return {"kind": kind, "id": str(uuid.UUID(str(raw.get("id"))))}
        except ValueError:
            raise invalid(f"{name}: a {kind} is given by id") from None
    if kind in ("admins", "creator"):
        return {"kind": kind}
    if kind == "person":
        prop = _property(schema, name, raw.get("property_id"))
        if prop.type is not T.PERSON:
            raise invalid(f"{name}: {prop.name} is not a person property")
        return {"kind": kind, "property_id": prop.id}
    if kind == "all" and not inside:
        of = raw.get("of")
        if not isinstance(of, list) or not 1 < len(of) <= 10:
            raise invalid(f"{name}: all is of 2 to 10 people, groups or roles")
        return {
            "kind": kind,
            "of": [_clean_holder(schema, name, entry, inside=True) for entry in of],
        }
    raise invalid(f"{name}: who is user, group, admins, person, creator or all")


def _clean_required(schema: Schema, status: Property, name: str, raw: Any) -> list[str]:
    if not isinstance(raw, list) or len(raw) > MAX_REQUIRED:
        raise invalid(f"{name}: required is a list of at most {MAX_REQUIRED} properties")
    found = [_property(schema, name, item) for item in raw]
    for prop in found:
        if prop.type not in STORED | {T.TITLE} or prop.id == status.id:
            raise invalid(f"{name}: {prop.name} is not filled in by hand")
    return list(dict.fromkeys(prop.id for prop in found))


def _clean_set(schema: Schema, name: str, raw: Any) -> list[Json]:
    if not isinstance(raw, list) or len(raw) > MAX_SET:
        raise invalid(f"{name}: set is a list of at most {MAX_SET} values")
    cleaned = []
    for item in raw:
        if not isinstance(item, Mapping):
            raise invalid(f"{name}: a value to set names its property")
        prop = _property(schema, name, item.get("property_id"))
        if prop.type not in _SETTABLE or prop.synced:
            raise invalid(f"{name}: {prop.name} cannot be set by a rule")
        source = item.get("source")
        if source is None:
            cleaned.append({"property_id": prop.id, "value": clean_value(prop, item.get("value"))})
            continue
        if source in _PEOPLE or source in _MOMENTS:
            if prop.type is not (T.PERSON if source in _PEOPLE else T.DATE):
                raise invalid(f"{name}: {prop.name} cannot take {source}")
        else:
            other = _property(schema, name, source)
            if other.type is not prop.type or other.type in OPTION_TYPES or other.id == prop.id:
                raise invalid(f"{name}: {prop.name} cannot take the value of {other.name}")
            source = other.id
        cleaned.append({"property_id": prop.id, "source": source})
    if len({entry["property_id"] for entry in cleaned}) != len(cleaned):
        raise invalid(f"{name}: a property is set once")
    return cleaned


async def _check_people(
    session: AsyncSession, workspace_id: uuid.UUID, rules: list[Json], before: list[Json]
) -> None:
    """Who a rule newly names is of the workspace; whom it named already may have left."""
    for kind, column, where in (
        ("user", WorkspaceMember.user_id, WorkspaceMember.workspace_id == workspace_id),
        ("group", Group.id, Group.workspace_id == workspace_id),
    ):
        new = _ids(rules, kind) - _ids(before, kind)
        if new and new - set(await session.scalars(select(column).where(where, column.in_(new)))):
            raise invalid(f"A rule names a {kind} that is not of this workspace")


def _ids(rules: Iterable[Json], kind: str) -> set[uuid.UUID]:
    found = {
        uuid.UUID(entry["id"])
        for rule in rules
        for entry in _flat(rule["who"])
        if entry["kind"] == kind
    }
    if kind == "user":
        found |= {uuid.UUID(user) for rule in rules for user in _set_people(rule)}
    return found


def _set_people(rule: Json) -> list[str]:
    """The people a rule writes: in the values it sets, only a person property holds ids."""
    return [
        item
        for entry in rule["set"]
        if isinstance(entry.get("value"), list)
        for item in entry["value"]
        if _is_id(item)
    ]


def _is_id(value: Any) -> bool:
    try:
        return isinstance(value, str) and len(value) == 36 and bool(uuid.UUID(value))
    except ValueError:
        return False


def _is_hidden(entries: Any) -> bool:
    return isinstance(entries, list) and any(
        isinstance(entry, Mapping) and (entry.get("hidden") or _is_hidden(entry.get("of")))
        for entry in entries
    )


async def visible(
    session: AsyncSession, principal: Principal, workspace_id: uuid.UUID, prop: Property
) -> Property:
    """The property without the people its rules name that the reader may not know of. Saved
    back with these marks, a rule keeps whom it named."""
    named = _ids(rules_of(prop), "user")
    known = await people.seen(session, principal, workspace_id) if named else None
    if known is None or named <= known:
        return prop
    away = {str(user_id) for user_id in named - known}

    def holder(entry: Json) -> Json:
        if entry["kind"] == "all":
            return {**entry, "of": [holder(one) for one in entry["of"]]}
        return {"kind": "user", "id": None, "hidden": True} if entry.get("id") in away else entry

    def value(entry: Json) -> Json:
        held = entry.get("value")
        if not isinstance(held, list) or not away & {item for item in held if _is_id(item)}:
            return entry
        return {**entry, "value": [item for item in held if item not in away], "hidden": True}

    rules = [
        {**rule, "who": [*map(holder, rule["who"])], "set": [*map(value, rule["set"])]}
        for rule in rules_of(prop)
    ]
    return Property(
        prop.id,
        prop.name,
        prop.type,
        {**prop.config, "rules": rules},
        prop.deleted_at,
        prop.on_page,
        prop.synced,
    )


def copied(prop: Json) -> Json:
    """The property of a template, which names nobody: what was for some people or groups is
    for the admins of the project made from it."""
    rules = (prop.get("config") or {}).get("rules")
    if prop.get("type") != T.STATUS or not rules:
        return prop

    def named(entry: Json) -> bool:
        return any(one["kind"] in ("user", "group") for one in _flat([entry]))

    kept = []
    for rule in rules:
        who = [entry for entry in rule["who"] if not named(entry)]
        kept.append(
            {
                **rule,
                "who": who if who or not rule["who"] else [{"kind": "admins"}],
                "set": [entry for entry in rule["set"] if not _set_people({"set": [entry]})],
            }
        )
    return {**prop, "config": {**prop["config"], "rules": kept}}


# --- Changes ----------------------------------------------------------------


# The codes of a change that the rules refuse.
REFUSALS = frozenset(
    {
        "database_row.move_not_allowed",
        "database_row.move_not_yours",
        "database_row.move_incomplete",
    }
)


class MoveState(enum.StrEnum):
    ALLOWED = "allowed"
    # A rule leads there for this person once some properties are filled in.
    INCOMPLETE = "incomplete"
    # A rule leads there for other people.
    NOT_YOURS = "not_yours"
    NO_RULE = "no_rule"


@dataclass(frozen=True, slots=True)
class Verdict:
    state: MoveState
    rule: Json | None = None
    missing: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return self.state is MoveState.ALLOWED


@dataclass(frozen=True, slots=True)
class Mover:
    """Who changes a row, as the rules see them."""

    user_id: uuid.UUID | None
    admin: bool = False
    groups: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class RowChange:
    """A row before a change and after it; ``before`` is empty for a new one."""

    before: Mapping[str, Any]
    after: Mapping[str, Any]
    title: str
    creator_id: uuid.UUID | None
    row_id: uuid.UUID | None = None
    # The rows and files among those the row links to that the person reads: the others do not
    # count as filled in, or the answer would tell of them. None when all are.
    readable: Collection[str] | None = None


@dataclass(frozen=True, slots=True)
class Move:
    property_id: str
    option_id: str
    verdict: Verdict


async def mover_of(session: AsyncSession, principal: Principal, access: ProjectAccess) -> Mover:
    """The person behind a change. A run of an agent has the access of the admin who set it up,
    but it moves a row for who asked for it, and never as an admin."""
    if principal.agent_account_id is not None:
        if principal.asked_by_id is None:
            return Mover(None)
        user_id, admin = principal.asked_by_id, False
    else:
        user_id, admin = principal.user_id, access.role.at_least(Role.ADMIN)
    return Mover(user_id, admin, await _groups(session, access.workspace_id, user_id))


async def _groups(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> frozenset[str]:
    found = await session.scalars(
        select(GroupMember.group_id).where(
            GroupMember.workspace_id == workspace_id,
            GroupMember.user_id == user_id,
            or_(GroupMember.ends_at.is_(None), GroupMember.ends_at > func.statement_timestamp()),
        )
    )
    return frozenset(map(str, found))


def _chosen(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _holds(entry: Json, mover: Mover, change: RowChange) -> bool:
    match entry["kind"]:
        case "all":
            return all(_holds(one, mover, change) for one in entry["of"])
        case "user":
            return mover.user_id is not None and entry["id"] == str(mover.user_id)
        case "group":
            return entry["id"] in mover.groups
        case "admins":
            return mover.admin
        case "creator":
            return mover.user_id is not None and mover.user_id == change.creator_id
        case "person":
            # As it was: nobody names themselves and moves the row in one go.
            values = change.before or change.after
            return mover.user_id is not None and str(mover.user_id) in _chosen(
                values.get(entry["property_id"])
            )
    return False


class Moves:
    """The rules of a database for one person: what they may change in its rows."""

    def __init__(self, schema: Schema, mover: Mover, zone: str = "UTC") -> None:
        self.schema = schema
        self.properties = ruled(schema)
        self.mover = mover
        self.zone = zone

    @classmethod
    async def load(
        cls,
        session: AsyncSession,
        principal: Principal,
        access: ProjectAccess,
        schema: Schema,
        *,
        mover: Mover | None = None,
    ) -> "Moves | None":
        """None where no status has rules, and for what a source writes in its own columns."""
        properties = ruled(schema)
        if not properties or syncing():
            return None
        zone = "UTC"
        if any(
            entry.get("source") == "today"
            for prop in properties
            for rule in rules_of(prop)
            for entry in rule["set"]
        ):
            zone = get_settings(await session.get_one(Workspace, access.workspace_id)).time_zone
        return cls(schema, mover or await mover_of(session, principal, access), zone)

    # --- One status ---

    def _about(self, prop: Property, values: Mapping[str, Any]) -> list[Json]:
        """The rules that are about a row with these values."""
        return [
            rule
            for rule in rules_of(prop)
            if rule["when"] is None
            or set(_chosen(values.get(rule["when"]["property_id"]))) & {*rule["when"]["option_ids"]}
        ]

    def _missing(self, rule: Json, change: RowChange) -> tuple[str, ...]:
        missing = []
        for property_id in rule["required"]:
            prop = self.schema.get(property_id)
            if prop is None:
                continue
            value = change.title.strip() if prop.type is T.TITLE else change.after.get(prop.id)
            if not fits(prop, value):
                value = None
            if prop.type in REFERENCE_TYPES and value and change.readable is not None:
                value = [item for item in value if item in change.readable]
            if is_empty(value) or value is False:
                missing.append(prop.id)
        return tuple(missing)

    def judge(self, prop: Property, change: RowChange, target: str | None) -> Verdict:
        """Whether the status may become ``target``, by which rule, or what is in the way."""
        rules = self._about(prop, change.after)
        if not rules:
            return Verdict(MoveState.ALLOWED)
        start = self._start(prop, rules, change.before.get(prop.id))
        if start == NONE and target is not None and not _starting(rules):
            default = prop.config.get("default_option_id")
            if default is None or target == default:
                return Verdict(MoveState.ALLOWED)
        leading = [
            rule
            for rule in rules
            if rule["to"] == target and (rule["from"] is None or start in rule["from"])
        ]
        if not leading:
            return Verdict(MoveState.NO_RULE)
        theirs = [
            rule
            for rule in leading
            if not rule["who"] or any(_holds(entry, self.mover, change) for entry in rule["who"])
        ]
        if not theirs:
            return Verdict(MoveState.NOT_YOURS, leading[0])
        gaps = [self._missing(rule, change) for rule in theirs]
        for rule, missing in zip(theirs, gaps, strict=True):
            if not missing:
                return Verdict(MoveState.ALLOWED, rule)
        return Verdict(MoveState.INCOMPLETE, theirs[0], gaps[0])

    @staticmethod
    def _start(prop: Property, rules: list[Json], current: Any) -> str:
        if not isinstance(current, str) or prop.option(current) is None:
            return NONE
        known = any(current == rule["to"] or current in (rule["from"] or ()) for rule in rules)
        return current if known else NONE

    # --- A row ---

    def start(self, change: RowChange) -> dict[str, str | None]:
        """Where a new row starts, for each status with rules that was given none. None where
        what the start asks for is not there yet."""
        starts: dict[str, str | None] = {}
        for prop in self.properties:
            if change.after.get(prop.id) is not None:
                continue
            starting = _starting(self._about(prop, change.after))
            if not starting:
                starts[prop.id] = prop.config.get("default_option_id")
                continue
            starts[prop.id] = next(
                (rule["to"] for rule in starting if self.judge(prop, change, rule["to"]).allowed),
                None,
            )
        return starts

    def check(self, change: RowChange) -> Json:
        """Refuse a change the rules do not allow. Returns what they write with it."""
        written: Json = {}
        for prop in self.properties:
            before, after = change.before.get(prop.id), change.after.get(prop.id)
            if before == after:
                continue
            verdict = self.judge(prop, change, after)
            if not verdict.allowed:
                raise self._refused(prop, change, verdict)
            if verdict.rule is not None:
                written |= self._written(verdict.rule, change)
        return written

    def _written(self, rule: Json, change: RowChange) -> Json:
        written: Json = {}
        for entry in rule["set"]:
            prop = self.schema.get(entry["property_id"])
            if prop is None:
                continue
            value = entry.get("value")
            if source := entry.get("source"):
                value = self._sourced(source, change)
            try:
                written[prop.id] = clean_value(prop, value, stored=True)
            except ApiError:
                # An option that is gone: the change is made without it.
                continue
        return written

    def _sourced(self, source: str, change: RowChange) -> Any:
        if source in _PEOPLE:
            person = self.mover.user_id if source == "mover" else change.creator_id
            return [str(person)] if person is not None else []
        if source in _MOMENTS:
            now = datetime.now(UTC)
            if source == "now":
                return now.isoformat()
            return now.astimezone(ZoneInfo(self.zone)).date().isoformat()
        return change.after.get(source)

    def options(self, change: RowChange) -> list[Move]:
        """Where each status with rules may go from here, for the clients that offer it: an
        option no rule leads to is left out. ``change`` is the row as it is, on both sides."""
        moves = []
        for prop in self.properties:
            for option in prop.options:
                if option["id"] == change.before.get(prop.id):
                    continue
                verdict = self.judge(prop, change, option["id"])
                if verdict.state is not MoveState.NO_RULE:
                    moves.append(Move(prop.id, option["id"], verdict))
        return moves

    def _refused(self, prop: Property, change: RowChange, verdict: Verdict) -> ApiError:
        def name(option_id: Any) -> str | None:
            option = prop.option(option_id) if isinstance(option_id, str) else None
            return option["name"] if option else None

        before, after = name(change.before.get(prop.id)), name(change.after.get(prop.id))
        params: Json = {
            "property_id": prop.id,
            "property": prop.name,
            "from": before,
            "to": after,
            "row_id": change.row_id,
            "row": change.title,
        }
        way = f"from {before} to {after}" if before else f"to {after}"
        if verdict.rule is not None:
            params["rule"] = verdict.rule["name"]
        if verdict.state is MoveState.NOT_YOURS:
            return ApiError(
                403,
                "database_row.move_not_yours",
                f"{prop.name}: {params['rule']!r}, {way}, is for other people",
                params=params,
            )
        if verdict.state is MoveState.INCOMPLETE:
            missing = [self.schema.require(property_id) for property_id in verdict.missing]
            params["missing"] = [{"id": item.id, "name": item.name} for item in missing]
            return ApiError(
                422,
                "database_row.move_incomplete",
                f"{prop.name}: fill in {', '.join(item.name for item in missing)} to move {way}",
                params=params,
            )
        standing = replace(change, after={**change.after, prop.id: change.before.get(prop.id)})
        offered = [
            name(move.option_id)
            for move in self.options(standing)
            if move.property_id == prop.id and move.verdict.allowed
        ]
        params["allowed"] = offered
        where = f"it can go to {', '.join(map(str, offered))}" if offered else "it stays there"
        return ApiError(
            409,
            "database_row.move_not_allowed",
            f"{prop.name} cannot be emptied: {where}"
            if after is None
            else f"{prop.name} cannot go {way}: {where}",
            params=params,
        )


def _starting(rules: list[Json]) -> list[Json]:
    return [rule for rule in rules if rule["from"] is not None and NONE in rule["from"]]


def merge(values: Json, written: Mapping[str, Any]) -> None:
    """Put what the rules write in the values of a row."""
    for key, value in written.items():
        if is_empty(value):
            values.pop(key, None)
        else:
            values[key] = value
