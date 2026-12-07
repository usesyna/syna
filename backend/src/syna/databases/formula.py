"""The formula language of database properties.

A formula is parsed by the hand-written tokenizer and recursive-descent parser
below and evaluated by walking the tree: nothing reaches ``eval``, attribute
access or imports, and only the functions of :data:`FUNCTIONS` can be called.

Syntax
------
* Literals: numbers (``3``, ``2.5``, ``1e3``), text in double or single quotes
  with ``\\"``, ``\\'``, ``\\\\``, ``\\n`` and ``\\t`` escapes, ``true``, ``false``.
* Property values: ``prop("Name")``; the name must be a literal.
* Operators, from the loosest to the tightest: ``or`` / ``||``, ``and`` /
  ``&&``, ``not`` / ``!``, comparisons ``== != < <= > >=``, ``+ -``,
  ``* / %``, unary ``-``, ``^`` (power, right-associative). ``+`` joins text
  when either side is text.
* Calls: ``name(arg, ...)``, or as a method of their first argument:
  ``prop("Tags").join(", ")`` is ``join(prop("Tags"), ", ")``.
* Lists: ``[1, 2, 3]``; a number followed by a dot and a call is a method call
  (``2.abs()``). ``map``, ``filter``, ``find``, ``some``, ``every`` and
  ``sort`` evaluate their second argument once per item, with ``current`` (the
  item) and ``index`` (its position, from 0). The rows of a relation read as
  their titles, and ``current.prop("Name")`` reads a property of the row.

Values are empty (``null``), numbers, text, booleans, dates (a day, or an
instant in UTC) and lists (multi-select, people, relations, files). An empty
operand makes arithmetic empty; text functions read it as ``""``.

Evaluation is budgeted: the source length, the number of nodes, the nesting
depth, the steps of one evaluation (every item a list function visits included),
the length of text results and of lists, and what ``map`` produces are bounded.
Any problem raises :class:`FormulaError`, which the caller turns into the error
value of one cell.
"""

import contextlib
import math
import re
import statistics
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from typing import Any

MAX_SOURCE = 2000
MAX_NODES = 500
MAX_DEPTH = 40
MAX_STEPS = 10_000
MAX_TEXT = 10_000
MAX_LIST = 1000
# What ``map`` may produce in one evaluation: characters of text, one per other value.
MAX_MAPPED = 1_000_000
# List items the functions of one evaluation read, apart from the steps above.
MAX_VISITS = 100_000
# The code of an error past a limit of the work or output of an evaluation: a caller counts no
# value from it, unlike from an error of the formula itself.
TOO_LARGE = "too_large"

type Value = bool | float | str | date | datetime | list[Any] | None


@dataclass(frozen=True, slots=True)
class Failed:
    """A property value that could not be computed: a formula that reads it fails."""

    message: str
    code: str | None = None


class Unread:
    """A property of the row itself that is read once the formula reaches it: reading it
    raises :class:`Missing` without a group, for the caller to read it and evaluate again."""


UNREAD = Unread()


class Row(str):
    """A related row: reads as its title, and ``.prop("Name")`` reads its ``values``.

    A row of a ``group`` has its values read on demand: reading one that is not
    there yet raises :class:`Missing`, for the caller to read that property for
    every row of the group and evaluate again.
    """

    id: str
    values: dict[str, "Value | Failed"]
    group: Any

    def __new__(
        cls, title: str, id: str, values: dict[str, "Value | Failed"], group: Any = None
    ) -> "Row":
        row = super().__new__(cls, title)
        row.id = id
        row.values = values
        row.group = group
        return row


class Missing(Exception):
    """The property ``name`` of the related rows of ``group`` is to be read first, or of the
    row itself without a group."""

    def __init__(self, group: Any, name: str) -> None:
        super().__init__(name)
        self.group = group
        self.name = name


class FormulaError(Exception):
    def __init__(
        self, message: str, position: int | None = None, *, code: str | None = None
    ) -> None:
        super().__init__(message)
        self.message = message
        self.position = position
        # Set when the caller tells this error apart: :data:`TOO_LARGE` (see ``compute``).
        self.code = code


# --- Tokens -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Token:
    kind: str  # number, string, name, op, end
    value: Any
    position: int
    end: int


# A dot after digits is a decimal point, unless a call follows it (``2.abs()``), apart from
# an exponent (``2.e3``): ``1.and true`` is ``1. and true``.
_NUMBER = re.compile(r"(\d+(\.(?:(?=[eE][+-]?\d)|(?![A-Za-z_]\w*\s*\())\d*)?|\.\d+)([eE][+-]?\d+)?")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_OPERATORS = ("==", "!=", "<=", ">=", "&&", "||", "+", "-", "*", "/", "%", "^", "<", ">", "!")
_PUNCTUATION = ("(", ")", ",", ".", "[", "]")
_ESCAPES = {'"': '"', "'": "'", "\\": "\\", "n": "\n", "t": "\t"}


