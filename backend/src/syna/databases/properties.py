"""Property types: definitions, stored values, text and conversions.

Stored values (``database_rows.values[<property id>]``)
--------------------------------------------------------
=================  ===========================================================
text, url, email,  a non-empty string
phone
number             a JSON number
select, status     an option id
multi_select       a list of option ids
date               ``{"start": "YYYY-MM-DD" | "YYYY-MM-DDTHH:MM:SSZ", "end": same | null}``
checkbox           ``true`` / ``false``
person             a list of user ids
files              a list of attachment ids
relation           a list of row ids of the related database
page               a list of ids of standalone pages (kind ``doc``) of the project
mention            a list that names anything: the id of a page, a row or a database, ``@``
                   and the id of a person, or a day as ``YYYY-MM-DD``
=================  ===========================================================

An empty value is stored as an absent key. ``title`` lives in the page title,
``created_*``, ``last_edited_*`` and ``unique_id`` come from the row and its
page, ``formula``, ``rollup``, ``sub_pages`` and ``pull_requests`` are computed for the
reader.

Everything here is pure: checks that need the database (that a user is a
member, that a row or a file is readable) belong to the service.
"""

import enum
import math
import re
import secrets
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from fastapi import HTTPException, status

from syna.errors import ApiError


class PropertyType(enum.StrEnum):
    BUTTON = "button"
    TITLE = "title"
    TEXT = "text"
    NUMBER = "number"
    SELECT = "select"
    MULTI_SELECT = "multi_select"
    STATUS = "status"
    DATE = "date"
    CHECKBOX = "checkbox"
    URL = "url"
    EMAIL = "email"
    PHONE = "phone"
    PLACE = "place"
    PERSON = "person"
    FILES = "files"
    RELATION = "relation"
    PAGE = "page"
    MENTION = "mention"
    SUB_PAGES = "sub_pages"
    PULL_REQUESTS = "pull_requests"
    ROLLUP = "rollup"
    FORMULA = "formula"
    CREATED_TIME = "created_time"
    CREATED_BY = "created_by"
    LAST_EDITED_TIME = "last_edited_time"
    LAST_EDITED_BY = "last_edited_by"
    UNIQUE_ID = "unique_id"


T = PropertyType
STORED = frozenset(
    {
        T.TEXT,
        T.NUMBER,
        T.SELECT,
        T.MULTI_SELECT,
        T.STATUS,
        T.DATE,
        T.CHECKBOX,
        T.URL,
        T.EMAIL,
        T.PHONE,
        T.PLACE,
        T.PERSON,
        T.FILES,
        T.RELATION,
        T.PAGE,
        T.MENTION,
    }
)
COMPUTED = frozenset({T.FORMULA, T.ROLLUP})
AUTOMATIC = frozenset(
    {T.CREATED_TIME, T.CREATED_BY, T.LAST_EDITED_TIME, T.LAST_EDITED_BY, T.UNIQUE_ID}
)
OPTION_TYPES = frozenset({T.SELECT, T.MULTI_SELECT, T.STATUS})
# Lists of ids; reference types point at content with its own access.
LIST_TYPES = frozenset({T.MULTI_SELECT, T.PERSON, T.FILES, T.RELATION, T.PAGE, T.MENTION})
REFERENCE_TYPES = frozenset({T.FILES, T.RELATION, T.PAGE, T.MENTION})
TEXT_TYPES = frozenset({T.TITLE, T.TEXT, T.URL, T.EMAIL, T.PHONE, T.PLACE})

COLORS = ("default", "gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red")
NUMBER_FORMATS = (
    "number",
    "number_with_commas",
    "percent",
    "dollar",
    "euro",
    "pound",
    "yen",
    "franc",
)
# How a number is drawn: as text, or against a target as a bar or a ring.
NUMBER_LOOKS = ("number", "bar", "ring")
# What a relation between the rows of one database does to the dates: see ``shifting``.
DEPENDENCIES = ("arrows", "overlap", "gap")
STATUS_GROUPS = ("to_do", "in_progress", "complete")
ROLLUP_FUNCTIONS = (
    "count",
    "count_values",
    "count_unique",
    "count_empty",
    "count_not_empty",
    "percent_empty",
    "percent_not_empty",
    "sum",
    "average",
    "median",
    "range",
    "min",
    "max",
    "earliest",
    "latest",
    "date_range",
    "count_checked",
    "count_unchecked",
    "percent_checked",
    "percent_unchecked",
    "show_original",
    "show_unique",
)
MAX_TEXT = 10_000
MAX_URL_LENGTH = 2048
MAX_LIST = 100
MAX_RELATIONS = 500
MAX_OPTIONS = 200
TITLE_ID = "title"


def invalid(detail: str) -> ApiError:
    return ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "database.invalid", detail)


def new_id() -> str:
    return secrets.token_urlsafe(6)


