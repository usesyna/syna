"""The formula language: tokenizer, parser, every function, errors and limits."""

from datetime import UTC, date, datetime

import pytest

from syna.databases import formula
from syna.databases.formula import FormulaError

NOW = datetime(2026, 11, 17, 15, 30, tzinfo=UTC)


def run(source: str, **props: formula.Value) -> formula.Value:
    return formula.evaluate(formula.parse(source), props, now=NOW)


def fails(source: str, **props: formula.Value) -> str:
    with pytest.raises(FormulaError) as raised:
        run(source, **props)
    return raised.value.message


# --- Syntax -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("1 + 2 * 3", 7),
        ("(1 + 2) * 3", 9),
        ("2 ^ 3 ^ 2", 512),
        ("-2 ^ 2", -4),
        ("10 % 4", 2),
        ("7 / 2", 3.5),
        ("1e3 + .5", 1000.5),
        ("--3", 3),
        ("1 < 2 and 2 < 3", True),
        ("1 > 2 or not false", True),
        ("!(1 == 1) || 2 != 2", False),
        ("true && false", False),
        ('"a" + 1', "a1"),
        ('\'it\\\'s\' + "\\"q\\""', 'it\'s"q"'),
        ('"x\\ny"', "x\ny"),
        ("1 <= 1 and 2 >= 3", False),
    ],
)
def test_operators_and_precedence(source: str, expected: formula.Value) -> None:
    assert run(source) == expected


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("", "The formula is empty"),
        ("1 +", "The formula ends too early"),
        ("(1 + 2", "Expected ')'"),
        ("1 2", "Unexpected text after the end of the formula"),
        ('"open', "Text is not closed"),
        ('"\\q"', "Unknown escape in text"),
        ("1 $ 2", "Unexpected character '$'"),
        ("Status", "Unknown name 'Status'"),
        ("eval(1)", "Unknown function 'eval'"),
        ("__import__('os')", "Unknown function '__import__'"),
        ("prop(1)", "prop() takes the name of a property in quotes"),
        ('prop("a" + "b")', "prop() takes the name of a property in quotes"),
        ("if(true, 1)", "Wrong number of arguments for if()"),
        ("now(1)", "Wrong number of arguments for now()"),
        ("1e999", "Number too large"),
    ],
)
def test_syntax_errors_carry_a_message(source: str, message: str) -> None:
    with pytest.raises(FormulaError) as raised:
        formula.parse(source)
    assert raised.value.message.startswith(message)


def test_syntax_errors_carry_a_position() -> None:
    with pytest.raises(FormulaError) as raised:
        formula.parse("1 + (2 * )")
    assert raised.value.position == 9


@pytest.mark.parametrize(
    "source",
    [
        'prop("a").__class__',
        "().__class__.__bases__[0]",
        "[x for x in ()]",
        "lambda: 1",
        "a = 1",
        "1; 2",
        "os.system('ls')",
        "{}",
        "`ls`",
    ],
)
def test_nothing_but_the_grammar_is_accepted(source: str) -> None:
    with pytest.raises(FormulaError):
        formula.parse(source)


def test_references_and_renaming() -> None:
    source = 'prop("Price") * prop("Qty") + length("prop(\\"Price\\")") + prop("Price")'
    assert formula.references(formula.parse(source)) == ["Price", "Qty"]

    renamed = formula.rename_references(source, "Price", 'Unit "price"')
    assert formula.references(formula.parse(renamed)) == ['Unit "price"', "Qty"]
    # Text that only looks like a reference is left alone.
    assert 'length("prop(\\"Price\\")")' in renamed
    assert formula.rename_references("prop(", "a", "b") == "prop("


# --- Values and functions ---------------------------------------------------


def test_properties_are_read_by_name() -> None:
    assert run('prop("Price") * prop("Qty")', Price=2.5, Qty=4.0) == 10
    assert run('prop("Missing") + 1', Missing=None) is None
    assert fails('prop("Nope")') == "Unknown property 'Nope'"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('if(prop("Done"), "yes", "no")', "yes"),
        ('if(false, 1 / 0, "lazy")', "lazy"),
        ('and(true, 1 > 0, "x")', True),
        ('or(false, empty(""))', True),
        ("not(true)", False),
        ('concat("a", 1, true)', "a1true"),
        ('concat(prop("Tags"), prop("Tags"))', ["x", "y", "x", "y"]),
        ('length("héllo")', 5),
        ('length(prop("Tags"))', 2),
        ('contains("database", "base")', True),
        ('contains(prop("Tags"), "y")', True),
        ('contains(prop("Tags"), "z")', False),
        ('lower("ABC")', "abc"),
        ('upper("abc")', "ABC"),
        ('replace("a-b-c", "-", "+")', "a+b+c"),
        ("round(2.345, 2)", 2.35),
        ("round(2.5)", 3),
        ("round(-2.5)", -3),
        ("floor(-1.5)", -2),
        ("ceil(1.2)", 2),
        ("abs(-4)", 4),
        ("min(3, 1, 2)", 1),
        ('max(prop("Numbers"), 10)', 10),
        ('max(prop("Numbers"))', 9),
        ('empty(prop("Empty"))', True),
        ("empty(0)", True),
        ('empty("x")', False),
        ('toNumber("1,234.5")', 1234.5),
        ('toNumber("abc")', None),
        ("toNumber(true)", 1),
        ("format(3)", "3"),
        ("format(true)", "true"),
        ('format(prop("Tags"))', "x, y"),
    ],
)
def test_functions(source: str, expected: formula.Value) -> None:
    props = {
        "Done": True,
        "Tags": ["x", "y"],
        "Numbers": [3.0, 9.0, 1.0],
        "Empty": None,
    }
    assert run(source, **props) == expected