def tokenize(source: str) -> list[Token]:
    if len(source) > MAX_SOURCE:
        raise FormulaError(f"A formula is limited to {MAX_SOURCE} characters")
    tokens: list[Token] = []
    index = 0
    while index < len(source):
        char = source[index]
        if char.isspace():
            index += 1
            continue
        start = index
        if char in "\"'":
            index += 1
            parts: list[str] = []
            while True:
                if index >= len(source):
                    raise FormulaError("Text is not closed", start)
                current = source[index]
                if current == char:
                    index += 1
                    break
                if current == "\\":
                    escaped = source[index + 1 : index + 2]
                    if escaped not in _ESCAPES:
                        raise FormulaError("Unknown escape in text", index)
                    parts.append(_ESCAPES[escaped])
                    index += 2
                    continue
                parts.append(current)
                index += 1
            tokens.append(Token("string", "".join(parts), start, index))
            continue
        number = _NUMBER.match(source, index)
        if number:
            value = float(number.group())
            if not math.isfinite(value):
                raise FormulaError("Number too large", start)
            index = number.end()
            tokens.append(Token("number", value, start, index))
            continue
        name = _NAME.match(source, index)
        if name:
            index = name.end()
            tokens.append(Token("name", name.group(), start, index))
            continue
        symbol = next(
            (op for op in (*_OPERATORS, *_PUNCTUATION) if source.startswith(op, index)), None
        )
        if symbol is None:
            raise FormulaError(f"Unexpected character {char!r}", start)
        index += len(symbol)
        tokens.append(Token("op", symbol, start, index))
    tokens.append(Token("end", None, len(source), len(source)))
    return tokens


# --- Syntax tree ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Literal:
    value: Value


@dataclass(frozen=True, slots=True)
class Prop:
    name: str
    position: int


@dataclass(frozen=True, slots=True)
class Unary:
    op: str
    operand: "Node"
    position: int


@dataclass(frozen=True, slots=True)
class Binary:
    op: str
    left: "Node"
    right: "Node"
    position: int


@dataclass(frozen=True, slots=True)
class Call:
    name: str
    args: tuple["Node", ...]
    position: int


@dataclass(frozen=True, slots=True)
class Member:
    """``target.prop("Name")``: a property of the related row ``target``."""

    target: "Node"
    name: str
    position: int


@dataclass(frozen=True, slots=True)
class Variable:
    """``current`` or ``index`` inside the item argument of a list function."""

    name: str
    position: int


@dataclass(frozen=True, slots=True)
class ListOf:
    items: tuple["Node", ...]
    position: int


type Node = Literal | Prop | Unary | Binary | Call | Member | Variable | ListOf

_COMPARISONS = ("==", "!=", "<", "<=", ">", ">=")
# Functions whose second argument is evaluated once per item, with ``current`` and ``index``.
ITEM_FUNCTIONS = ("map", "filter", "find", "some", "every", "sort")


class _Parser:
    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = tokens
        self.index = 0
        self.nodes = 0
        self.depth = 0
        # How many item arguments of list functions enclose the current position.
        self.items = 0

    @property
    def current(self) -> Token:
        return self.tokens[self.index]

    def advance(self) -> Token:
        token = self.tokens[self.index]
        self.index += 1
        return token

    def at(self, *values: str) -> bool:
        token = self.current
        return (token.kind == "op" and token.value in values) or (
            token.kind == "name" and token.value in values
        )

    def expect(self, value: str) -> Token:
        if not (self.current.kind == "op" and self.current.value == value):
            raise FormulaError(f"Expected {value!r}", self.current.position)
        return self.advance()

    def node(self, node: Node) -> Node:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise FormulaError("This formula is too long")
        return node

    def nested(self, parse: Callable[[], Node]) -> Node:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise FormulaError("This formula is nested too deeply", self.current.position)
        try:
            return parse()
        finally:
            self.depth -= 1

    def parse(self) -> Node:
        if self.current.kind == "end":
            raise FormulaError("The formula is empty", 0)
        node = self.expression()
        if self.current.kind != "end":
            raise FormulaError(
                "Unexpected text after the end of the formula", self.current.position
            )
        return node

    def expression(self) -> Node:
        return self.nested(self.disjunction)

    def disjunction(self) -> Node:
        left = self.conjunction()
        while self.at("or", "||") and not self._is_call():
            token = self.advance()
            left = self.node(Binary("or", left, self.conjunction(), token.position))
        return left

    def conjunction(self) -> Node:
        left = self.negation()
        while self.at("and", "&&") and not self._is_call():
            token = self.advance()
            left = self.node(Binary("and", left, self.negation(), token.position))
        return left

    def negation(self) -> Node:
        if self.at("not", "!"):
            token = self.advance()
            return self.node(Unary("not", self.nested(self.negation), token.position))
        return self.comparison()

    def comparison(self) -> Node:
        left = self.additive()
        while self.current.kind == "op" and self.current.value in _COMPARISONS:
            token = self.advance()
            left = self.node(Binary(token.value, left, self.additive(), token.position))
        return left

    def additive(self) -> Node:
        left = self.multiplicative()
        while self.at("+", "-"):
            token = self.advance()
            left = self.node(Binary(token.value, left, self.multiplicative(), token.position))
        return left

    def multiplicative(self) -> Node:
        left = self.unary()
        while self.at("*", "/", "%"):
            token = self.advance()
            left = self.node(Binary(token.value, left, self.unary(), token.position))
        return left

    def unary(self) -> Node:
        if self.at("-"):
            token = self.advance()
            return self.node(Unary("-", self.nested(self.unary), token.position))
        if self.at("+"):
            self.advance()
            return self.nested(self.unary)
        return self.power()

    def power(self) -> Node:
        base = self.postfix(self.primary())
        if self.at("^"):
            token = self.advance()
            return self.node(Binary("^", base, self.nested(self.unary), token.position))
        return base

    def _is_call(self) -> bool:
        following = self.tokens[self.index + 1]
        return following.kind == "op" and following.value == "("

    def postfix(self, target: Node) -> Node:
        """Method calls on ``target``: ``.name(args)``, and ``.prop("Name")`` on a row."""
        while self.at("."):
            dot = self.advance()
            name = self.current
            if name.kind != "name" or not self._is_call():
                raise FormulaError("Expected a function after '.'", dot.position)
            if name.value == "prop":
                self.advance()
                self.expect("(")
                argument = self.current
                after = self.tokens[self.index + 1] if argument.kind == "string" else None
                if after is None or not (after.kind == "op" and after.value == ")"):
                    raise FormulaError(
                        ".prop() takes the name of a property in quotes", name.position
                    )
                self.advance()
                self.expect(")")
                target = self.node(Member(target, argument.value, name.position))
            else:
                target = self.call(target)
        return target

    def primary(self) -> Node:
        token = self.current
        if token.kind in ("number", "string"):
            self.advance()
            return self.node(Literal(token.value))
        if token.kind == "op" and token.value == "(":
            self.advance()
            inner = self.expression()
            self.expect(")")
            return inner
        if token.kind == "op" and token.value == "[":
            self.advance()
            items: list[Node] = []
            if not self.at("]"):
                items.append(self.expression())
                while self.at(","):
                    self.advance()
                    items.append(self.expression())
            self.expect("]")
            return self.node(ListOf(tuple(items), token.position))
        if token.kind == "name":
            if token.value in ("true", "false"):
                self.advance()
                return self.node(Literal(token.value == "true"))
            if self._is_call():
                return self.call()
            if token.value in ("current", "index"):
                if not self.items:
                    names = [f"{name}()" for name in ITEM_FUNCTIONS]
                    raise FormulaError(
                        f"{token.value} can only be used inside "
                        f"{', '.join(names[:-1])} or {names[-1]}",
                        token.position,
                    )
                self.advance()
                return self.node(Variable(token.value, token.position))
            raise FormulaError(
                f'Unknown name {token.value!r}: use prop("{token.value}") for a property',
                token.position,
            )
        if token.kind == "end":
            raise FormulaError("The formula ends too early", token.position)
        raise FormulaError(f"Unexpected {token.value!r}", token.position)

    def call(self, target: Node | None = None) -> Node:
        name = self.advance()
        self.expect("(")
        args: list[Node] = [] if target is None else [target]
        if not self.at(")"):
            args.append(self.argument(name.value, len(args)))
            while self.at(","):
                self.advance()
                args.append(self.argument(name.value, len(args)))
        self.expect(")")
        if name.value == "prop" and target is None:
            if (
                len(args) != 1
                or not isinstance(args[0], Literal)
                or not isinstance(args[0].value, str)
            ):
                raise FormulaError("prop() takes the name of a property in quotes", name.position)
            return self.node(Prop(args[0].value, name.position))
        function = FUNCTIONS.get(name.value)
        if function is None:
            raise FormulaError(f"Unknown function {name.value!r}", name.position)
        low, high = function.arity
        if len(args) < low or (high is not None and len(args) > high):
            raise FormulaError(f"Wrong number of arguments for {name.value}()", name.position)
        return self.node(Call(name.value, tuple(args), name.position))

    def argument(self, function: str, position: int) -> Node:
        if function not in ITEM_FUNCTIONS or position != 1:
            return self.expression()
        self.items += 1
        try:
            return self.expression()
        finally:
            self.items -= 1