@dataclass(slots=True)
class Property:
    id: str
    name: str
    type: PropertyType
    config: dict[str, Any] = field(default_factory=dict)
    deleted_at: str | None = None
    # When the page of a row shows it: "auto" folds it away when it is empty and there are many.
    on_page: str = "auto"
    # Filled from the source of the database, and by nothing else: see ``synced``.
    synced: bool = False

    @classmethod
    def load(cls, data: Mapping[str, Any]) -> "Property":
        return cls(
            id=data["id"],
            name=data["name"],
            type=PropertyType(data["type"]),
            config=dict(data.get("config") or {}),
            deleted_at=data.get("deleted_at"),
            on_page=data.get("on_page", "auto"),
            synced=bool(data.get("synced")),
        )

    def dump(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "type": self.type.value,
            "config": self.config,
        }
        if self.deleted_at is not None:
            data["deleted_at"] = self.deleted_at
        if self.on_page != "auto":
            data["on_page"] = self.on_page
        if self.synced:
            data["synced"] = True
        return data

    @property
    def options(self) -> list[dict[str, Any]]:
        return self.config.get("options", [])

    def option(self, option_id: str) -> dict[str, Any] | None:
        return next((option for option in self.options if option["id"] == option_id), None)


class Schema:
    """The properties of a database, in order, deleted ones included."""

    def __init__(self, properties: list[dict[str, Any]]) -> None:
        self.all = [Property.load(data) for data in properties]

    def dump(self) -> list[dict[str, Any]]:
        return [prop.dump() for prop in self.all]

    @property
    def active(self) -> list[Property]:
        return [prop for prop in self.all if prop.deleted_at is None]

    def get(self, property_id: str, *, deleted: bool = False) -> Property | None:
        for prop in self.all:
            if prop.id == property_id and (deleted or prop.deleted_at is None):
                return prop
        return None

    def require(self, property_id: str) -> Property:
        prop = self.get(property_id)
        if prop is None:
            raise ApiError(
                status.HTTP_404_NOT_FOUND, "database_property.not_found", "Property not found"
            )
        return prop

    def by_name(self, name: str) -> Property | None:
        return next((prop for prop in self.active if prop.name == name), None)

    @property
    def synced(self) -> bool:
        return any(prop.synced for prop in self.all)

    def has_sub_pages(self) -> bool:
        return any(prop.type is T.SUB_PAGES for prop in self.active)

    def by_name_folded(self, name: str) -> Property | None:
        folded = name.strip().casefold()
        return next((prop for prop in self.active if prop.name.casefold() == folded), None)


# --- Columns filled from a source -------------------------------------------

_syncing: ContextVar[bool] = ContextVar("syncing_database", default=False)


def syncing() -> bool:
    return _syncing.get()


@contextmanager
def writing_synced() -> Iterator[None]:
    """Let the sync of a database write what only its source may."""
    token = _syncing.set(True)
    try:
        yield
    finally:
        _syncing.reset(token)


def ensure_own(prop: Property) -> None:
    if prop.synced and not syncing():
        raise ApiError(
            409,
            "database.synced_value",
            f"{prop.name} comes from the source this database follows: change it there",
        )


def ensure_adds_rows(schema: Schema) -> None:
    if schema.synced and not syncing():
        raise ApiError(
            409,
            "database.synced_rows",
            "The rows of this database come from the source it follows: add it there",
        )


