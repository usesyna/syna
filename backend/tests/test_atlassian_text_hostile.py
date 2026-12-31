"""Texts of Confluence and Jira made to hurt who converts them: short ones that take very long, or
become very large. The import converts them before anybody has confirmed it, in a process that
others wait for. All the texts are invented.

Time is that of the processor, so that a busy machine changes little of it."""

import ast
import gc
import importlib
import inspect
import io
import pkgutil
import re
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from syna.atlassian_import import text as package
from syna.atlassian_import.confluence import plan
from syna.atlassian_import.confluence.backup import open_backup
from syna.atlassian_import.confluence.plan import PagePlan
from syna.atlassian_import.model import Text
from syna.atlassian_import.text import (
    Converted,
    File,
    Json,
    Person,
    blocks,
    comment_parts,
    convert,
    macros,
    markup,
    storage,
    tables,
    to_comment,
    to_page,
    wiki,
)
from syna.atlassian_import.text.properties import page_properties, report_of

from .atlassian_support import FakeConfluence


@pytest.fixture(autouse=True)
def _clean_state() -> None:
    """Nothing here touches the database: there is nothing to empty between tests."""


class Nowhere:
    """A site of which nothing was imported but the texts it is given."""

    base_url: str | None = "https://wiki.example.com"

    def __init__(self, bodies: Mapping[str, str] | None = None) -> None:
        self.bodies = bodies or {}
        self.asked = 0

    def page(self, space_key: str | None, title: str) -> str | None:
        return None

    def content(self, content_id: str) -> str | None:
        return None

    def attachment(self, name: str, **where: str | None) -> File | None:
        return None

    def files(self, **where: str | None) -> Sequence[File]:
        return []

    def person(self, key_or_username: str) -> Person | None:
        return None

    def issue(self, key: str) -> str | None:
        return None

    def include(self, space_key: str | None, title: str, excerpt: str | None) -> Text | None:
        self.asked += 1
        return Text("storage", self.bodies[title]) if title in self.bodies else None

    def thread(self, marker: str) -> str | None:
        return None

    def database(self, kind: str, params: Mapping[str, str]) -> str | None:
        return None


def page(text: str, kind: str = "storage", site: Nowhere | None = None) -> Converted:
    return to_page(Text(kind, text), site or Nowhere())


def nodes(node: Json, kind: str) -> Iterator[Json]:
    pending = [node]
    while pending:
        found = pending.pop()
        if found["type"] == kind:
            yield found
        pending.extend(reversed(found.get("content") or []))


def words(node: Json) -> str:
    return "\n".join(found["text"] for found in nodes(node, "text"))


def losses(found: Converted) -> dict[str, tuple[str, int]]:
    return {loss.code: (loss.severity, loss.detail["count"]) for loss in found.lost}


# --- Time -------------------------------------------------------------------


def seconds(run: Callable[[str], object], text: str) -> float:
    # What the collector finds of the other tests is not of this text.
    gc.collect()
    gc.disable()
    try:
        before = time.thread_time()
        run(text)
        return time.thread_time() - before
    finally:
        gc.enable()


