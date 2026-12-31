"""The queries of saved filters and boards, read enough to say them as the filter of a view.

:func:`parse` reads the grammar of JQL: conditions with AND, OR, NOT and brackets, and what they
are ordered by. A NOT is moved down to the conditions, as Jira does: NOT status = Open is
status != Open. Whether a view can say a condition is for ``plan`` to tell.
"""

import re
from dataclasses import dataclass


class Unreadable(ValueError):
    """Not a query this module understands."""


@dataclass(frozen=True, slots=True)
class Function:
    name: str
    args: tuple[str, ...] = ()


class Empty:
    """EMPTY or NULL."""

    def __repr__(self) -> str:
        return "EMPTY"


EMPTY = Empty()
type Value = str | Function | Empty


@dataclass(frozen=True, slots=True)
class Condition:
    # In lower case: "status", "epic link", "cf[10100]".
    field: str
    # "=", "!=", "~", "!~", "<", ">", "<=", ">=", "in", "not in", "is", "is not", or "was" and
    # "changed", of the history of a field: read, and not what they ask.
    operator: str
    values: tuple[Value, ...] = ()


@dataclass(frozen=True, slots=True)
class Group:
    # "and" | "or"
    join: str
    parts: tuple["Node", ...]


type Node = Condition | Group


@dataclass(frozen=True, slots=True)
class Query:
    where: Node | None
    # (field in lower case, descending; None when it does not say).
    order: tuple[tuple[str, bool | None], ...] = ()


_TOKEN = re.compile(
    r"""\s*(?:
        (?P<text>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
      | (?P<mark><=|>=|!=|!~|&&|\|\||[=<>~!(),&|])
      | (?P<word>cf\s*\[\s*\d+\s*\]|[^\s()=!<>~,&|"']+)
    )""",
    re.VERBOSE | re.IGNORECASE,
)
_NOT = {
    "=": "!=",
    "~": "!~",
    "<": ">=",
    ">": "<=",
    "in": "not in",
    "is": "is not",
}
_NOT |= {after: before for before, after in _NOT.items()}
HISTORY = ("was", "changed")
_WHEN = ("after", "before", "during", "on", "by", "from", "to")
_MAX_TOKENS = 5000