def parse(source: str) -> Node:
    """The syntax tree of a formula; raises :class:`FormulaError` with a position."""
    return _Parser(tokenize(source)).parse()


def references(node: Node) -> list[str]:
    """Names of the properties a formula reads, in order of appearance, once each."""
    found: list[str] = []

    def walk(current: Node) -> None:
        if isinstance(current, Prop):
            if current.name not in found:
                found.append(current.name)
        elif isinstance(current, Unary):
            walk(current.operand)
        elif isinstance(current, Binary):
            walk(current.left)
            walk(current.right)
        elif isinstance(current, Call):
            for arg in current.args:
                walk(arg)
        elif isinstance(current, Member):
            walk(current.target)
        elif isinstance(current, ListOf):
            for item in current.items:
                walk(item)

    walk(node)
    return found


_NONE: frozenset[str] = frozenset()
# Rows that might come from any database.
_ELSEWHERE = frozenset(["\0"])
# Functions whose result holds rows of their first argument, and only those.
_KEEPS_ROWS = (
    "filter",
    "sort",
    "slice",
    "reverse",
    "unique",
    "first",
    "last",
    "at",
    "find",
    "flat",
)


def _row_members(
    node: Node, name: str, links: Mapping[str, Mapping[str, str]], database: str, target: str
) -> set[int]:
    """Positions of the ``.prop("name")`` that only read rows of the database ``target``, as far
    as the formula of ``database`` shows where its rows come from. ``links`` gives, for each
    database, the database each of its relations leads to, by name."""
    found: set[int] = set()

    def leads(origin: frozenset[str] | None, relation: str) -> frozenset[str]:
        """The databases the rows read through ``relation`` on rows of ``origin`` belong to."""
        if not origin or not origin.isdisjoint(_ELSEWHERE):
            return _ELSEWHERE
        reached = {links.get(source, {}).get(relation) for source in origin}
        return _ELSEWHERE if None in reached else frozenset(reached)

    def sources(current: Node, scopes: tuple[frozenset[str], ...]) -> frozenset[str] | None:
        """The databases the rows of a value belong to; None when it cannot hold rows."""
        if isinstance(current, Prop):
            return leads(frozenset([database]), current.name)
        if isinstance(current, Variable):
            return scopes[-1] if current.name == "current" else None
        if isinstance(current, Member):
            return leads(sources(current.target, scopes), current.name)
        if isinstance(current, Call) and current.name in _KEEPS_ROWS:
            return sources(current.args[0], scopes)
        if isinstance(current, Call) and current.name == "map":
            return sources(current.args[1], (*scopes, sources(current.args[0], scopes) or _NONE))
        if isinstance(current, Call) and current.name == "concat":
            parts = [sources(arg, scopes) for arg in current.args]
            return frozenset().union(*(part for part in parts if part))
        if isinstance(current, Call) and current.name == "if":
            parts = [sources(arg, scopes) for arg in current.args[1:]]
            return frozenset().union(*(part for part in parts if part))
        if isinstance(current, ListOf):
            parts = [sources(item, scopes) for item in current.items]
            return frozenset().union(*(part for part in parts if part))
        if isinstance(current, Literal | Unary | Binary):
            return None
        # Rows of any other function: they might come from elsewhere.
        return _ELSEWHERE

    def walk(current: Node, scopes: tuple[frozenset[str], ...]) -> None:
        if isinstance(current, Member):
            origin = sources(current.target, scopes)
            if current.name == name and origin and origin <= {target}:
                found.add(current.position)
            walk(current.target, scopes)
        elif isinstance(current, Unary):
            walk(current.operand, scopes)
        elif isinstance(current, Binary):
            walk(current.left, scopes)
            walk(current.right, scopes)
        elif isinstance(current, Call):
            for position, arg in enumerate(current.args):
                if current.name in ITEM_FUNCTIONS and position == 1:
                    walk(arg, (*scopes, sources(current.args[0], scopes) or _NONE))
                else:
                    walk(arg, scopes)
        elif isinstance(current, ListOf):
            for item in current.items:
                walk(item, scopes)

    walk(node, ())
    return found


