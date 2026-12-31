"""The page properties of Confluence, for a report of them made into a database.

``report_of`` reads which pages a report lists, and ``page_properties`` the rows of one page:
what is between them (which pages match, who may read them, the rows) is the writer's.
"""

import logging
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from syna.atlassian_import.model import Text
from syna.atlassian_import.text import File, Json, Links, Person
from syna.atlassian_import.text import blocks as b
from syna.atlassian_import.text.blocks import PLAIN
from syna.atlassian_import.text.handlers import read_call
from syna.atlassian_import.text.markup import Node
from syna.atlassian_import.text.storage import Converter, table_rows

logger = logging.getLogger(__name__)

THIS = ""
_KEY_LENGTH = 100


@dataclass(frozen=True, slots=True)
class Report:
    """The pages a report lists, as conditions a page has to meet: all of them."""

    # Of each group, the page has one label at least; of ``without``, none.
    labels: tuple[tuple[str, ...], ...] = ()
    without: tuple[str, ...] = ()
    # Keys of spaces, THIS for that of the page with the report. Empty: any space.
    spaces: tuple[str, ...] = ()
    # Ids of the source, THIS for the page with the report: right under one of ``parents``, or
    # anywhere under one of ``ancestors``. Empty: anywhere.
    parents: tuple[str, ...] = ()
    ancestors: tuple[str, ...] = ()
    # "page", "blogpost". Empty: both.
    types: tuple[str, ...] = ()
    # The columns to show, by the names of the properties and in this order. Empty: all.
    headings: tuple[str, ...] = ()
    # The name of the column of the titles; "" when the report gives none.
    first_column: str = ""
    # A heading, or "title", "modified", "creation"; "" when the report says none.
    sort: str = ""
    descending: bool = False
    # Only the properties of this name (``page_properties``); "" for all.
    name: str = ""


def report_of(kind: str, params: Mapping[str, str]) -> Report | None:
    """What a macro asks for, from its parameters as :meth:`Links.database` gets them. None when
    it says something this cannot, since a list with other pages is worse than no list."""
    if kind not in ("page-properties-report", "content-by-label"):
        return None
    query = params.get("cql", "")
    found = _Query(query).read() if query else _before_cql(kind, params)
    if found is None:
        return None
    return Report(
        **found,
        headings=tuple(_listed(params.get("headings", ""))),
        first_column=params.get("firstcolumn", "").strip(),
        sort=(params.get("sortby") or params.get("sort") or "").strip(),
        descending=(params.get("reversesort") or params.get("reverse") or "").lower() == "true",
        name=params.get("id", "").strip(),
    )


def page_properties(text: Text, links: Links, *, name: str = "") -> list[dict[str, str]]:
    """The properties of one page: a dict for each row a report has of it, their words as people
    read them. Those a page hides are in its reports too, so they are here."""
    if text.format == "plain":
        return []
    converter = Converter(_Names(links), b.Ids(""))
    out: list[dict[str, str]] = []
    for node in converter.tree(text).walk():
        if node.tag not in ("ac:structured-macro", "ac:macro"):
            continue
        call = read_call(node)
        if call.name != "details" or call.rich is None:
            continue
        if name and call.param("id").casefold() != name.casefold():
            continue
        table = next((part for part in call.rich.walk() if part.tag == "table"), None)
        if table is None:
            continue
        try:
            out.extend(row for row in _read(converter, list(table_rows(table))) if row)
        except Exception:
            # Texts in texts without end, or a bug of ours: a report can do without a row.
            logger.exception("The properties of a page could not be read")
    return out


# --- The table of a page ----------------------------------------------------


def _read(c: Converter, rows: list[list[Node]]) -> Iterator[dict[str, str]]:
    """With the names in the first row, or in the first cell of each."""
    rows = [row for row in rows if row]
    if len(rows) > 1 and all(cell.tag == "th" for cell in rows[0]) and len(rows[0]) > 1:
        names = [_name(c, cell) for cell in rows[0]]
        for row in rows[1:]:
            yield _pairs(zip(names, row, strict=False), c)
    else:
        yield _pairs(((_name(c, row[0]), row[1]) for row in rows if len(row) > 1), c)


def _pairs(pairs: Iterator[tuple[str, Node]], c: Converter) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, cell in pairs:
        if name and name not in out:
            out[name] = _words(c, cell)
    return out