def without_source(properties: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The properties for a copy, which follows no source: people write in all of them."""
    return [{key: value for key, value in data.items() if key != "synced"} for data in properties]


def default_schema() -> list[dict[str, Any]]:
    return [Property(TITLE_ID, "Name", T.TITLE).dump()]


# --- Names and configuration ------------------------------------------------


def clean_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise invalid("A property needs a name")
    if len(cleaned) > 100:
        raise invalid("Property names are limited to 100 characters")
    return cleaned


def _clean_options(
    kind: PropertyType, raw: Any, previous: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise invalid("options must be a list")
    if len(raw) > MAX_OPTIONS:
        raise invalid(f"A property is limited to {MAX_OPTIONS} options")
    known = {option["id"]: option for option in previous}
    options, names = [], set()
    for item in raw:
        if not isinstance(item, Mapping) or not isinstance(item.get("name"), str):
            raise invalid("Each option needs a name")
        name = " ".join(item["name"].split())
        if not name or len(name) > 100:
            raise invalid("Option names have 1 to 100 characters")
        if "," in name:
            raise invalid("Option names cannot contain commas")
        if name.casefold() in names:
            raise invalid(f"The option {name!r} is listed twice")
        names.add(name.casefold())
        option_id = item.get("id")
        if option_id is not None and option_id not in known:
            raise invalid("Unknown option id: omit the id to add an option")
        color = item.get("color", known.get(option_id, {}).get("color", "default"))
        if color not in COLORS:
            raise invalid(f"Colors are {', '.join(COLORS)}")
        option = {"id": option_id or new_id(), "name": name, "color": color}
        if kind is T.STATUS:
            group = item.get("group", known.get(option_id, {}).get("group", "to_do"))
            if group not in STATUS_GROUPS:
                raise invalid(f"Status groups are {', '.join(STATUS_GROUPS)}")
            option["group"] = group
        options.append(option)
    return options


DEFAULT_STATUS_OPTIONS = (
    ("Not started", "default", "to_do"),
    ("In progress", "blue", "in_progress"),
    ("Done", "green", "complete"),
)


# The settings each type takes, for who writes them by hand (the MCP tools): one left out of
# here would be dropped without a word.
CONFIG_KEYS: dict[PropertyType, frozenset[str]] = {
    T.NUMBER: frozenset({"format", "precision", "show_as", "target"}),
    T.SELECT: frozenset({"options"}),
    T.MULTI_SELECT: frozenset({"options"}),
    T.STATUS: frozenset({"options", "default_option_id", "rules"}),
    T.DATE: frozenset({"date_format", "time_format"}),
    T.UNIQUE_ID: frozenset({"prefix"}),
    T.BUTTON: frozenset({"label"}),
    T.PULL_REQUESTS: frozenset({"status_property_id", "opened_option_id", "merged_option_id"}),
    T.FORMULA: frozenset({"expression", "show_as", "target"}),
    T.RELATION: frozenset(
        {
            "database_id",
            "two_way",
            "single",
            "related_property_id",
            "related_property_name",
            "dependency",
            "dependency_date",
        }
    ),
    T.ROLLUP: frozenset(
        {
            "relation_property_id",
            "target_property_id",
            "function",
            "filter",
            "show_as",
            "target",
        }
    ),
}


# Types a model can fill in from the instructions of the property: see ``ai_fill``.
FILLABLE = frozenset(
    {
        T.TEXT,
        T.NUMBER,
        T.SELECT,
        T.MULTI_SELECT,
        T.STATUS,
        T.DATE,
        T.CHECKBOX,
        T.URL,
        T.EMAIL,
        T.PHONE,
    }
)
CONFIG_KEYS |= {
    kind: CONFIG_KEYS.get(kind, frozenset()) | {"ai_prompt", "ai_auto"} for kind in FILLABLE
}
MAX_PROMPT = 2_000


def _instructions(config: Mapping[str, Any], before: Mapping[str, Any]) -> dict[str, Any]:
    """What a model is told to write in a property, and whether it does so by itself."""
    prompt = config.get("ai_prompt", before.get("ai_prompt")) or ""
    if not isinstance(prompt, str) or len(prompt) > MAX_PROMPT:
        raise invalid(f"ai_prompt is text of at most {MAX_PROMPT} characters")
    if not prompt.strip():
        return {}
    auto = config.get("ai_auto", before.get("ai_auto", False))
    if not isinstance(auto, bool):
        raise invalid("ai_auto is true or false")
    return {"ai_prompt": prompt.strip()} | ({"ai_auto": True} if auto else {})


def check_config_keys(kind: PropertyType, config: Mapping[str, Any]) -> None:
    known = CONFIG_KEYS.get(kind, frozenset())
    if unknown := sorted(config.keys() - known):
        raise invalid(
            f"A {kind.value} property has no setting {', '.join(unknown)}. "
            + (f"It has: {', '.join(sorted(known))}" if known else "It has no settings")
        )


def _number_look(config: Mapping[str, Any], before: Mapping[str, Any]) -> dict[str, Any]:
    """How a number, typed or calculated, is drawn: nothing when as text."""
    look = config.get("show_as", before.get("show_as", "number"))
    if look not in NUMBER_LOOKS:
        raise invalid(f"show_as is {', '.join(NUMBER_LOOKS)}")
    if look == "number":
        return {}
    target = config.get("target", before.get("target", 100))
    if isinstance(target, bool) or not isinstance(target, int | float) or not 0 < target <= 1e15:
        raise invalid("target is the number, above zero, that fills the bar or the ring")
    return {"show_as": look, "target": target}


def _dependency(config: Mapping[str, Any], before: Mapping[str, Any]) -> dict[str, Any]:
    """Whether a relation says which rows a row waits for, and what moves with them."""
    mode = config.get("dependency", before.get("dependency"))
    if mode is None or mode == "none":
        return {}
    if mode not in DEPENDENCIES:
        raise invalid(f"dependency is none, {', '.join(DEPENDENCIES)}")
    return {
        "dependency": mode,
        "dependency_date": config.get("dependency_date", before.get("dependency_date")),
    }


def clean_config(
    kind: PropertyType, config: Mapping[str, Any], previous: Property | None = None
) -> dict[str, Any]:
    """The configuration of a property of this type, checked; database lookups excluded.

    Relation, rollup and formula configurations are completed by the service,
    which can read the related databases.
    """
    config = dict(config or {})
    before = previous.config if previous is not None and previous.type is kind else {}
    cleaned = _clean_own_config(kind, config, before, previous)
    return cleaned | _instructions(config, before) if kind in FILLABLE else cleaned


def _clean_own_config(
    kind: PropertyType,
    config: Mapping[str, Any],
    before: Mapping[str, Any],
    previous: Property | None,
) -> dict[str, Any]:
    if kind is T.BUTTON:
        label = config.get("label", before.get("label", ""))
        if not isinstance(label, str) or len(label) > 60:
            raise invalid("A button label can have at most 60 characters")
        return {"label": label.strip()}
    if kind is T.NUMBER:
        number_format = config.get("format", before.get("format", "number"))
        if number_format not in NUMBER_FORMATS:
            raise invalid(f"Number formats are {', '.join(NUMBER_FORMATS)}")
        precision = config.get("precision", before.get("precision"))
        if precision is not None and (
            not isinstance(precision, int)
            or isinstance(precision, bool)
            or not 0 <= precision <= 10
        ):
            raise invalid("precision is a number of decimal places from 0 to 10")
        return {"format": number_format, "precision": precision} | _number_look(config, before)
    if kind in OPTION_TYPES:
        previous_options = (
            previous.options if previous is not None and previous.type in OPTION_TYPES else []
        )
        if "options" in config:
            options = _clean_options(kind, config["options"], previous_options)
        elif previous_options:
            options = previous_options
        elif kind is T.STATUS:
            options = _clean_options(
                kind,
                [{"name": n, "color": c, "group": g} for n, c, g in DEFAULT_STATUS_OPTIONS],
                [],
            )
        else:
            options = []
        cleaned: dict[str, Any] = {"options": options}
        if kind is T.STATUS:
            default = config.get("default_option_id", before.get("default_option_id"))
            ids = [option["id"] for option in options]
            if default not in ids:
                default = ids[0] if ids else None
            cleaned["default_option_id"] = default
        return cleaned
    if kind is T.DATE:
        date_format = config.get("date_format", before.get("date_format", "full"))
        time_format = config.get("time_format", before.get("time_format", "24h"))
        if date_format not in ("full", "short", "iso", "relative"):
            raise invalid("Date formats are full, short, iso, relative")
        if time_format not in ("12h", "24h"):
            raise invalid("Time formats are 12h, 24h")
        return {"date_format": date_format, "time_format": time_format}
    if kind is T.UNIQUE_ID:
        prefix = config.get("prefix", before.get("prefix"))
        # One that came with the rows (the key of a Jira project) may be of another form.
        if prefix is not None and prefix != before.get("prefix"):
            if not isinstance(prefix, str) or not re.fullmatch(r"[A-Za-z0-9]{1,10}", prefix):
                raise invalid("A prefix has 1 to 10 letters or digits")
            prefix = prefix.upper()
        return {"prefix": prefix}
    if kind is T.FORMULA:
        expression = config.get("expression", before.get("expression"))
        if not isinstance(expression, str) or not expression.strip():
            raise invalid("A formula needs an expression")
        return {"expression": expression} | _number_look(config, before)
    if kind is T.RELATION:
        return {
            "database_id": config.get("database_id", before.get("database_id")),
            "two_way": bool(config.get("two_way", before.get("two_way", False))),
            "related_property_id": before.get("related_property_id"),
            # One related row at most. Rows that had more keep them until they are changed.
            **({"single": True} if config.get("single", before.get("single")) else {}),
            **_dependency(config, before),
        }
    if kind is T.ROLLUP:
        function = config.get("function", before.get("function", "count"))
        tree = config.get("filter", before.get("filter"))
        if tree is not None and not isinstance(tree, dict):
            raise invalid("A rollup filter must be an object or null")
        if function not in ROLLUP_FUNCTIONS:
            raise invalid(f"Rollup functions are {', '.join(ROLLUP_FUNCTIONS)}")
        return {
            "relation_property_id": config.get(
                "relation_property_id", before.get("relation_property_id")
            ),
            "target_property_id": config.get(
                "target_property_id", before.get("target_property_id")
            ),
            "function": function,
            "filter": tree,
        } | _number_look(config, before)
    return {}


# --- Stored values ----------------------------------------------------------

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_PHONE = re.compile(r"\+?[0-9 ().\-/]{3,40}( ?(ext|x)\.? ?[0-9]{1,6})?")
_URL_SCHEMES = ("http", "https", "mailto", "tel", "ftp")
# A place as it is stored, or coordinates alone, with or without the parentheses.
_NUMBER = r"[+-]?\d{1,3}(?:\.\d{1,15})?"
_PLACE = re.compile(
    rf"(?P<name>.*?)(?:^|(?<=\s))(?P<open>\()?(?P<lat>{_NUMBER}), ?(?P<lng>{_NUMBER})(?(open)\))"
)
MAX_PLACE = 300
_UUID = re.compile(r"[0-9a-fA-F]{8}-?([0-9a-fA-F]{4}-?){3}[0-9a-fA-F]{12}")
# A page as an export writes it, "Title (id)": the id, closing the title, before the next.
_PAGE_REFERENCE = re.compile(
    r"\(([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\)(, |\Z)"
)


_ID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_DAY_TEXT = r"\d{4}-\d{2}-\d{2}"
_DAY_KEY = re.compile(_DAY_TEXT)
_MENTION = re.compile(
    rf"(?:@|syna://user/)(?P<user>{_ID})|(?:syna://date/)?(?P<day>{_DAY_TEXT})"
    rf"|(?:syna://(?:page|database)/)?(?P<page>{_ID})"
)
# One mention of a cell written as text: a person (after the quote an export puts before what a
# spreadsheet would run), a day, a title with its id (a title may start with @), or a title.
_MENTION_TEXT = re.compile(
    rf"\s*(?:'?(?P<user>@(?![^,]*\({_ID}\)\s*(?:,|\Z))[^,]+)|(?P<day>{_DAY_TEXT})"
    rf"|(?:[^,]*?\((?P<page>{_ID})\))|(?P<title>[^,]+))"
    r"\s*(?:,|\Z)",
    re.DOTALL,
)


def _date_part(value: Any, what: str) -> str:
    """A date as ``YYYY-MM-DD``, or an instant as ``YYYY-MM-DDTHH:MM:SSZ``."""
    if not isinstance(value, str):
        raise invalid(f"{what} must be an ISO date or date-time")
    text = value.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return date.fromisoformat(text).isoformat()
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise invalid(f"{what} must be an ISO date or date-time") from error
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_date(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = {"start": value}
    if not isinstance(value, Mapping) or "start" not in value:
        raise invalid('A date is {"start": ..., "end": ...} or an ISO string')
    if value["start"] is None:
        return None
    start = _date_part(value["start"], "start")
    end = value.get("end")
    if end is not None:
        end = _date_part(end, "end")
        if (len(end) == 10) != (len(start) == 10):
            raise invalid("start and end both have a time, or neither")
        if end < start:
            raise invalid("end is before start")
    return {"start": start, "end": end}


def _option_id(prop: Property, value: Any) -> str:
    if not isinstance(value, str):
        raise invalid(f"{prop.name}: an option is given by id or name")
    if prop.option(value) is not None:
        return value
    folded = value.strip().casefold()
    for option in prop.options:
        if option["name"].casefold() == folded:
            return option["id"]
    raise invalid(f"{prop.name}: unknown option {value!r}")


def _id_list(prop: Property, value: Any, limit: int | None) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise invalid(f"{prop.name}: expected a list of ids")
    if limit is not None and len(value) > limit:
        raise invalid(f"{prop.name}: at most {limit} items")
    unique = list(dict.fromkeys(item.lower() for item in value))
    if not all(_UUID.fullmatch(item) for item in unique):
        raise invalid(f"{prop.name}: expected a list of ids")
    return [str(uuid.UUID(item)) for item in unique]


def mention_key(value: str) -> str | None:
    """The stored form of one mention, from it or from its ``syna://`` address; None for any
    other text. ``@me`` stands for the reader, in a filter alone."""
    match = _MENTION.fullmatch(value.strip())
    if match is None:
        return None
    if day := match["day"]:
        try:
            return date.fromisoformat(day).isoformat()
        except ValueError:
            return None
    if user := match["user"]:
        return f"@{uuid.UUID(user)}"
    return str(uuid.UUID(match["page"]))


def mentioned_users(value: Any) -> list[uuid.UUID]:
    """The people among stored mentions."""
    return [
        uuid.UUID(item[1:])
        for item in value or []
        if isinstance(item, str) and item.startswith("@") and _UUID.fullmatch(item[1:])
    ]


def _mentions(prop: Property, value: Any, limit: int | None) -> list[str]:
    if not isinstance(value, list) or (limit is not None and len(value) > limit):
        raise invalid(f"{prop.name}: expected a list of at most {MAX_LIST} mentions")
    keys = [mention_key(item) if isinstance(item, str) else None for item in value]
    if None in keys:
        raise invalid(
            f"{prop.name}: a mention is the id of a page, a row or a database, @ and the id of a "
            "person, or a day as YYYY-MM-DD"
        )
    return list(dict.fromkeys(key for key in keys if key is not None))


def split_place(text: str) -> tuple[str, float | None, float | None]:
    """The name of a place and where it is, from ``Name (latitude, longitude)``."""
    if (found := _PLACE.fullmatch(text)) is None:
        return text, None, None
    return found["name"].strip(), float(found["lat"]), float(found["lng"])


def clean_place(prop: Property, text: str) -> str:
    """``Name (45.07030, 7.68690)``: a place is text, which every filter, form and export
    reads, with its coordinates at the end once they are known."""
    name, lat, lng = split_place(" ".join(text.split()))
    if len(name) > MAX_PLACE:
        raise invalid(f"{prop.name}: the name of a place has at most {MAX_PLACE} characters")
    if lat is None or lng is None:
        return name
    if not -90 <= lat <= 90 or not -180 <= lng <= 180:
        raise invalid(f"{prop.name}: latitude goes from -90 to 90, longitude from -180 to 180")
    where = f"({lat:.5f}, {lng:.5f})"
    return f"{name} {where}" if name else where


def clean_value(prop: Property, value: Any, *, stored: bool = False) -> Any:
    """The stored form of a value written by a client; ``None`` means empty.

    Raises 422 with the name of the property when the value does not fit. With ``stored``
    the value is one already stored (a row or a template copied): its references are taken
    however many, since a cell keeps those hidden from an editor on top of its choice.
    """
    kind = prop.type
    if (
        kind in COMPUTED
        or kind in AUTOMATIC
        or kind
        in (
            T.SUB_PAGES,
            T.PULL_REQUESTS,
            T.BUTTON,
        )
    ):
        raise invalid(f"{prop.name} is computed and cannot be written")
    if value is None:
        return [] if kind in LIST_TYPES else None
    if kind in TEXT_TYPES:
        if not isinstance(value, str):
            raise invalid(f"{prop.name}: expected text")
        text = value.replace("\x00", "")
        limit = 255 if kind is T.TITLE else MAX_TEXT
        if len(text) > limit:
            raise invalid(f"{prop.name}: at most {limit} characters")
        if kind is T.TITLE:
            return text.strip()
        if kind is T.TEXT:
            return text or None
        text = text.strip()
        if not text:
            return None
        if kind is T.PLACE:
            return clean_place(prop, text)
        if kind is T.URL:
            if len(text) > MAX_URL_LENGTH or re.search(r"\s", text):
                raise invalid(f"{prop.name}: not a valid link")
            scheme = re.match(r"([A-Za-z][A-Za-z0-9+.\-]*):", text)
            host_and_port = re.match(r"[^:/]+:\d+", text)
            if scheme and scheme.group(1).lower() not in _URL_SCHEMES and not host_and_port:
                raise invalid(f"{prop.name}: links use http, https, mailto, tel or ftp")
            return text
        if kind is T.EMAIL:
            if len(text) > 320 or not _EMAIL.fullmatch(text):
                raise invalid(f"{prop.name}: not a valid email address")
            return text
        if not _PHONE.fullmatch(text) or sum(char.isdigit() for char in text) < 3:
            raise invalid(f"{prop.name}: not a valid phone number")
        return text
    if kind is T.NUMBER:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise invalid(f"{prop.name}: expected a number")
        if not math.isfinite(value) or abs(value) > 1e15:
            raise invalid(f"{prop.name}: the number is out of range")
        return value
    if kind is T.CHECKBOX:
        if not isinstance(value, bool):
            raise invalid(f"{prop.name}: expected true or false")
        return value
    if kind is T.DATE:
        try:
            return clean_date(value)
        except HTTPException as error:
            raise invalid(f"{prop.name}: {error.detail}") from error
    if kind in (T.SELECT, T.STATUS):
        return _option_id(prop, value)
    if kind is T.MULTI_SELECT:
        if not isinstance(value, list) or len(value) > MAX_LIST:
            raise invalid(f"{prop.name}: expected a list of at most {MAX_LIST} options")
        return list(dict.fromkeys(_option_id(prop, item) for item in value))
    if kind is T.MENTION:
        return _mentions(prop, value, None if stored else MAX_LIST)
    if stored and kind in REFERENCE_TYPES:
        return _id_list(prop, value, None)
    if kind is T.RELATION:
        ids = _id_list(prop, value, MAX_RELATIONS)
        if prop.config.get("single") and len(ids) > 1:
            raise invalid(f"{prop.name}: links to one row only")
        return ids
    return _id_list(prop, value, MAX_LIST)


def is_empty(value: Any) -> bool:
    return value is None or value == [] or value == ""


def fits(prop: Property, value: Any) -> bool:
    """Whether a stored value has the form of its property's type (see the table above).

    One that does not (written by a bug, or before writes were serialised with
    type changes) reads as empty everywhere instead of failing a read.
    """
    kind = prop.type
    if value is None or kind not in STORED:
        return True
    if kind in (T.TEXT, T.URL, T.EMAIL, T.PHONE, T.PLACE, T.SELECT, T.STATUS):
        return isinstance(value, str)
    if kind is T.NUMBER:
        return isinstance(value, int | float) and not isinstance(value, bool)
    if kind is T.CHECKBOX:
        return isinstance(value, bool)
    if kind is T.DATE:
        if not isinstance(value, Mapping) or not isinstance(value.get("start"), str):
            return False
        try:
            clean_date(value)
        except HTTPException:
            return False
        return True
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


# --- Text -------------------------------------------------------------------


def format_date(value: Mapping[str, Any] | None) -> str:
    if not value:
        return ""

    def part(text: str) -> str:
        return text if len(text) == 10 else text[:16].replace("T", " ")

    text = part(value["start"])
    if value.get("end"):
        text += " → " + part(value["end"])
    return text


def format_number(value: float) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def render(prop: Property, value: Any, names: Mapping[str, str] | None = None) -> str:
    """A stored value as plain text.

    ``names`` resolves ids that the caller is allowed to show (people, readable
    rows and files); an id it does not hold is left out.
    """
    names = names or {}
    kind = prop.type
    if kind is T.CHECKBOX:
        return "Yes" if value else "No"
    if is_empty(value):
        return ""
    if kind is T.NUMBER:
        return format_number(value)
    if kind is T.DATE:
        return format_date(value)
    if kind in (T.SELECT, T.STATUS):
        option = prop.option(value)
        return option["name"] if option else ""
    if kind is T.MULTI_SELECT:
        return ", ".join(o["name"] for o in (prop.option(v) for v in value) if o is not None)
    if kind in LIST_TYPES:
        return ", ".join(names[item] for item in value if item in names)
    return str(value)


_TRUE = frozenset({"yes", "true", "1", "x", "checked", "on", "y", "✓", "✔"})
_FALSE = frozenset({"", "no", "false", "0", "unchecked", "off", "n"})
_TEXT_DATES = (
    "%B %d, %Y %I:%M %p",
    "%B %d, %Y %H:%M",
    "%B %d, %Y",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d",
)


def _parse_date_part(text: str) -> str | None:
    text = text.strip()
    try:
        return _date_part(text, "date")
    except HTTPException:
        pass
    for pattern in _TEXT_DATES:
        try:
            moment = datetime.strptime(text, pattern)
        except ValueError:
            continue
        if "%H" in pattern or "%I" in pattern:
            return moment.replace(tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return moment.date().isoformat()
    return None


class AmbiguousPerson(ApiError):
    def __init__(self, name: str):
        super().__init__(
            422,
            "database_property.ambiguous_person",
            f"More than one person named {name!r}. Use their email or choose a person explicitly.",
            params={"name": name},
        )


class ChangedPerson(AmbiguousPerson):
    """The member chosen for a shared name does not have it (any more): choose again."""

    def __init__(self, name: str):
        ApiError.__init__(
            self,
            422,
            "database_property.person_choice_changed",
            f"The person chosen for {name!r} does not have that name. Choose again.",
            params={"name": name},
        )


@dataclass
class MemberLookup:
    names: dict[str, str] = field(default_factory=dict)
    by_email: dict[str, str] = field(default_factory=dict)
    by_name: dict[str, str | None] = field(default_factory=dict)

    def add(self, user_id: str, name: str, email: str) -> None:
        self.names[user_id] = name
        self.by_email[email.lower()] = user_id
        folded = name.strip().casefold()
        self.by_name[folded] = None if folded in self.by_name else user_id

    def namesakes(self, label: str) -> list[str]:
        """The members whose display name reads as this label, case aside."""
        folded = label.strip().casefold()
        return [
            user_id for user_id, name in self.names.items() if name.strip().casefold() == folded
        ]

    def resolve(self, label: str) -> str | None:
        label = label.strip()
        if label in self.names:
            return label
        if user_id := self.by_email.get(label.lower()):
            return user_id
        folded = label.casefold()
        if folded in self.by_name and self.by_name[folded] is None:
            raise AmbiguousPerson(label)
        return self.by_name.get(folded)


def page_references(text: str) -> list[str]:
    """The ids of a page cell written as an export writes it, "Title (id), Title (id)",
    whatever the titles hold (commas included); none for text written otherwise."""
    ids, end = [], 0
    for match in _PAGE_REFERENCE.finditer(text):
        ids.append(match.group(1))
        end = match.end()
    return ids if end == len(text) else []


def mention_texts(text: str) -> list[str]:
    """The mentions of a cell written as text, each as a lookup reads it: ``@Name``, a day, an
    id (from ``Title (id)``, as an export writes a page) or a title. A comma always starts the
    next one: an export writes a page whose title holds one by its id alone."""
    found, end = [], 0
    while end < len(text):
        match = _MENTION_TEXT.match(text, end)
        if match is None:
            break
        found.append(next(part for part in match.groups() if part is not None).strip())
        end = match.end()
    return found


def parse_text(
    prop: Property, text: str, lookup: Callable[[str], str | None] | None = None
) -> tuple[Any, bool]:
    """Read a value of this property from text (CSV cells, type changes).

    Returns ``(stored value, ok)``: ``ok`` is false when non-empty text could
    not be read and is lost. The lookup resolves people or related rows.
    """
    kind = prop.type
    text = text.replace("\x00", "").strip()
    if kind is T.CHECKBOX:
        folded = text.casefold()
        if folded in _TRUE:
            return True, True
        return False, folded in _FALSE
    if not text:
        return ([] if kind in LIST_TYPES else None), True
    if kind is T.MENTION:
        parts = mention_texts(text)
        named = [mention_key(part) or (lookup(part) if lookup else None) for part in parts]
        # An id names something only when the reader of the text can reach it.
        kept = [
            key
            for key in named
            if key is not None and (_DAY_KEY.fullmatch(key) or lookup is None or lookup(key))
        ]
        return list(dict.fromkeys(kept)), len(kept) == len(parts)
    if kind in (T.PERSON, T.RELATION, T.PAGE):
        if lookup is None:
            return [], False
        if kind is T.PERSON and (person := lookup(text)) is not None:
            return [person], True
        parts = (kind is T.PAGE and page_references(text)) or [
            part.strip() for part in text.split(",") if part.strip()
        ]
        found = [lookup(part) for part in parts]
        ids = list(dict.fromkeys(item for item in found if item is not None))
        return ids, len(ids) == len(parts)
    try:
        if kind in TEXT_TYPES:
            return clean_value(prop, text), True
        if kind is T.NUMBER:
            cleaned = re.sub(r"[\s,$€£¥%]", "", text)
            number = float(cleaned)
            if not math.isfinite(number) or abs(number) > 1e15:
                return None, False
            return (int(number) if number.is_integer() else number), True
        if kind is T.DATE:
            start, _, end = text.partition("→")
            parsed_start = _parse_date_part(start)
            parsed_end = _parse_date_part(end) if end.strip() else None
            if parsed_start is None or (end.strip() and parsed_end is None):
                return None, False
            return clean_date({"start": parsed_start, "end": parsed_end}), True
        if kind in (T.SELECT, T.STATUS):
            return _option_id(prop, text), True
        if kind is T.MULTI_SELECT:
            parts = [part.strip() for part in text.split(",") if part.strip()]
            return list(dict.fromkeys(_option_id(prop, part) for part in parts)), True
    except (HTTPException, ValueError):
        return None, False
    return None, False


# --- Conversions ------------------------------------------------------------


def converted_options(old: Property, new_type: PropertyType) -> list[dict[str, Any]] | None:
    """The options a property keeps when it changes between option types."""
    if old.type not in OPTION_TYPES or new_type not in OPTION_TYPES:
        return None
    options = []
    for option in old.options:
        kept = {"id": option["id"], "name": option["name"], "color": option["color"]}
        if new_type is T.STATUS:
            kept["group"] = option.get("group", "to_do")
        options.append(kept)
    return options


def clean_conversion_mapping(
    old: Property,
    new: Property,
    mapping: Mapping[str, list[str]],
    people: Mapping[str, str],
) -> dict[str, list[str]]:
    """Resolve both sides of a mapping to their stored ids."""
    if old.type not in OPTION_TYPES or new.type not in OPTION_TYPES | {T.PERSON}:
        raise invalid("Value mapping requires an option property changing to options or people")
    resolved: dict[str, list[str]] = {}
    for source, targets in mapping.items():
        source_id = _option_id(old, source)
        if source_id in resolved:
            raise invalid("An option can only be mapped once")
        if new.type in (T.SELECT, T.STATUS):
            if len(targets) > 1:
                raise invalid("A single-select or status value can map to at most one option")
            ids = [clean_value(new, target) for target in targets]
        else:
            ids = clean_value(new, targets)
        if new.type is T.PERSON and any(user_id not in people for user_id in ids):
            raise ApiError(
                422,
                "database_property.mapping_person_unavailable",
                "Choose people with access to this workspace",
            )
        resolved[source_id] = ids
    return resolved


def mapped_conversion(
    old: Property,
    new: Property,
    value: Any,
    mapping: Mapping[str, list[str]],
    lookup: Callable[[str], str | None],
) -> tuple[Any, bool, bool]:
    """Convert option by option when a cell uses a mapped source."""
    sources = value if isinstance(value, list) else [value]
    if not any(source in mapping for source in sources):
        result, lost = convert(old, new, value, lookup=lookup)
        return result, lost, False

    targets: list[str] = []
    lost = False
    for source in sources:
        if source in mapping:
            ids = mapping[source]
        elif new.type is T.PERSON:
            option = old.option(source)
            person = lookup(option["name"]) if option else None
            ids = [person] if person is not None else []
        else:
            ids = [source] if new.option(source) is not None else []
        lost |= not ids
        targets.extend(ids)
    unique = list(dict.fromkeys(targets))
    if new.type in (T.SELECT, T.STATUS):
        return (unique[0] if unique else None), lost or len(unique) > 1, True
    if new.type is T.PERSON and len(unique) < len(sources):
        lost = True
    if len(unique) > MAX_LIST:
        raise ApiError(
            422,
            "database_property.mapping_too_many_values",
            "The mapping produces too many values for a cell",
        )
    return unique, lost, True


def convert(
    old: Property,
    new: Property,
    value: Any,
    names: Mapping[str, str] | None = None,
    lookup: Callable[[str], str | None] | None = None,
) -> tuple[Any, bool]:
    """A stored value of ``old`` as a stored value of ``new``: ``(value, lost)``.

    Lossless where the types allow it: options keep their ids between select,
    multi-select and status, everything renders to text, and text is read back
    with :func:`parse_text`. References (relations, files) and computed values
    do not survive a change of type.
    """
    if is_empty(value) or (
        old.type is T.CHECKBOX and value is False and new.type is not T.CHECKBOX
    ):
        return ([] if new.type in LIST_TYPES else None), False
    if old.type in REFERENCE_TYPES or new.type in REFERENCE_TYPES:
        return ([] if new.type in LIST_TYPES else None), True
    if (
        new.type in COMPUTED
        or new.type in AUTOMATIC
        or new.type
        in (
            T.SUB_PAGES,
            T.PULL_REQUESTS,
        )
    ):
        return None, True
    if old.type in OPTION_TYPES and new.type in OPTION_TYPES:
        source = value if isinstance(value, list) else [value]
        ids = [item for item in source if new.option(item) is not None]
        if new.type is T.MULTI_SELECT:
            return ids, len(ids) != len(source)
        return (ids[0] if ids else None), len(source) > 1 or not ids
    if old.type in OPTION_TYPES and new.type is T.PERSON and lookup is not None:
        source = value if isinstance(value, list) else [value]
        found = [
            lookup(option["name"]) if (option := old.option(item)) is not None else None
            for item in source
        ]
        people = [person for person in found if person is not None]
        unique = list(dict.fromkeys(people))
        return unique, len(unique) != len(source)
    if old.type is T.NUMBER and new.type is T.CHECKBOX:
        return value != 0, False
    if old.type is T.CHECKBOX and new.type is T.NUMBER:
        return 1, False
    text = render(old, value, names)
    parsed, ok = parse_text(new, text, lookup)
    if new.type is T.CHECKBOX:
        return parsed, not ok
    return parsed, not ok or is_empty(parsed)