def rename_references(
    source: str,
    old: str,
    new: str,
    links: Mapping[str, Mapping[str, str]] | None = None,
    *,
    database: str = "",
    target: str = "",
) -> str:
    """The formula of the database ``database`` with ``prop("old")`` of the database
    ``target`` rewritten as ``prop("new")``.

    ``prop("old")`` is the property of the row itself: rewritten when both databases are the
    same. ``.prop("old")`` on related rows is rewritten when those rows can only be rows of
    ``target``, following ``links``: for each database, the database each of its relations
    leads to, by name, through as many relations as the formula follows.
    Works on tokens, so text that merely contains the name is left alone. A
    formula that does not tokenize is returned unchanged.
    """
    try:
        tokens = tokenize(source)
    except FormulaError:
        return source
    members: set[int] = set()
    if links:
        with contextlib.suppress(FormulaError):
            members = _row_members(parse(source), old, links, database, target)
    local = database == target
    quoted = '"' + new.replace("\\", "\\\\").replace('"', '\\"') + '"'
    result, last = [], 0
    for index, token in enumerate(tokens[:-3]):
        argument = tokens[index + 2]
        method = index and tokens[index - 1].kind == "op" and tokens[index - 1].value == "."
        if (
            token.kind == "name"
            and token.value == "prop"
            and (token.position in members if method else local)
            and tokens[index + 1].value == "("
            and argument.kind == "string"
            and argument.value == old
            and tokens[index + 3].value == ")"
        ):
            result.append(source[last : argument.position])
            result.append(quoted)
            last = argument.end
    result.append(source[last:])
    return "".join(result)


# --- Values -----------------------------------------------------------------


def type_name(value: Value) -> str:
    if value is None:
        return "empty"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, date):
        return "date"
    return "list"


def to_json(value: Value) -> dict[str, Any]:
    """The typed JSON of a result: ``{"type": ..., "value": ...}``."""
    return {"type": type_name(value), "value": json_value(value)}


def json_value(value: Value) -> Any:
    if isinstance(value, float):
        return int(value) if value.is_integer() and abs(value) < 2**53 else value
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, list):
        return [json_value(item) for item in value]
    return value