def _name(c: Converter, cell: Node) -> str:
    return " ".join(_words(c, cell).split()).rstrip(": ")[:_KEY_LENGTH]


def _words(c: Converter, cell: Node) -> str:
    said = (_word(node) for node in b.as_lines(c.blocks(cell.children, PLAIN)).inline())
    return "".join(said).replace("\u00a0", " ").strip()


def _word(node: Json) -> str:
    if node["type"] == "hardBreak":
        return "\n"
    if node["type"] == "dateMention":
        return str(node["attrs"]["date"])
    return str(node.get("text") or "")


class _Names:
    """The links of a page for who wants words alone: everything by its name. Nothing is
    included, since who reads that other page is another matter."""

    def __init__(self, links: Links) -> None:
        self.base_url = links.base_url
        self._links = links

    def page(self, space_key: str | None, title: str) -> str | None:
        # Asked all the same: who gives the links knows then what is named.
        self._links.page(space_key, title)
        return None

    def content(self, content_id: str) -> str | None:
        self._links.content(content_id)
        return None

    def attachment(
        self,
        name: str,
        *,
        space_key: str | None = None,
        page_title: str | None = None,
        content_id: str | None = None,
    ) -> File | None:
        self._links.attachment(
            name, space_key=space_key, page_title=page_title, content_id=content_id
        )
        return File("", name)

    def files(
        self, *, space_key: str | None = None, page_title: str | None = None
    ) -> Sequence[File]:
        return ()

    def person(self, key_or_username: str) -> Person | None:
        found = self._links.person(key_or_username)
        return Person(None, found.name) if found else None

    def issue(self, key: str) -> str | None:
        return None

    def include(self, space_key: str | None, title: str, excerpt: str | None) -> Text | None:
        return None

    def thread(self, marker: str) -> str | None:
        return None

    def database(self, kind: str, params: Mapping[str, str]) -> str | None:
        return None


# --- What a report asks for -------------------------------------------------


def _listed(value: str) -> Iterator[str]:
    """Names between commas, in quotes when they hold one."""
    for quoted, bare in re.findall(r'\s*(?:"([^"]*)"\s*|([^,]*))(?:,|$)', value):
        if name := (quoted or bare).strip().rstrip(": "):
            yield name


def _before_cql(kind: str, params: Mapping[str, str]) -> dict[str, tuple[object, ...]] | None:
    """The parameters of the macros of before Confluence 5.8, still in many pages."""
    labels = [one.casefold() for one in re.split(r"[\s,]+", _first(params, "labels", "label"))]
    labels = [one for one in labels if one]
    many = len(labels) > 1
    if not labels or any(one[0] in "+-" for one in labels) or params.get("author"):
        return None
    if kind == "page-properties-report" and many:
        # Whether a page needs one of them or all changed with the versions of the macro.
        return None
    every = params.get("operator", "").upper() == "AND"
    said = [one for one in re.split(r"[\s,]+", _first(params, "spaces", "space", "key")) if one]
    if not said and kind == "page-properties-report":
        said = ["@self"]
    spaces = [THIS if one.lower() == "@self" else one for one in said if one.lower() != "@all"]
    if any(one[:1] in ("@", "-", "+") for one in spaces):
        return None
    if len(spaces) < len(said):
        spaces = []
    types = [one.lower() for one in re.split(r"[\s,]+", params.get("type", "")) if one]
    if not set(types) <= {"page", "blogpost"}:
        return None
    return {
        "labels": tuple((one,) for one in labels) if every else (tuple(labels),),
        "spaces": tuple(spaces),
        "types": tuple(types),
    }


def _first(params: Mapping[str, str], *names: str) -> str:
    return next((found for name in names if (found := params.get(name, "").strip())), "")


_TOKEN = re.compile(
    r"""\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'|(!=|<=|>=|!~|[=(),~<>])|([^\s"'=!~<>(),]+))"""
)
_FIELDS = {
    "label": "labels",
    "space": "spaces",
    "space.key": "spaces",
    "parent": "parents",
    "ancestor": "ancestors",
    "type": "types",
}
_THIS = {"currentspace": "spaces", "currentcontent": "parents ancestors"}
# More of these in a query is not something a person wrote.
_LENGTH = 4000