class _Reading:
    def __init__(self, query: str) -> None:
        # (kind, text)
        self.tokens: list[tuple[str, str]] = []
        at = 0
        query = query.strip()
        while at < len(query):
            found = _TOKEN.match(query, at)
            if found is None or len(self.tokens) >= _MAX_TOKENS:
                raise Unreadable(query[at : at + 20])
            at = found.end()
            kind = found.lastgroup or ""
            text = found[kind]
            if kind == "text":
                text = re.sub(r"\\(.)", r"\1", text[1:-1])
            elif kind == "word" and text[:2].lower() == "cf" and "[" in text:
                text = re.sub(r"\s", "", text)
            self.tokens.append((kind, text))
        self.at = 0

    def is_word(self, *words: str, ahead: int = 0) -> bool:
        if self.at + ahead >= len(self.tokens):
            return False
        kind, text = self.tokens[self.at + ahead]
        return kind == "word" and text.lower() in words

    def is_mark(self, *marks: str) -> bool:
        return self.at < len(self.tokens) and (
            self.tokens[self.at][0] == "mark" and self.tokens[self.at][1] in marks
        )

    def take(self) -> tuple[str, str]:
        if self.at >= len(self.tokens):
            raise Unreadable("it ends too early")
        self.at += 1
        return self.tokens[self.at - 1]

    def expect(self, mark: str) -> None:
        if self.take() != ("mark", mark):
            raise Unreadable(f"{mark} expected")

    # The grammar.

    def query(self) -> Query:
        where = None
        if self.tokens and not self.is_word("order"):
            where = self.either(negated=False)
        order: list[tuple[str, bool | None]] = []
        if self.is_word("order"):
            self.take()
            if not self.is_word("by"):
                raise Unreadable("ORDER without BY")
            self.take()
            while self.at < len(self.tokens):
                field = self.name()
                descending = None
                if self.is_word("asc", "desc"):
                    descending = self.take()[1].lower() == "desc"
                order.append((field, descending))
                if not self.is_mark(","):
                    break
                self.take()
        if self.at < len(self.tokens):
            raise Unreadable(self.tokens[self.at][1])
        return Query(where, tuple(order))

    def either(self, *, negated: bool) -> Node:
        parts = [self.both(negated=negated)]
        while self.is_word("or") or self.is_mark("||", "|"):
            self.take()
            parts.append(self.both(negated=negated))
        return _group("and" if negated else "or", parts)

    def both(self, *, negated: bool) -> Node:
        parts = [self.one(negated=negated)]
        while self.is_word("and") or self.is_mark("&&", "&"):
            self.take()
            parts.append(self.one(negated=negated))
        return _group("or" if negated else "and", parts)

    def one(self, *, negated: bool) -> Node:
        if self.is_word("not") or self.is_mark("!"):
            self.take()
            return self.one(negated=not negated)
        if self.is_mark("("):
            self.take()
            inside = self.either(negated=negated)
            self.expect(")")
            return inside
        condition = self.condition()
        if not negated:
            return condition
        if condition.operator in HISTORY:
            return condition
        if condition.operator not in _NOT:
            raise Unreadable(f"NOT {condition.operator}")
        return Condition(condition.field, _NOT[condition.operator], condition.values)

    def name(self) -> str:
        kind, text = self.take()
        if kind == "mark":
            raise Unreadable(text)
        return text.lower()

    def condition(self) -> Condition:
        field = self.name()
        kind, operator = self.take()
        operator = operator.lower()
        if kind == "word" and operator in HISTORY:
            self.history(operator)
            return Condition(field, operator)
        if kind == "word" and operator == "not":
            if self.take()[1].lower() != "in":
                raise Unreadable("NOT without IN")
            operator = "not in"
        elif kind == "word" and operator == "is" and self.is_word("not"):
            self.take()
            operator = "is not"
        if operator not in _NOT or kind == "text":
            raise Unreadable(operator)
        if operator in ("in", "not in"):
            return Condition(field, operator, self.values())
        return Condition(field, operator, (self.value(),))

    def history(self, operator: str) -> None:
        """WAS [NOT] [IN] what, or CHANGED, and when, by whom, from what and to what."""
        if operator == "was":
            for word in ("not", "in"):
                if self.is_word(word):
                    self.take()
            self.values()
        while self.is_word(*_WHEN):
            self.take()
            self.values()

    def values(self) -> tuple[Value, ...]:
        """One value, or some in brackets."""
        if not self.is_mark("("):
            return (self.value(),)
        self.take()
        values = [self.value()]
        while self.is_mark(","):
            self.take()
            values.append(self.value())
        self.expect(")")
        return tuple(values)

    def value(self) -> Value:
        kind, text = self.take()
        if kind == "mark":
            raise Unreadable(text)
        if self.is_mark("("):
            self.take()
            args = []
            while not self.is_mark(")"):
                kind, arg = self.take()
                if kind == "mark" and arg != ",":
                    raise Unreadable(arg)
                if kind != "mark":
                    args.append(arg)
            self.take()
            return Function(text.lower(), tuple(args))
        if kind == "word" and text.lower() in ("empty", "null"):
            return EMPTY
        return text


def _group(join: str, parts: list[Node]) -> Node:
    if len(parts) == 1:
        return parts[0]
    flat: list[Node] = []
    for part in parts:
        flat += part.parts if isinstance(part, Group) and part.join == join else (part,)
    return Group(join, tuple(flat))


def parse(query: str) -> Query:
    try:
        return _Reading(query).query()
    except RecursionError as exc:
        raise Unreadable("it nests too deep") from exc


__all__ = [
    "EMPTY",
    "Condition",
    "Empty",
    "Function",
    "Group",
    "Node",
    "Query",
    "Unreadable",
    "Value",
    "parse",
]
