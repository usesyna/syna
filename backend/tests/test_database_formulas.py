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


# --- Lists ------------------------------------------------------------------

ROWS = [
    formula.Row("Design", "1", {"Hours": 2.0, "Done": True}),
    formula.Row("Build", "2", {"Hours": 3.0, "Done": False}),
    formula.Row("Design", "3", {"Hours": None, "Done": True}),
]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("[3, 1, 2]", [3, 1, 2]),
        ("[]", []),
        ('prop("Tags").map(upper(current))', ["X", "Y"]),
        ('map(prop("Tags"), current + index)', ["x0", "y1"]),
        ('prop("Numbers").filter(current > 2)', [3, 9]),
        ('prop("Numbers").find(current > 3)', 9),
        ('prop("Numbers").find(current > 30)', None),
        ('prop("Numbers").some(current > 8)', True),
        ('prop("Numbers").every(current > 1)', False),
        ('every(prop("Empty"), false)', True),
        ('prop("Numbers").sort()', [1, 3, 9]),
        ('prop("Numbers").sort(0 - current)', [9, 3, 1]),
        ('prop("Numbers").sort().reverse()', [9, 3, 1]),
        ('[2, empty(1), 1].map(if(current, current, toNumber(""))).sort()', [1, 2, None]),
        ('["b", "a"].sort()', ["a", "b"]),
        ('prop("Numbers").first()', 3),
        ('prop("Numbers").last()', 1),
        ("first([])", None),
        ('prop("Numbers").at(1)', 9),
        ('prop("Numbers").at(-1)', 1),
        ('prop("Numbers").at(5)', None),
        ('prop("Numbers").slice(1)', [9, 1]),
        ('prop("Numbers").slice(0, -1)', [3, 9]),
        ('prop("Tags").join(", ")', "x, y"),
        ('[1, "a", true].join("")', "1atrue"),
        ("[1, 2, 1, 2.0].unique()", [1, 2]),
        ('["1", 1].unique()', ["1", 1]),
        ("[[1, 2], 3, [4]].flat()", [1, 2, 3, 4]),
        ('prop("Numbers").sum()', 13),
        ("sum([])", 0),
        ("sum(1, [2, 3])", 6),
        ('prop("Numbers").average()', 13 / 3),
        ("average([])", None),
        ('prop("Numbers").min()', 1),
        ('prop("Numbers").max()', 9),
        ('prop("Numbers").length()', 3),
        ('prop("Tags").contains("y")', True),
        # The innermost list function sets current and index.
        ("[1, 2].map([10, 20].map(current + index))", [[10, 21], [10, 21]]),
        ('prop("Tags").map(prop("Tags").filter(current != "x"))', [["y"], ["y"]]),
        ('"abc".upper().lower()', "abc"),
        ("-[1, 2].sum()", -3),
    ],
)
def test_list_functions(source: str, expected: formula.Value) -> None:
    props = {"Tags": ["x", "y"], "Numbers": [3.0, 9.0, 1.0], "Empty": None}
    assert run(source, **props) == expected