def test_dates() -> None:
    day = date(2026, 1, 31)
    assert run("now()") == NOW
    assert run("today()") == date(2026, 11, 17)
    assert run('dateAdd(prop("D"), 1, "months")', D=day) == date(2026, 2, 28)
    assert run('dateAdd(prop("D"), 1, "year")', D=day) == date(2027, 1, 31)
    assert run('dateAdd(prop("D"), -2, "days")', D=day) == date(2026, 1, 29)
    assert run('dateAdd(prop("D"), 3, "hours")', D=day) == datetime(2026, 1, 31, 3, tzinfo=UTC)
    assert run('dateBetween(today(), prop("D"), "days")', D=day) == 290
    assert run('dateBetween(prop("D"), today(), "months")', D=day) == -9
    assert run('dateBetween(now(), prop("D"), "weeks")', D=day) == 41
    assert run('formatDate(prop("D"), "dddd D MMMM YYYY [at] HH:mm")', D=day) == (
        "Saturday 31 January 2026 at 00:00"
    )
    assert run('formatDate(now(), "MMM D, YY h:mm A")') == "Nov 17, 26 3:30 PM"
    assert run("formatDate(now())") == "2026-11-17 15:30"
    assert run('prop("D") < today()', D=day) is True
    assert run('max(prop("D"), today())', D=day) == date(2026, 11, 17)
    assert run("toNumber(today())") == 1794873600000
    assert fails('dateAdd(today(), 1, "fortnights")').startswith("dateAdd() units are")
    assert fails('dateAdd(today(), 1e9, "days")') == "The date is out of range"


# --- Type errors and limits -------------------------------------------------


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("1 + true", "+ expects numbers, not boolean"),
        ('"a" * 2', "* expects numbers, not text"),
        ("1 / 0", "Division by zero"),
        ("10 ^ 400", "The result is not a valid number"),
        ('1 < "a"', "Cannot compare number with text"),
        ("lower(1)", "lower() expects text, not number"),
        ('dateAdd("x", 1, "days")', "dateAdd() expects a date, not text"),
        ('abs("x")', "abs() expects numbers, not text"),
        ("round(1, 20)", "round() keeps between 0 and 10 decimal places"),
        ("length(today())", "length() expects text or a list, not date"),
    ],
)
def test_type_errors(source: str, message: str) -> None:
    assert fails(source) == message


def test_equality_across_types_is_false_not_an_error() -> None:
    assert run('1 == "1"') is False
    assert run('prop("E") == prop("E")', E=None) is True
    assert run('prop("E") != 1', E=None) is True
    assert run('prop("E") < 1', E=None) is False


def test_limits() -> None:
    with pytest.raises(FormulaError, match="limited to 2000 characters"):
        formula.parse("1" * 2001)
    with pytest.raises(FormulaError, match="nested too deeply"):
        formula.parse("(" * 60 + "1" + ")" * 60)
    with pytest.raises(FormulaError, match="nested too deeply"):
        formula.parse("-" * 100 + "1")
    with pytest.raises(FormulaError, match="too long"):
        formula.parse("+".join(["1"] * 600))
    # Text cannot grow without bound.
    doubling = 'replace(replace(replace("' + "x" * 50 + '", "x", "xxxxxxxxxx"), "x", "xxxxxxxxxx")'
    doubling += ', "x", "xxxxxxxxxx")'
    assert fails(doubling) == "Text results are limited to 10000 characters"
    assert fails('concat(upper(replace("' + "a" * 101 + '", "a", "' + "b" * 100 + '")))') == (
        "Text results are limited to 10000 characters"
    )


def test_evaluation_steps_are_budgeted() -> None:
    node = formula.parse("1")
    # A shared subtree: the parser never builds one, the budget still holds.
    for _ in range(14):
        node = formula.Call("max", (node, node), 0)
    with pytest.raises(FormulaError, match="too long to evaluate"):
        formula.evaluate(node, {}, now=NOW)


def test_typed_json_of_results() -> None:
    assert formula.to_json(3.0) == {"type": "number", "value": 3}
    assert formula.to_json(2.5) == {"type": "number", "value": 2.5}
    assert formula.to_json("a") == {"type": "text", "value": "a"}
    assert formula.to_json(None) == {"type": "empty", "value": None}
    assert formula.to_json(False) == {"type": "boolean", "value": False}
    assert formula.to_json(date(2026, 1, 2)) == {"type": "date", "value": "2026-01-02"}
    assert formula.to_json(NOW) == {"type": "date", "value": "2026-11-17T15:30:00Z"}
    assert formula.to_json(["a", 1.0]) == {"type": "list", "value": ["a", 1]}