def check(
    name: object, run: Callable[[str], object], text: Callable[[int], str], size: int
) -> None:
    """Four times the text takes about four times the time, and none takes long."""
    few = seconds(run, text(size // 4))
    # Before the long one, which would take a day where this took minutes.
    assert few < 1.5, (name, few)
    many = seconds(run, text(size))
    if many > 0.15:
        # Little time is mostly noise: once more, for the best of two.
        few = min(few, seconds(run, text(size // 4)))
        many = min(many, seconds(run, text(size)))
    # Sixteen times would be the square of it.
    assert many < max(8 * few, 0.15), (name, few, many)
    assert many < 4, (name, many)


def again(unit: str) -> Callable[[int], str]:
    return lambda size: unit * (size // len(unit))


# What opens and never ends, and what looks like it.
SIGNS = [*"a1 _-+*^~?!|[]{}\\#&<>:()=/.,;'\"@%$\n\t", "A1-", "a b ", "é", "\xa0", "&#9", "&amp;"]
STORAGE = [
    "<a", "<a ", "<a b", "<a b=", '<a b="', "<a b='", '<a b="c" ', "</", "</a", "<a>", "</a>",
    "<b>", "<i><b>", "</i><b>", "<p>", "<p>a", "<br>", "<td>", "<tr><td>", "<table>",
    "<table><tr><td>", "<ul>", "<ul><li>", "<li>a", "<h1>a", "<pre>a", "<sup>", "<details>",
    "<!--", "<!", "<?", "<![CDATA[", "]]>", "<script>", "<img src=", "<img src='/images/icons/a'>",
    "<a href='u'>", "<ac:link>", "<ac:image>", "<ac:task>", "<ac:layout-section><ac:layout-cell>",
    '<ac:structured-macro ac:name="info">',
    '<ac:structured-macro ac:name="zz"><ac:rich-text-body>',
    '<ac:structured-macro ac:name="html"><ac:plain-text-body><![CDATA[',
    '<ac:structured-macro ac:name="secret">', "</ac:structured-macro>",
    '<ac:parameter ac:name="a">',
]  # fmt: skip
WIKI = [
    "{", "{a", "{a:", "{a:b", "{code}", "{code:a|", "{noformat}", "{quote}", "{panel:a=b}",
    "{color:red}", "{color}", "{secret}", "{secret:x}", ":{secret}", "{toc}", "{{", "{{a ", "{*}",
    "{*}a ", "{??}", "*a ", "*_", "_a", "??", "[a|", "[a|b ", "[[a", "[a[b]", "[^", "[~",
    "[http://a", "!a", "!a|", "!a.png|", "!a.png!", "[!a|", "http://a ", "||", "| ", "\n|",
    "\n||a", "\n* ", "\n** ", "\n# a", "\nh1. ", "\nbq. a", "\n----", "A1-1 ", ":)", "(y", "\\\\",
    "\ue000",
]  # fmt: skip


def body(name: str, text: str) -> str:
    """A macro whose body is not markup."""
    return (
        f'<ac:structured-macro ac:name="{name}"><ac:plain-text-body><![CDATA[{text}]]>'
        "</ac:plain-text-body></ac:structured-macro>"
    )


def of_properties(text: str) -> object:
    row = f"<table><tr><th>a</th><td>{text}</td></tr></table>"
    macro = '<ac:structured-macro ac:name="details"><ac:rich-text-body>'
    return page_properties(Text("storage", macro + row), Nowhere())


def of_query(text: str) -> object:
    return [report_of("detailssummary", {name: text}) for name in ("cql", "labels", "headings")]


def of_comment(text: str) -> object:
    return comment_parts(to_comment(Text("storage", text), Nowhere()).content)


def of_attributes(text: str) -> object:
    quoted = text.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
    return page(
        f'<p style="{quoted}">a<a href="{quoted}">b</a><img src="{quoted}" class="{quoted}"/>'
        f'<ac:emoticon ac:name="{quoted}"/><ac:image><ri:url ri:value="{quoted}"/></ac:image>'
        f'<ac:image ac:width="16"><ri:attachment ri:filename="{quoted}"/></ac:image></p>'
    )


@pytest.mark.parametrize(
    ("run", "units", "size"),
    [
        pytest.param(page, STORAGE + SIGNS, 16_000, id="page"),
        pytest.param(lambda text: page(text, "wiki"), WIKI + SIGNS, 16_000, id="wiki"),
        pytest.param(of_comment, STORAGE, 12_000, id="comment"),
        pytest.param(
            lambda text: list(macros.macros_in(Text("storage", text))), STORAGE, 24_000, id="macros"
        ),
        pytest.param(
            lambda text: list(macros.macros_in(Text("wiki", text))), WIKI, 16_000, id="wiki macros"
        ),
        pytest.param(of_properties, STORAGE, 12_000, id="properties"),
        pytest.param(of_query, [*SIGNS, '"a', "a,", "(a", "a=b and "], 24_000, id="query"),
        pytest.param(
            of_attributes,
            [*SIGNS, "/images/icons/", "/images/icons/a", "emoji/", "emoji/aaaa-", "url=", "a:b;"],
            20_000,
            id="attributes",
        ),
    ],
)
def test_a_text_takes_as_long_as_it_is(
    run: Callable[[str], object], units: list[str], size: int
) -> None:
    run("<p>a</p>")
    for unit in units:
        check(unit, run, again(unit), size)


def names(*units: str) -> Callable[[int], str]:
    """Each unit with a name of its own every time: one after the other, all of each unit."""

    def text(size: int) -> str:
        count = size // len("".join(units).format(*[10_000] * 9))
        return "".join(unit.format(at) for unit in units for at in range(count))

    return text


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        # The first took ten seconds for 100,000 characters.
        ("storage", lambda size: "<p>a<" + "a" * size),
        ("storage", lambda size: "<p a='" + "b" * size),
        ("storage", lambda size: f'<img src="/images/icons/{"a" * size}">'),
        ("storage", lambda size: f'<img src="/emoji/1f600{"-1f3fb" * (size // 6)}">'),
        ("storage", lambda size: f'<ac:emoticon ac:name="{"1" * size}"/>'),
        ("storage", names("<t{}>", "</t{}>")),
        ("storage", lambda size: f"<p {names('a{}=1 ')(size)}>a</p>"),
        ("wiki", names(":{{secret{0}}}", ":{{secret{0}}}")),
        ("wiki", names("{{secret{0}:x}}", "{{secret{0}}}")),
        ("wiki", names("*a{} ")),
        ("storage", lambda size: "<table>" + "<tr><td colspan=1000 rowspan=0>" * (size // 31)),
        ("storage", lambda size: "<table><tr>" + "<td rowspan=0>" * 999 + "<tr><td>" * (size // 8)),
        ("storage", lambda size: "<table><tr>" + "<td>" * (size // 8) + "<tr><td>" * (size // 16)),
        ("wiki", lambda size: "|" * (size // 2) + "\n|a" * (size // 6)),
    ],
)
def test_neither_does_one_made_with_more_care(kind: str, text: Callable[[int], str]) -> None:
    check(text(60), lambda written: page(written, kind), text, 100_000)


def test_nor_what_keeps_the_words_of_a_text_that_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(storage.Converter, "convert", _fail)
    monkeypatch.setattr(convert.logger, "exception", lambda *_: None)
    for unit in [*STORAGE, *SIGNS, "ac:name= ", "ac:name=" + " " * 500, "extension-key "]:
        check(unit, page, again(unit), 24_000)


# How the methods of a pattern go through a text.
_ALL = {"finditer", "findall", "sub", "subn", "split"}
_ONE = {"search", "match", "fullmatch"}
# Read only up to a length, and where they are.
_SHORT = {r";(?![^(]*\))": 4_000}


def _patterns(value: object) -> Iterator[re.Pattern[str]]:
    if isinstance(value, re.Pattern):
        yield value
    elif isinstance(value, dict):
        for inside in value.values():
            yield from _patterns(inside)
    elif isinstance(value, tuple | list):
        for inside in value:
            yield from _patterns(inside)


def _used() -> dict[tuple[str, int, str], re.Pattern[str]]:
    """Every pattern of the package with each method it is used by, also those written where they
    are used. One that no name leads to is taken to go through all of a text."""
    found: dict[tuple[str, int, str], re.Pattern[str]] = {}

    def add(value: object, how: str) -> None:
        for pattern in _patterns(value):
            found[pattern.pattern, pattern.flags, "finditer" if how in _ALL else how] = pattern

    for info in pkgutil.iter_modules(package.__path__):
        module = importlib.import_module(f"{package.__name__}.{info.name}")
        space, by_name = vars(module), set()
        for call in ast.walk(ast.parse(inspect.getsource(module))):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                continue
            how, base = call.func.attr, call.func.value
            if isinstance(base, ast.Subscript):
                base = base.value
            if how not in _ALL | _ONE or not isinstance(base, ast.Name):
                continue
            if base.id == "re":
                given = {one.arg: one.value for one in call.keywords}
                parts = [call.args[0], *([given["flags"]] if "flags" in given else [])]
                if how in _ONE:
                    parts.extend(call.args[2:])
                source = ", ".join(map(ast.unparse, parts))
                add(eval(f"re.compile({source})", space), how)
            else:
                by_name.add(base.id)
                add(space.get(base.id), how)
        for name, value in space.items():
            if name not in by_name and not name.startswith("__"):
                add(value, "finditer")
    return found


def test_no_pattern_takes_longer_than_the_text() -> None:
    used = _used()
    assert len(used) > 90
    units = [
        *dict.fromkeys([*SIGNS, *STORAGE, *WIKI, "a.", "a/", "a-", "2020-", "rgb(1,", "?url="])
    ]
    for (source, _, how), pattern in used.items():
        size = _SHORT.get(source, 40_000)

        def run(text: str, pattern: re.Pattern[str] = pattern, how: str = how) -> None:
            if how == "finditer":
                for _ in pattern.finditer(text):
                    pass
            else:
                getattr(pattern, how)(text)

        for unit in units:
            # ``parse`` uses this one only up to the last end of a section.
            end = "]]>" if source == markup._TOKEN.pattern else ""
            text = unit * (size // len(unit)) + end
            before = time.thread_time()
            run(text)
            if time.thread_time() - before > 0.05:
                check(
                    (source, how, unit), run, lambda size, u=unit, e=end: again(u)(size) + e, size
                )


# --- Room -------------------------------------------------------------------


def converted(source: str, **options: Any) -> tuple[list[Json], dict[str, tuple[str, int]]]:
    converter = storage.Converter(Nowhere(), blocks.Ids(""), **options)
    found = converter.convert(Text("storage", source))
    return found, {loss.code: (loss.severity, loss.detail["count"]) for loss in converter.losses()}


# One long row above many short ones: 30 columns and 31 rows out of 90 cells.
LONG = "".join(f"<td>a{at}</td>" for at in range(30))
SHORT = "".join(f"<tr><td>b{at}</td><td>c</td></tr>" for at in range(30))
WIDE = f"<table><tr>{LONG}</tr>{SHORT}</table>"


def test_a_table_too_large_is_a_row_for_each_row_with_all_its_words() -> None:
    (table,), lost = converted(WIDE, room=900)
    assert [words(row) for row in nodes(table, "tableRow")] == [
        " | ".join(f"a{at}" for at in range(30)),
        *(f"b{at} | c" for at in range(30)),
    ]
    assert lost == {"table.too_large": ("changed", 1)}
    (table,), lost = converted(WIDE, room=930)
    assert len(list(nodes(table, "tableCell"))) == 930
    assert lost == {}


def test_the_tables_of_a_page_share_its_room() -> None:
    found, lost = converted(WIDE * 3, room=1900)
    cells = [len(list(nodes(table, "tableCell"))) for table in found]
    assert cells == [930, 930, 31]
    assert lost == {"table.too_large": ("changed", 1)}


def told_in(name: str, text: str) -> str:
    body = f"<ac:plain-text-body><![CDATA[{text}]]></ac:plain-text-body>"
    return f'<ac:structured-macro ac:name="{name}">{body}</ac:structured-macro>'


# Thirty columns by thirty rows of one word each: in markdown such a row needs no mark.
TOLD = {
    "csv": ",".join(f"a{at}" for at in range(30)) + "\nb" * 30,
    "markdown": "|a" * 30 + "|\n" + "|-" * 30 + "|" + "\nb" * 30,
}


@pytest.mark.parametrize("name", TOLD)
def test_neither_do_the_tables_macros_make(name: str) -> None:
    """More than there is room for: every word is there, and no more cells than were written."""
    macro = told_in(name, TOLD[name])

    def cells(found: list[Json]) -> int:
        page = {"type": "doc", "content": found}
        return sum(1 for kind in ("tableCell", "tableHeader") for _ in nodes(page, kind))

    found, lost = converted(macro, room=1200)
    assert cells(found) == 930
    assert "table.too_large" not in lost
    found, lost = converted(macro * 3, room=1200)
    assert 930 <= cells(found) <= 930 + 2 * 31
    assert lost["table.too_large"] == ("changed", 2)
    assert "".join(map(words, found)).count("b") == 90


def test_more_rows_than_a_table_has_share_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tables, "MAX_ROWS", 10)
    (table,), _ = converted(WIDE, room=10)
    rows = [words(row) for row in nodes(table, "tableRow")]
    assert len(rows) == 8
    assert "\n".join(rows).split("\n") == [
        " | ".join(f"a{at}" for at in range(30)),
        *(f"b{at} | c" for at in range(30)),
    ]


def test_cells_that_span_everything_are_no_more_than_were_written() -> None:
    found = page("<table>" + '<tr><td colspan="1000" rowspan="0">a</td></tr>' * 400 + "</table>")
    assert words(found.content).count("a") == 400
    assert len(list(nodes(found.content, "tableCell"))) <= tables.MAX_PLACES


def test_no_more_of_other_pages_is_taken_in_than_there_is_room_for_in_an_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Many pages of a few words that each take in a long one: the share of each is the same,
    whichever comes first, and the rest are links."""
    fake = FakeConfluence()
    fake.user("anna", email="anna@example.com")
    space = fake.space("DEV", view=["user:anna"])
    fake.page(space, "Long", "<p>" + "long " * 1000 + "</p>")
    one = '<ac:structured-macro ac:name="include"><ac:parameter ac:name=""><ac:link>'
    one += '<ri:page ri:content-title="Long" /></ac:link></ac:parameter></ac:structured-macro>'
    pages = [fake.page(space, f"Page {at}", "<p>old</p>") for at in range(20)]
    for page in pages:
        fake.edit(page, one * 5)
    data = fake.zip()

    def plans(name: str, ids: Sequence[str]) -> dict[str, PagePlan]:
        backup = open_backup(io.BytesIO(data), tmp_path / name)
        here = {"anna@example.com": uuid.UUID(int=2)}
        context = plan.Context(uuid.UUID(int=1), "wiki.example.com", {space: 0}, by_address=here)
        wiki = plan.Wiki(backup, context)
        return {id: plan.plan(wiki, id) for id in ids}

    whole = plans("whole", pages)
    assert all(made.page["content_text"].count("long") == 5000 for made in whole.values())
    # 41 texts of about 18,000 characters in all: room for three times the long one in each.
    monkeypatch.setattr(plan, "INCLUDED_ANYWAY", 1000)
    monkeypatch.setattr(plan, "INCLUDED_BY_ALL", 41 * 16_000)
    monkeypatch.setattr(plan, "INCLUDED_TIMES", 1)
    found = plans("some", pages)
    for made in found.values():
        assert made.page["content_text"].count("long") == 3000
        assert repr(made.page["content_json"]).count("pageMention") == 2
        (told,) = [one for one in made.outcomes if one.kind == "page"]
        assert told.detail == {"lost": {"macro.changed": 1, "macro.missing": 1}}
    for id, made in plans("last first", pages[::-1]).items():
        assert made.page["content_json"] == found[id].page["content_json"]
        assert made.outcomes == found[id].outcomes


def test_a_page_includes_no_more_than_it_has_room_for() -> None:
    long = "<p>" + "a" * (markup.MAX_LENGTH - 7) + "</p>"
    site = Nowhere({f"t{at}": long for at in range(50)})
    source = "".join(
        '<ac:structured-macro ac:name="include"><ac:parameter ac:name=""><ac:link>'
        f'<ri:page ri:content-title="t{at}"/></ac:link></ac:parameter></ac:structured-macro>'
        for at in range(50)
    )
    found = page(source, site=site)
    # The first that does not fit is the last that is asked for: each is read from the backup.
    assert site.asked == 5
    assert losses(found) == {
        "macro.changed": ("changed", 4),
        "macro.missing": ("missing", 46),
        "link.missing": ("missing", 46),
    }


# --- A text too long --------------------------------------------------------


@pytest.fixture
def shorten(monkeypatch: pytest.MonkeyPatch) -> Callable[[int], None]:
    def shorten(length: int) -> None:
        for module in (markup, wiki, storage):
            monkeypatch.setattr(module, "MAX_LENGTH", length)

    return shorten


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("storage", "<h1>One</h1><p><b>two</b> three</p><p>four</p>"),
        ("wiki", "h1. One\n*two* three\n\nfour, five and six"),
        ("plain", "One\n\ntwo three\n\nfour, five and six"),
    ],
)
def test_the_beginning_of_a_text_too_long_is_kept_as_it_is(
    kind: str, text: str, shorten: Callable[[int], None]
) -> None:
    whole = page(text, kind)
    assert "text.too_long" not in losses(whole)
    shorten(len(text))
    assert page(text, kind).content == whole.content
    shorten(text.index("four"))
    cut = page(text, kind)
    assert losses(cut) == {"text.too_long": ("missing", 1)}
    first, second = (found.content["content"][0]["content"] for found in (whole, cut))
    shapes = [
        [(part["content"][0]["type"], words(part)) for part in found] for found in (first, second)
    ]
    assert shapes[1] == shapes[0][: len(shapes[1])]
    assert len(shapes[1]) == 2
    comment = to_comment(Text(kind, text), Nowhere())
    assert losses(comment)["text.too_long"] == ("missing", 1)


SECRET = '<ac:structured-macro ac:name="secret">'
END = "</ac:structured-macro>"


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("wiki", "open {secret}hushed{secret} more {secret}hushed{secret} end"),
        # The end that counts may be any of those that come.
        ("wiki", "open {secret:x}hushed{secret:y}hushed{secret}hushed{secret} end"),
        (
            "wiki",
            "open {code}a{code} {secret}hushed {code}{secret} hushed{code} hushed{secret} end",
        ),
        ("wiki", "open {code} a {secret}hushed{secret} b"),
        ("wiki", "open {quote}{secret:x}hushed{quote}hushed{secret} end{quote}"),
        ("wiki", "open {SECRET}hushed{Secret} end"),
        ("storage", f"<p>open</p>{SECRET}<ac:rich-text-body>hushed{END} end"),
        # A section of words that hold what looks like its end, and that of the macro.
        (
            "storage",
            f"<p>open</p>{SECRET}<ac:plain-text-body><![CDATA[hushed</ac:plain-text-body>{END}"
            f"hushed]]></ac:plain-text-body>{END}<p>end</p>",
        ),
        ("storage", f"<p>open</p>{SECRET}{SECRET}hushed{END}hushed{END}<p>end</p>"),
        # A text of its own in it is cut with it.
        ("storage", "<p>open</p>" + body("wiki", "a {secret}hushed{secret} b") + "<p>end</p>"),
        (
            "storage",
            "<p>open</p>"
            + body("wiki", f"{{secret}}hushed</ac:plain-text-body>{END}hushed{{secret}}")
            + "<p>end</p>",
        ),
        (
            "storage",
            "<p>open</p>"
            + body("html", body("wiki", "{secret}hushed{secret}").replace("]]>", "]]]]><![CDATA[>"))
            + "<p>end</p>",
        ),
        ("storage", f"<p>open</p>{SECRET.replace('secret', 'secr&#101;t')}hushed{END}<p>end</p>"),
    ],
)
def test_a_text_cut_anywhere_shows_nothing_that_was_hidden(
    kind: str, text: str, shorten: Callable[[int], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    def shown() -> str:
        source = Text(kind, text)
        found = [to_page(source, Nowhere()), to_comment(source, Nowhere())]
        parts = [str(one.content) for one in found]
        parts.extend(str(use) for use in macros.macros_in(source))
        return "\n".join(parts)

    assert "hushed" not in shown()
    plain = storage.Converter.convert
    for failing in (False, True):
        for length in range(1, len(text) + 1):
            shorten(length)
            if failing:
                monkeypatch.setattr(storage.Converter, "convert", _fail)
            said = shown()
            monkeypatch.setattr(storage.Converter, "convert", plain)
            assert "hush" not in said, (failing, length)
            if length > text.index("open") + 4:
                assert "open" in said


# Each of them begins a text of its own, where the tree is as deep as it may be once more.
ENDLESS = '<ac:structured-macro ac:name="html"><ac:plain-text-body><![CDATA[' * 300


@pytest.mark.parametrize("endless", [False, True])
@pytest.mark.parametrize(
    ("kind", "text", "code"),
    [
        ("storage", body("unmigrated-wiki-markup", "a {secret}hushed{secret}"), "text.hidden"),
        ("storage", body("html", f"a {SECRET}hushed{END}"), "text.hidden"),
        (
            "storage",
            body("html", f"a {SECRET.replace('secret', 's&#101;cret')}hushed{END}"),
            "text.hidden",
        ),
        ("storage", body("htmlcomment", "hushed"), "macro.missing"),
        ("wiki", f"{{html}}a {SECRET}hushed{END}{{html}}", "text.hidden"),
        ("wiki", "{htmlcomment}hushed{htmlcomment}", "macro.missing"),
    ],
)
def test_what_is_kept_of_a_text_that_failed_has_no_hidden_part_of_a_text_in_it(
    kind: str, text: str, code: str, endless: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if endless:
        text = (
            f"open {text} {ENDLESS}"
            if kind == "storage"
            else f"open {text} {{html}}{ENDLESS}{{html}}"
        )
    else:
        text = f"open {text}"
        monkeypatch.setattr(storage.Converter, "convert", _fail)
    found = page(text, kind)
    assert "open" in words(found.content)
    assert "hushed" not in str(found.content)
    lost = losses(found)
    assert lost["text.failed"][0] == "changed"
    assert lost[code][0] == "missing"


def test_texts_in_texts_without_end_do_not_stop_a_report() -> None:
    row = "<table><tr><th>Owner</th><td>{}</td></tr></table></ac:rich-text-body>"
    details = '<ac:structured-macro ac:name="details"><ac:rich-text-body>'
    source = f"{details}{row.format('Ada')}{END}{details}{row.format(ENDLESS)}"
    assert page_properties(Text("storage", source), Nowhere()) == [{"Owner": "Ada"}]


def _fail(*_: object) -> None:
    raise ValueError