def format_value(value: Value) -> str:
    """A value as text, the way ``format()`` and text concatenation show it."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        return repr(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, list):
        return ", ".join(format_value(item) for item in value)
    # Plain text, also for a related row: its title, no longer the row.
    return str(value)


def is_empty(value: Value) -> bool:
    return value is None or value == "" or value == [] or value is False or value == 0


def as_datetime(value: date) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime(value.year, value.month, value.day, tzinfo=UTC)


# --- Evaluation -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Function:
    arity: tuple[int, int | None]
    implementation: Callable[..., Value]
    # Lazy functions receive the unevaluated arguments and the evaluator.
    lazy: bool = False
    # Whether the function reads every item of the lists it is given.
    visits: bool = True


@dataclass(slots=True)
class Spent:
    """What evaluations of one formula used, against the limits above. Given again to
    :func:`evaluate` when it is evaluated again, it keeps counting."""

    steps: int = 0
    visits: int = 0
    mapped: int = 0
    # Steps and list items read together, across evaluations, past which the evaluation is
    # too large: what the caller still allows of its own budget.
    ceiling: int | None = None


class _Evaluator:
    def __init__(
        self, props: Mapping[str, Value | Failed | Unread], now: datetime, spent: Spent
    ) -> None:
        self.props = props
        self.now = now
        self.spent = spent
        # The item and position of each list function being evaluated, the innermost last.
        self.scopes: list[tuple[Value, int]] = []

    def eval(self, node: Node) -> Value:
        self.spent.steps += 1
        if self.spent.steps > MAX_STEPS:
            raise FormulaError("This formula takes too long to evaluate", code=TOO_LARGE)
        self.charged()
        if isinstance(node, Literal):
            return node.value
        if isinstance(node, Prop):
            if node.name not in self.props:
                raise FormulaError(f"Unknown property {node.name!r}", node.position)
            value = self.props[node.name]
            if isinstance(value, Unread):
                raise Missing(None, node.name)
            if isinstance(value, Failed):
                raise FormulaError(value.message, node.position, code=value.code)
            return value
        if isinstance(node, Variable):
            item, position = self.scopes[-1]
            return item if node.name == "current" else float(position)
        if isinstance(node, Member):
            return self.member(node)
        if isinstance(node, ListOf):
            return _checked([self.eval(item) for item in node.items])
        if isinstance(node, Unary):
            operand = self.eval(node.operand)
            if node.op == "not":
                return not _truthy(operand)
            if operand is None:
                return None
            return -_number(operand, "-")
        if isinstance(node, Binary):
            return self.binary(node)
        function = FUNCTIONS[node.name]
        if function.lazy:
            return function.implementation(self, node.args)
        args = [self.eval(arg) for arg in node.args]
        if function.visits:
            self.visit(*args)
        try:
            return _checked(function.implementation(self, *args))
        except FormulaError:
            raise
        except (OverflowError, ValueError, ZeroDivisionError) as error:
            raise FormulaError(f"{node.name}(): {error}", node.position) from error

    def visit(self, *values: Value) -> None:
        """Charge the items of the lists a function or a comparison reads."""
        self.spent.visits += sum(_count(value) for value in values if isinstance(value, list))
        if self.spent.visits > MAX_VISITS:
            raise FormulaError("This formula takes too long to evaluate", code=TOO_LARGE)
        self.charged()

    def charged(self) -> None:
        """Stop once the work so far is past what the caller allows."""
        spent = self.spent
        if spent.ceiling is not None and spent.steps + spent.visits > spent.ceiling:
            raise FormulaError("Too large to compute", code=TOO_LARGE)

    def member(self, node: Member) -> Value:
        row = self.eval(node.target)
        if row is None:
            return None
        if not isinstance(row, Row):
            raise FormulaError(
                f".prop() reads a property of a related row, not of {type_name(row)}",
                node.position,
            )
        if node.name not in row.values:
            if row.group is not None:
                raise Missing(row.group, node.name)
            raise FormulaError(f"Unknown property {node.name!r} of a related row", node.position)
        value = row.values[node.name]
        if isinstance(value, Failed):
            raise FormulaError(value.message, node.position, code=value.code)
        return value

    def each(self, items: list[Value], body: Node) -> Iterator[tuple[Value, Value]]:
        """Each item with the value of ``body`` for it, ``current`` and ``index`` set."""
        for position, item in enumerate(items):
            self.scopes.append((item, position))
            try:
                result = self.eval(body)
            finally:
                self.scopes.pop()
            yield item, result

    def binary(self, node: Binary) -> Value:
        if node.op == "and":
            return _truthy(self.eval(node.left)) and _truthy(self.eval(node.right))
        if node.op == "or":
            return _truthy(self.eval(node.left)) or _truthy(self.eval(node.right))
        left, right = self.eval(node.left), self.eval(node.right)
        if node.op in _COMPARISONS:
            self.visit(left, right)
            return _compare(node.op, left, right)
        if node.op == "+" and (isinstance(left, str) or isinstance(right, str)):
            self.visit(left, right)
            return _text(format_value(left) + format_value(right))
        if left is None or right is None:
            return None
        a, b = _number(left, node.op), _number(right, node.op)
        try:
            if node.op == "+":
                result = a + b
            elif node.op == "-":
                result = a - b
            elif node.op == "*":
                result = a * b
            elif node.op == "/":
                result = a / b
            elif node.op == "%":
                result = math.fmod(a, b)
            else:
                result = math.pow(a, b)
        except ZeroDivisionError as error:
            raise FormulaError("Division by zero", node.position) from error
        except (OverflowError, ValueError) as error:
            raise FormulaError("The result is not a valid number", node.position) from error
        return _checked(result)


def _checked(value: Value) -> Value:
    if isinstance(value, float) and not math.isfinite(value):
        raise FormulaError("The result is not a valid number")
    if isinstance(value, str) and len(value) > MAX_TEXT:
        raise FormulaError(f"Text results are limited to {MAX_TEXT} characters")
    if isinstance(value, list) and _count(value) > MAX_LIST:
        raise _too_many()
    return value


def _too_many() -> FormulaError:
    """A list past :data:`MAX_LIST`: it depends on how many rows the values come from, so
    nothing is to be counted from the cell, like past a limit of the work."""
    return FormulaError(f"Lists are limited to {MAX_LIST} items", code=TOO_LARGE)


def _count(items: list[Any]) -> int:
    """Items of a list, those of the lists in it included; stops counting past the limit."""
    total = len(items)
    for item in items:
        if total > MAX_LIST:
            break
        if isinstance(item, list):
            total += _count(item)
    return total


def _text(value: str) -> str:
    return _checked(value)  # type: ignore[return-value]


def _truthy(value: Value) -> bool:
    if isinstance(value, bool):
        return value
    return not is_empty(value)


def _number(value: Value, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FormulaError(f"{where} expects numbers, not {type_name(value)}")
    return float(value)


def _comparable(left: Value, right: Value) -> tuple[Any, Any] | None:
    if isinstance(left, bool) or isinstance(right, bool):
        if isinstance(left, bool) and isinstance(right, bool):
            return left, right
        return None
    if isinstance(left, int | float) and isinstance(right, int | float):
        return left, right
    if isinstance(left, str) and isinstance(right, str):
        return left, right
    if isinstance(left, date) and isinstance(right, date):
        return as_datetime(left), as_datetime(right)
    return None


def _compare(op: str, left: Value, right: Value) -> bool:
    pair = _comparable(left, right)
    if op in ("==", "!="):
        equal = pair[0] == pair[1] if pair else (left == right if left is None else False)
        if pair is None and isinstance(left, list) and isinstance(right, list):
            equal = len(left) == len(right) and all(
                _compare("==", a, b) for a, b in zip(left, right, strict=True)
            )
        return equal if op == "==" else not equal
    if left is None or right is None:
        return False
    if pair is None:
        raise FormulaError(f"Cannot compare {type_name(left)} with {type_name(right)}")
    a, b = pair
    return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


def evaluate(
    node: Node,
    props: Mapping[str, Value | Failed | Unread],
    *,
    now: datetime | None = None,
    spent: Spent | None = None,
) -> Value:
    """Evaluate a parsed formula with the values of the properties it reads, by name."""
    evaluator = _Evaluator(props, now or datetime.now(UTC), spent or Spent())
    return _plain(_checked(evaluator.eval(node)))


def _plain(value: Value) -> Value:
    """A result without related rows: each one becomes its title."""
    if isinstance(value, Row):
        return str(value)
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


# --- Functions --------------------------------------------------------------


def _if(evaluator: _Evaluator, args: Sequence[Node]) -> Value:
    return evaluator.eval(args[1] if _truthy(evaluator.eval(args[0])) else args[2])


def _and(evaluator: _Evaluator, args: Sequence[Node]) -> Value:
    return all(_truthy(evaluator.eval(arg)) for arg in args)


def _or(evaluator: _Evaluator, args: Sequence[Node]) -> Value:
    return any(_truthy(evaluator.eval(arg)) for arg in args)


def _string(value: Value, function: str) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return str(value)
    raise FormulaError(f"{function}() expects text, not {type_name(value)}")


def _concat(_: _Evaluator, *args: Value) -> Value:
    if args and all(isinstance(arg, list) for arg in args):
        return [item for arg in args for item in arg]  # type: ignore[union-attr]
    return _text("".join(format_value(arg) for arg in args))


def _length(_: _Evaluator, value: Value) -> Value:
    if value is None:
        return 0.0
    if isinstance(value, str | list):
        return float(len(value))
    raise FormulaError(f"length() expects text or a list, not {type_name(value)}")


def _contains(_: _Evaluator, haystack: Value, needle: Value) -> Value:
    if isinstance(haystack, list):
        return any(_compare("==", item, needle) for item in haystack)
    return format_value(needle) in _string(haystack, "contains")


def _replace(_: _Evaluator, value: Value, old: Value, new: Value) -> Value:
    text, old_text, new_text = (_string(v, "replace") for v in (value, old, new))
    if not old_text:
        return text
    growth = text.count(old_text) * (len(new_text) - len(old_text))
    if len(text) + growth > MAX_TEXT:
        raise FormulaError(f"Text results are limited to {MAX_TEXT} characters")
    return text.replace(old_text, new_text)


def _numbers(args: Sequence[Value], function: str) -> list[float]:
    flat: list[Value] = []
    for arg in args:
        flat.extend(arg if isinstance(arg, list) else [arg])
    return [_number(value, f"{function}()") for value in flat if value is not None]


def _round(_: _Evaluator, value: Value, digits: Value = 0.0) -> Value:
    if value is None:
        return None
    places = int(_number(digits, "round()"))
    if not 0 <= places <= 10:
        raise FormulaError("round() keeps between 0 and 10 decimal places")
    scale = 10.0**places
    number = _number(value, "round()")
    return math.copysign(math.floor(abs(number) * scale + 0.5) / scale, number)


def _unary_number(function: Callable[[float], float], name: str) -> Callable[..., Value]:
    def implementation(_: _Evaluator, value: Value) -> Value:
        if value is None:
            return None
        return float(function(_number(value, f"{name}()")))

    return implementation


def _extreme(choose: Callable[..., Any], name: str) -> Callable[..., Value]:
    def implementation(_: _Evaluator, *args: Value) -> Value:
        flat: list[Value] = []
        for arg in args:
            flat.extend(arg if isinstance(arg, list) else [arg])
        flat = [value for value in flat if value is not None]
        if not flat:
            return None
        if all(isinstance(value, date) for value in flat):
            return choose(flat, key=as_datetime)
        return choose(_numbers(flat, name))

    return implementation


def _date(value: Value, function: str) -> date:
    if isinstance(value, date):
        return value
    raise FormulaError(f"{function}() expects a date, not {type_name(value)}")


_UNITS = ("years", "quarters", "months", "weeks", "days", "hours", "minutes", "seconds")


def _unit(value: Value, function: str) -> str:
    unit = _string(value, function).lower()
    if not unit.endswith("s"):
        unit += "s"
    if unit not in _UNITS:
        raise FormulaError(f"{function}() units are {', '.join(_UNITS)}")
    return unit


def _add_months(value: date, months: int) -> date:
    total = value.year * 12 + value.month - 1 + months
    year, month = divmod(total, 12)
    if not 1 <= year <= 9999:
        raise FormulaError("The date is out of range")
    days = [31, 29 if year % 4 == 0 and (year % 100 or year % 400 == 0) else 28, 31, 30, 31, 30]
    days += [31, 31, 30, 31, 30, 31]
    return value.replace(year=year, month=month + 1, day=min(value.day, days[month]))


def _date_add(_: _Evaluator, value: Value, amount: Value, unit: Value) -> Value:
    if value is None:
        return None
    start, count, name = (
        _date(value, "dateAdd"),
        _number(amount, "dateAdd()"),
        _unit(unit, "dateAdd"),
    )
    if abs(count) > 1e7:
        raise FormulaError("The date is out of range")
    try:
        if name in ("years", "quarters", "months"):
            months = int(count) * {"years": 12, "quarters": 3, "months": 1}[name]
            return _add_months(start, months)
        seconds = {"weeks": 604800, "days": 86400, "hours": 3600, "minutes": 60, "seconds": 1}
        delta = timedelta(seconds=count * seconds[name])
        if name in ("weeks", "days") and not isinstance(start, datetime) and count.is_integer():
            return start + delta
        return as_datetime(start) + delta
    except OverflowError as error:
        raise FormulaError("The date is out of range") from error


def _date_between(_: _Evaluator, first: Value, second: Value, unit: Value) -> Value:
    if first is None or second is None:
        return None
    a = as_datetime(_date(first, "dateBetween"))
    b = as_datetime(_date(second, "dateBetween"))
    name = _unit(unit, "dateBetween")
    if name in ("years", "quarters", "months"):
        months = (a.year - b.year) * 12 + a.month - b.month
        later, earlier, sign = (a, b, 1) if a >= b else (b, a, -1)
        if (later.day, later.time()) < (earlier.day, earlier.time()):
            months -= sign
        return float(int(months / {"years": 12, "quarters": 3, "months": 1}[name]))
    seconds = {"weeks": 604800, "days": 86400, "hours": 3600, "minutes": 60, "seconds": 1}
    return float(int((a - b).total_seconds() / seconds[name]))


_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_DATE_TOKENS = re.compile(r"\[[^\]]*\]|YYYY|YY|MMMM|MMM|MM|M|DD|D|dddd|ddd|HH|H|hh|h|mm|ss|A")


def _format_date(_: _Evaluator, value: Value, pattern: Value = None) -> Value:
    if value is None:
        return ""
    moment = _date(value, "formatDate")
    has_time = isinstance(moment, datetime)
    if pattern is None:
        pattern = "YYYY-MM-DD HH:mm" if has_time else "YYYY-MM-DD"
    text = _string(pattern, "formatDate")
    if len(text) > 100:
        raise FormulaError("formatDate() patterns are limited to 100 characters")
    if has_time:
        moment = moment.astimezone(UTC)  # type: ignore[union-attr]

    def token(match: re.Match[str]) -> str:
        code = match.group()
        if code.startswith("["):
            return code[1:-1]
        hour = moment.hour if has_time else 0  # type: ignore[union-attr]
        minute = moment.minute if has_time else 0  # type: ignore[union-attr]
        second = moment.second if has_time else 0  # type: ignore[union-attr]
        return {
            "YYYY": f"{moment.year:04d}",
            "YY": f"{moment.year % 100:02d}",
            "MMMM": _MONTHS[moment.month - 1],
            "MMM": _MONTHS[moment.month - 1][:3],
            "MM": f"{moment.month:02d}",
            "M": str(moment.month),
            "DD": f"{moment.day:02d}",
            "D": str(moment.day),
            "dddd": _DAYS[moment.weekday()],
            "ddd": _DAYS[moment.weekday()][:3],
            "HH": f"{hour:02d}",
            "H": str(hour),
            "hh": f"{(hour % 12) or 12:02d}",
            "h": str((hour % 12) or 12),
            "mm": f"{minute:02d}",
            "ss": f"{second:02d}",
            "A": "AM" if hour < 12 else "PM",
        }[code]

    return _DATE_TOKENS.sub(token, text)


def _to_number(_: _Evaluator, value: Value) -> Value:
    if value is None:
        return None
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, date):
        return float(int(as_datetime(value).timestamp() * 1000))
    if isinstance(value, str):
        try:
            number = float(value.strip().replace(",", ""))
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    raise FormulaError("toNumber() cannot read a list")


def _list(value: Value, function: str) -> list[Value]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    raise FormulaError(f"{function}() expects a list, not {type_name(value)}")


def _map(evaluator: _Evaluator, args: Sequence[Node]) -> Value:
    result = []
    for _, value in evaluator.each(_list(evaluator.eval(args[0]), "map"), args[1]):
        evaluator.spent.mapped += _size(value)
        if evaluator.spent.mapped > MAX_MAPPED:
            raise FormulaError("map() produces too much", code=TOO_LARGE)
        result.append(value)
    return _checked(result)


def _size(value: Value) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list):
        return sum(_size(item) for item in value) + 1
    return 1


def _filter(evaluator: _Evaluator, args: Sequence[Node]) -> Value:
    items = _list(evaluator.eval(args[0]), "filter")
    return _checked([item for item, keep in evaluator.each(items, args[1]) if _truthy(keep)])


def _find(evaluator: _Evaluator, args: Sequence[Node]) -> Value:
    items = _list(evaluator.eval(args[0]), "find")
    return next((item for item, found in evaluator.each(items, args[1]) if _truthy(found)), None)


def _some(evaluator: _Evaluator, args: Sequence[Node]) -> Value:
    items = _list(evaluator.eval(args[0]), "some")
    return any(_truthy(value) for _, value in evaluator.each(items, args[1]))


def _every(evaluator: _Evaluator, args: Sequence[Node]) -> Value:
    items = _list(evaluator.eval(args[0]), "every")
    return all(_truthy(value) for _, value in evaluator.each(items, args[1]))


_ORDER = ("number", "text", "date", "boolean")


def _sort(evaluator: _Evaluator, args: Sequence[Node]) -> Value:
    """Items in ascending order of themselves, or of the second argument; empty ones last."""
    items = _list(evaluator.eval(args[0]), "sort")
    evaluator.visit(items)
    keyed = (
        list(evaluator.each(items, args[1])) if len(args) > 1 else [(item, item) for item in items]
    )
    kinds = {type_name(key) for _, key in keyed} - {"empty"}
    if unordered := kinds - set(_ORDER):
        raise FormulaError(f"sort() cannot order {unordered.pop()} values")
    if len(kinds) > 1:
        raise FormulaError(f"sort() cannot order {' and '.join(sorted(kinds))} values together")

    def order(pair: tuple[Value, Value]) -> tuple[bool, Any]:
        key = pair[1]
        if key is None:
            return True, 0
        return False, as_datetime(key) if isinstance(key, date) else key

    return _checked([item for item, _ in sorted(keyed, key=order)])


def _whole(value: Value, function: str) -> int:
    number = _number(value, f"{function}()")
    if not number.is_integer():
        raise FormulaError(f"{function}() expects a whole number, not {format_value(number)}")
    return int(number)


def _at(_: _Evaluator, value: Value, position: Value) -> Value:
    items = _list(value, "at")
    index = _whole(position, "at")
    return items[index] if -len(items) <= index < len(items) else None


def _slice(_: _Evaluator, value: Value, start: Value, end: Value = None) -> Value:
    items = _list(value, "slice")
    last = None if end is None else _whole(end, "slice")
    return items[_whole(start, "slice") : last]


def _join(_: _Evaluator, value: Value, separator: Value) -> Value:
    items, between = _list(value, "join"), _string(separator, "join")
    size = sum(len(format_value(item)) for item in items) + len(between) * len(items)
    if size > MAX_TEXT + len(between):
        raise FormulaError(f"Text results are limited to {MAX_TEXT} characters")
    return _text(between.join(format_value(item) for item in items))


def _key(value: Value) -> Any:
    if isinstance(value, Row):
        return ("row", value.id)
    if isinstance(value, list):
        return ("list", tuple(_key(item) for item in value))
    if isinstance(value, date):
        return ("date", as_datetime(value))
    return (type_name(value), value)


def _unique(_: _Evaluator, value: Value) -> Value:
    seen: set[Any] = set()
    result = []
    for item in _list(value, "unique"):
        key = _key(item)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _flat(_: _Evaluator, value: Value) -> Value:
    items = _list(value, "flat")
    if sum(len(item) if isinstance(item, list) else 1 for item in items) > MAX_LIST:
        raise _too_many()
    return [part for item in items for part in (item if isinstance(item, list) else [item])]


def _sum(_: _Evaluator, *args: Value) -> Value:
    numbers = _numbers(args, "sum")
    try:
        return math.fsum(numbers)
    except OverflowError:
        pass
    # A partial sum went past the largest number: added up exactly, only the total has to fit.
    try:
        return float(sum(map(Fraction, numbers), Fraction(0)))
    except OverflowError as error:
        raise FormulaError("The result is not a valid number") from error


def _average(_: _Evaluator, *args: Value) -> Value:
    numbers = _numbers(args, "average")
    # Computed exactly, then rounded: no overflow and no rounding of the sum on the way.
    return float(statistics.mean(numbers)) if numbers else None


FUNCTIONS: dict[str, Function] = {
    "if": Function((3, 3), _if, lazy=True),
    "and": Function((1, None), _and, lazy=True),
    "or": Function((1, None), _or, lazy=True),
    "not": Function((1, 1), lambda _, value: not _truthy(value)),
    "concat": Function((1, None), _concat),
    "length": Function((1, 1), _length, visits=False),
    "contains": Function((2, 2), _contains),
    "lower": Function((1, 1), lambda _, value: _string(value, "lower").lower()),
    "upper": Function((1, 1), lambda _, value: _text(_string(value, "upper").upper())),
    "replace": Function((3, 3), _replace),
    "round": Function((1, 2), _round),
    "floor": Function((1, 1), _unary_number(math.floor, "floor")),
    "ceil": Function((1, 1), _unary_number(math.ceil, "ceil")),
    "abs": Function((1, 1), _unary_number(abs, "abs")),
    "min": Function((1, None), _extreme(min, "min")),
    "max": Function((1, None), _extreme(max, "max")),
    "now": Function((0, 0), lambda evaluator: evaluator.now),
    "today": Function((0, 0), lambda evaluator: evaluator.now.astimezone(UTC).date()),
    "dateAdd": Function((3, 3), _date_add),
    "dateBetween": Function((3, 3), _date_between),
    "formatDate": Function((1, 2), _format_date),
    "empty": Function((1, 1), lambda _, value: is_empty(value), visits=False),
    "toNumber": Function((1, 1), _to_number),
    "format": Function((1, 1), lambda _, value: _text(format_value(value))),
    "map": Function((2, 2), _map, lazy=True),
    "filter": Function((2, 2), _filter, lazy=True),
    "find": Function((2, 2), _find, lazy=True),
    "some": Function((2, 2), _some, lazy=True),
    "every": Function((2, 2), _every, lazy=True),
    "sort": Function((1, 2), _sort, lazy=True),
    "first": Function(
        (1, 1), lambda _, value: next(iter(_list(value, "first")), None), visits=False
    ),
    "last": Function((1, 1), lambda _, value: (_list(value, "last") or [None])[-1], visits=False),
    "at": Function((2, 2), _at, visits=False),
    "slice": Function((2, 3), _slice),
    "reverse": Function((1, 1), lambda _, value: _list(value, "reverse")[::-1]),
    "join": Function((2, 2), _join),
    "unique": Function((1, 1), _unique),
    "flat": Function((1, 1), _flat),
    "sum": Function((1, None), _sum),
    "average": Function((1, None), _average),
}