# A field, whether it is wanted, and values: any of them.
type _Condition = tuple[str, bool, tuple[str, ...]]


class _Unreadable(ValueError):
    pass


class _Query:
    """The part of CQL that names labels, spaces and places in the tree, joined by "and". An
    "or" is read between conditions on one field, which is what "in" says too."""

    def __init__(self, query: str) -> None:
        self.tokens: list[tuple[str, str]] = []
        at, query = 0, query.strip()
        while at < len(query) <= _LENGTH and (match := _TOKEN.match(query, at)):
            double, single, sign, word = match.groups()
            if sign:
                self.tokens.append(("sign", sign))
            elif word:
                self.tokens.append(("word", word))
            else:
                text = double if double is not None else single
                self.tokens.append(("text", re.sub(r"\\(.)", r"\1", text)))
            at = match.end()
        self.whole = bool(self.tokens) and at == len(query)
        self.at = 0

    def read(self) -> dict[str, tuple[object, ...]] | None:
        if not self.whole:
            return None
        try:
            found = self._all()
            if self._word("order"):
                # How the pages come: the report has its own way to say it.
                self.at = len(self.tokens)
        except (_Unreadable, RecursionError):
            return None
        if self.at < len(self.tokens):
            return None
        out: dict[str, tuple[object, ...]] = {}
        for field, wanted, values in found:
            if field == "labels" and wanted:
                out["labels"] = (*out.get("labels", ()), values)
            elif field == "labels":
                out["without"] = (*out.get("without", ()), *values)
            elif field in out or not wanted:
                return None
            else:
                out[field] = values
        if not set(out.get("types", ())) <= {"page", "blogpost"}:
            return None
        return out

    def _all(self) -> list[_Condition]:
        """Conditions with one word between them, "and" or "or": with both, and no brackets to
        say which comes first, it could be read in two ways."""
        found = self._one()
        if self._word("or"):
            found = [self._any(found, self._one())]
            while self._word("or"):
                found = [self._any(found, self._one())]
            return found
        while self._word("and"):
            found += self._one()
        return found

    @staticmethod
    def _any(some: list[_Condition], others: list[_Condition]) -> _Condition:
        if len(some) != 1 or len(others) != 1:
            raise _Unreadable
        (field, wanted, values), (field_too, wanted_too, more) = some[0], others[0]
        if field != field_too or not wanted or not wanted_too:
            raise _Unreadable
        return field, wanted, (*values, *more)

    def _one(self) -> list[_Condition]:
        if self._sign("("):
            found = self._all()
            self._need(")")
            return found
        field = _FIELDS.get(self._next("word").lower())
        if field is None:
            raise _Unreadable
        if self._sign("="):
            return [(field, True, (self._value(field),))]
        if self._sign("!="):
            return [(field, False, (self._value(field),))]
        wanted = not self._word("not")
        if not self._word("in"):
            raise _Unreadable
        self._need("(")
        values = [self._value(field)]
        while self._sign(","):
            values.append(self._value(field))
        self._need(")")
        return [(field, wanted, tuple(values))]

    def _value(self, field: str) -> str:
        kind, value = self.tokens[self.at] if self.at < len(self.tokens) else ("", "")
        self.at += 1
        if kind == "word" and self._sign("("):
            self._need(")")
            if field not in _THIS.get(value.lower(), "").split():
                raise _Unreadable
            return THIS
        if kind not in ("word", "text") or not value:
            raise _Unreadable
        if field == "labels" and ":" in value:
            # One that only who put it on sees ("my:favourite").
            raise _Unreadable
        return value.casefold() if field in ("labels", "types") else value

    def _next(self, kind: str) -> str:
        if self.at >= len(self.tokens) or self.tokens[self.at][0] != kind:
            raise _Unreadable
        self.at += 1
        return self.tokens[self.at - 1][1]

    def _word(self, word: str) -> bool:
        return self._take("word", word)

    def _sign(self, sign: str) -> bool:
        return self._take("sign", sign)

    def _take(self, kind: str, value: str) -> bool:
        if self.at >= len(self.tokens) or self.tokens[self.at] not in (
            (kind, value),
            (kind, value.upper()),
        ):
            return False
        self.at += 1
        return True

    def _need(self, sign: str) -> None:
        if not self._sign(sign):
            raise _Unreadable