def test_related_rows_read_as_titles_with_their_properties() -> None:
    assert run('prop("Tasks")', Tasks=ROWS) == ["Design", "Build", "Design"]
    assert type(run('prop("Tasks").first()', Tasks=ROWS)) is str
    assert run('prop("Tasks").map(current.prop("Hours")).sum()', Tasks=ROWS) == 5
    done = 'prop("Tasks").filter(current.prop("Done")).map(current.prop("Hours"))'
    assert run(done, Tasks=ROWS) == [2, None]
    assert run('prop("Tasks").sort(current.prop("Hours")).join(", ")', Tasks=ROWS) == (
        "Design, Build, Design"
    )
    assert run('prop("Tasks").find(current.prop("Hours") > 2)', Tasks=ROWS) == "Build"
    assert run('prop("Tasks").at(1).prop("Hours")', Tasks=ROWS) == 3
    assert run('prop("Tasks").first().prop("Hours")', Tasks=[]) is None
    # Rows are told apart by identity, their titles by text.
    assert run('prop("Tasks").unique().length()', Tasks=ROWS) == 3
    assert run('prop("Tasks").map(current + "").unique()', Tasks=ROWS) == ["Design", "Build"]
    for text in ("format(current)", 'replace(current, "", "x")', 'current.replace("x", "y")'):
        assert run(f'prop("Tasks").map({text}).unique()', Tasks=ROWS) == ["Design", "Build"]
    assert run('prop("Tasks").contains("Build")', Tasks=ROWS) is True

    failed = [formula.Row("A", "1", {"Hours": formula.Failed("Hours: Division by zero")})]
    assert fails('prop("Tasks").map(current.prop("Hours"))', Tasks=failed) == (
        "Hours: Division by zero"
    )
    assert fails('prop("Tasks").map(current.prop("Cost"))', Tasks=ROWS) == (
        "Unknown property 'Cost' of a related row"
    )
    assert fails('prop("Tags").map(current.prop("Hours"))', Tags=["x"]) == (
        ".prop() reads a property of a related row, not of text"
    )


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("current", "current can only be used inside map(), filter(), find(), some(), every()"),
        ("index + 1", "index can only be used inside map()"),
        ("map([1], 2).map(3, 4)", "Wrong number of arguments for map()"),
        ("[1].first(current)", "current can only be used inside"),
        ("[1].map(current, current)", "current can only be used inside"),
        ('prop("a").x', "Expected a function after '.'"),
        ('prop("a").prop(1)', ".prop() takes the name of a property in quotes"),
        ('prop("a").prop("b" + "c")', ".prop() takes the name of a property in quotes"),
        ('prop("a").first().prop(', ".prop() takes the name of a property in quotes"),
        ('prop("a").prop("b"', ".prop() takes the name of a property in quotes"),
        ("[1, 2", "Expected ']'"),
        ("[1].eval()", "Unknown function 'eval'"),
        ("[1].__class__()", "Unknown function '__class__'"),
    ],
)
def test_list_syntax_errors(source: str, message: str) -> None:
    with pytest.raises(FormulaError) as raised:
        formula.parse(source)
    assert raised.value.message.startswith(message)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("map(1, current)", "map() expects a list, not number"),
        ('filter("a", true)', "filter() expects a list, not text"),
        ('["a", 1].sort()', "sort() cannot order number and text values together"),
        ("[[1]].sort()", "sort() cannot order list values"),
        ("[1].at(0.5)", "at() expects a whole number, not 0.5"),
        ('[1].slice("a")', "slice() expects numbers, not text"),
        ('["a"].sum()', "sum() expects numbers, not text"),
        ("[1].join(2)", "join() expects text, not number"),
        ("first(1)", "first() expects a list, not number"),
    ],
)
def test_list_type_errors(source: str, message: str) -> None:
    assert fails(source) == message


def test_list_references_and_renaming() -> None:
    source = 'prop("Hours") + prop("Tasks").map(current.prop("Hours")).sum()'
    assert formula.references(formula.parse(source)) == ["Hours", "Tasks"]
    # Renaming a property of this database leaves the properties of related rows alone.
    renamed = formula.rename_references(source, "Hours", "Time")
    assert renamed == 'prop("Time") + prop("Tasks").map(current.prop("Hours")).sum()'
    # Unless the rows come from a relation of the database to itself.
    assert formula.rename_references(source, "Hours", "Time", {"": {"Tasks": ""}}) == (
        'prop("Time") + prop("Tasks").map(current.prop("Time")).sum()'
    )
    mixed = (
        'prop("Parent").first().prop("Hours") + if(true, prop("Parent"), prop("Other"))'
        '.first().prop("Hours") + prop("Parent").first().prop("Link").first().prop("Hours")'
        ' + [prop("Parent")].map(current.first().prop("Hours")).sum()'
    )
    parent = {"": {"Parent": ""}}
    assert formula.rename_references(mixed, "Hours", "Time", parent) == (
        'prop("Parent").first().prop("Time") + if(true, prop("Parent"), prop("Other"))'
        '.first().prop("Hours") + prop("Parent").first().prop("Link").first().prop("Hours")'
        ' + [prop("Parent")].map(current.first().prop("Time")).sum()'
    )
    # Rows passed through map() keep their origin.
    mapped = (
        'if(false, prop("Parent"), prop("Other").map(current)).first().prop("Hours")'
        ' + prop("Parent").map(current).first().prop("Hours")'
    )
    assert formula.rename_references(mapped, "Hours", "Time", parent) == (
        'if(false, prop("Parent"), prop("Other").map(current)).first().prop("Hours")'
        ' + prop("Parent").map(current).first().prop("Time")'
    )
    # Through flat(), and through a relation of their rows to the same database.
    hops = (
        '[prop("Parent")].flat().first().prop("Hours")'
        ' + prop("Parent").first().prop("Parent").first().prop("Hours")'
        ' + prop("Parent").map(current.prop("Parent")).flat().first().prop("Hours")'
        ' + prop("Other").first().prop("Parent").first().prop("Hours")'
    )
    assert formula.rename_references(hops, "Hours", "Time", parent) == (
        '[prop("Parent")].flat().first().prop("Time")'
        ' + prop("Parent").first().prop("Parent").first().prop("Time")'
        ' + prop("Parent").map(current.prop("Parent")).flat().first().prop("Time")'
        ' + prop("Other").first().prop("Parent").first().prop("Hours")'
    )
    # A formula of another database renames only what it reads on rows of the renamed one.
    related = 'prop("Hours") + prop("Tasks").first().prop("Sub").first().prop("Hours")'
    links = {"P": {"Tasks": "T"}, "T": {"Sub": "T"}}
    assert formula.rename_references(related, "Hours", "Time", links, database="P", target="T") == (
        'prop("Hours") + prop("Tasks").first().prop("Sub").first().prop("Time")'
    )
    assert formula.rename_references(related, "Hours", "Time", database="P", target="T") == (
        related
    )
    # Through relations of other databases, as far as the formula follows them.
    links = {"F": {"Projects": "P", "Other": "O"}, "P": {"Tasks": "T"}, "O": {"Tasks": "O"}}
    far = (
        'prop("Projects").map(current.prop("Tasks").map(current.prop("Hours")))'
        ' + prop("Other").first().prop("Tasks").first().prop("Hours")'
        ' + prop("Projects").first().prop("Owner").first().prop("Hours")'
    )
    assert formula.rename_references(far, "Hours", "Time", links, database="F", target="T") == (
        'prop("Projects").map(current.prop("Tasks").map(current.prop("Time")))'
        ' + prop("Other").first().prop("Tasks").first().prop("Hours")'
        ' + prop("Projects").first().prop("Owner").first().prop("Hours")'
    )
    # Rows that may come from elsewhere keep their name.
    unknown = 'concat(prop("Other").flat(), prop("Parent")).first().prop("Hours")'
    assert formula.rename_references(unknown, "Hours", "Time", parent) == unknown
    # Renaming the relation itself renames what its rows read under the same name.
    looped = 'prop("Parent").first().prop("Parent").length()'
    assert formula.rename_references(looped, "Parent", "Up", parent) == (
        'prop("Up").first().prop("Up").length()'
    )


def test_related_rows_of_a_group_ask_for_their_values() -> None:
    group = object()
    rows = [formula.Row("A", "1", {}, group)]
    with pytest.raises(formula.Missing) as raised:
        run('prop("R").map(current.prop("Hours"))', R=rows)
    assert (raised.value.group, raised.value.name) == (group, "Hours")
    rows[0].values["Hours"] = 4.0
    assert run('prop("R").map(current.prop("Hours"))', R=rows) == [4]
    # A branch that is not taken asks for nothing.
    assert run('if(true, 1, prop("R").first().prop("Other"))', R=rows) == 1


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("2.abs()", 2),
        ("2.5 + 1", 3.5),
        ("[1, 2].sum().abs()", 3),
        ("[true] == [1]", False),
        ("[[true]].contains([1])", False),
        ("[[1], 2] == [[1], 2]", True),
        ("[1e308, 1e308].average()", 1e308),
        ("[5e-324, 5e-324].average()", 5e-324),
        ("[1.7976931348623157e308, 1.7976931348623157e308].average()", 1.7976931348623157e308),
        ("2.e3", 2000),
        ("[9007199254740992, 0, 1].average()", 3002399751580331),
        ("2.empty()", False),
        ("1.and true", True),
        ("0.or false", False),
        ("1. and 2.or(false)", True),
        ("[1e308, 1e308, -1e308].sum()", 1e308),
        ("[1e308, -1e308, 1e308].sum()", 1e308),
        ("sum(1e308, 1e308, -1e308, -1e308, 5e-324)", 5e-324),
    ],
)
def test_list_edge_cases(source: str, expected: formula.Value) -> None:
    assert run(source) == expected


def test_list_functions_are_budgeted() -> None:
    many_items = "[" + ",".join(["1"] * 300) + "]"
    with pytest.raises(FormulaError, match="too long"):
        formula.parse(many_items + "+" + many_items)
    many = {"Items": [float(item) for item in range(1000)]}
    assert run('prop("Items").map(current * 2).sum()', **many) == 999_000
    # Every item a list function visits takes steps from the same budget.
    nested = 'prop("Items").map(prop("Items").filter(current > index).length())'
    assert fails(nested, **many) == "This formula takes too long to evaluate"
    # Past a limit of the work, nothing is to be counted from the cell.
    with pytest.raises(FormulaError) as raised:
        run(nested, **many)
    assert raised.value.code == formula.TOO_LARGE
    flat = 'prop("Items").slice(0, 2).map(prop("Items")).flat()'
    assert fails(flat, **many) == "Lists are limited to 1000 items"
    words = {"Items": ["x" * 5000] * 300}
    with pytest.raises(FormulaError, match="map\\(\\) produces too much") as raised:
        run('prop("Items").map(current + current)', **words)
    assert raised.value.code == formula.TOO_LARGE
    # Reading the items of a list counts too, beyond the steps of the formula itself.
    visits = 'prop("Items").map(prop("Items").sum())'
    with pytest.raises(FormulaError, match="too long to evaluate") as raised:
        run(visits, **many)
    assert raised.value.code == formula.TOO_LARGE
    assert fails('[prop("Items"), 1]', **many) == "Lists are limited to 1000 items"
    # A rollup may hold more: what a list function makes of it is bounded all the same.
    rolled = {"Items": [float(item) for item in range(1001)]}
    assert run('prop("Items").length()', **rolled) == 1001
    # Functions that pick a value pass it through as it is.
    assert run('if(true, prop("Items"), []).length()', **rolled) == 1001
    lists = {"Lists": [rolled["Items"]]}
    assert run('prop("Lists").find(true).length()', **lists) == 1001
    for made in ("filter(true)", "sort()", "sort(current)", "reverse()", "map(current)"):
        with pytest.raises(FormulaError, match="Lists are limited to 1000 items") as raised:
            run(f'prop("Items").{made}.length()', **rolled)
        # How long a list gets depends on the rows it comes from: no value is counted.
        assert raised.value.code == formula.TOO_LARGE
    assert fails("[1e308, 1e308].sum()") == "The result is not a valid number"
    joined = 'prop("Items").map(("" + prop("Items")).length())'
    # Arithmetic on an empty value reads no list.
    assert run('prop("Items").map(prop("Blank") * prop("Items")).length()', Blank=None, **many) == (
        1000
    )
    assert fails(joined, **many) == "This formula takes too long to evaluate"
    # What the caller still allows of its own budget stops an evaluation as it goes.
    with pytest.raises(FormulaError) as raised:
        formula.evaluate(
            formula.parse('prop("Items").map(current * 2)'),
            many,
            now=NOW,
            spent=formula.Spent(ceiling=100),
        )
    assert (raised.value.message, raised.value.code) == ("Too large to compute", "too_large")
    # Evaluating again, once related values are read, keeps counting.
    spent = formula.Spent(steps=formula.MAX_STEPS)
    with pytest.raises(FormulaError, match="too long"):
        formula.evaluate(formula.parse("1"), {}, now=NOW, spent=spent)
    long = {"Items": ["x" * 2000] * 6}
    assert fails('prop("Items").join("")', **long) == (
        "Text results are limited to 10000 characters"
    )
