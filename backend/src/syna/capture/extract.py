"""The readable part of a web page: its title and main text.

A small, forgiving pass over the HTML with the standard library parser. It
drops scripts, styles, navigation, headers, footers, sidebars, forms and
whatever the page marks as hidden or as navigation, and prefers the text of
``<article>`` or ``<main>`` when the page has one. No layout is computed: it is
good enough to file and search a page, not to render it. The result is
untrusted content.

The work grows in step with the page: open elements are counted rather than
searched, and a page nested deeper than :data:`MAX_DEPTH` or with more than
:data:`MAX_EVENTS` tags and text runs raises :class:`TooComplex` as soon as it
gets there.
"""

from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser

MAX_TEXT_CHARS = 200_000
MAX_TITLE_CHARS = 500
# Browsers stop nesting about here too.
MAX_DEPTH = 512
# Tags and text runs read from one page; a 2 MB page of ordinary markup stays well below.
MAX_EVENTS = 400_000
# Below this, the text of <article>/<main> is not trusted to be the page's content.
_MIN_MAIN_CHARS = 200

_SKIPPED = frozenset(
    {
        "script", "style", "noscript", "template", "svg", "canvas", "iframe", "object",
        "nav", "header", "footer", "aside", "form", "button", "select", "dialog", "head",
    }
)  # fmt: skip
_SKIPPED_ROLES = frozenset({"navigation", "banner", "contentinfo", "complementary", "search"})
_MAIN = frozenset({"article", "main"})
_BLOCKS = frozenset(
    {
        "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table",
        "section", "article", "ul", "ol", "pre", "blockquote", "hr", "dt", "dd", "main",
        "figure", "figcaption",
    }
)  # fmt: skip
_VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
)
# Elements whose end tag may be left out: a new one closes the one still open.
_SELF_CLOSING_SIBLINGS = frozenset({"p", "li", "dt", "dd", "tr", "td", "th", "option"})


@dataclass(frozen=True, slots=True)
class Readable:
    title: str | None
    text: str


class TooComplex(Exception):
    """The page is nested too deeply or holds too many elements to be read."""


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        # Open elements: (tag, skipped, main), with counters instead of searches.
        self.stack: list[tuple[str, bool, bool]] = []
        self.open_tags: Counter[str] = Counter()
        self.skipped_depth = 0
        self.main_depth = 0
        self.events = 0
        self.all_parts: list[str] = []
        self.main_parts: list[str] = []
        self.title_parts: list[str] = []
        self.og_title: str | None = None
        self.heading: list[str] = []
        self.in_title = False
        self.in_h1 = False

    def _count(self) -> None:
        self.events += 1
        if self.events > MAX_EVENTS:
            raise TooComplex

    def _push(self, tag: str, skipped: bool, main: bool) -> None:
        if len(self.stack) >= MAX_DEPTH:
            raise TooComplex
        self.stack.append((tag, skipped, main))
        self.open_tags[tag] += 1
        self.skipped_depth += skipped
        self.main_depth += main

    def _pop_to(self, tag: str) -> None:
        """Close the innermost open ``tag`` and everything opened inside it."""
        while self.stack:
            name, skipped, main = self.stack.pop()
            self.open_tags[name] -= 1
            self.skipped_depth -= skipped
            self.main_depth -= main
            if name == tag:
                return

    def _append(self, text: str) -> None:
        if self.skipped_depth:
            return
        self.all_parts.append(text)
        if self.main_depth:
            self.main_parts.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._count()
        values = {name: (value or "") for name, value in attrs}
        if tag == "meta" and values.get("property", "").lower() == "og:title":
            self.og_title = values.get("content") or self.og_title
        if tag == "title":
            self.in_title = True
        if tag == "h1" and not self.heading:
            self.in_h1 = True
        if tag in _BLOCKS:
            self._append("\n")
        if tag in _VOID:
            return
        if tag in _SELF_CLOSING_SIBLINGS and self.stack and self.stack[-1][0] == tag:
            self._pop_to(tag)
        skipped = (
            tag in _SKIPPED
            or values.get("role", "").lower() in _SKIPPED_ROLES
            or "hidden" in values
            or values.get("aria-hidden", "").lower() == "true"
        )
        self._push(tag, skipped, tag in _MAIN)

    def handle_endtag(self, tag: str) -> None:
        self._count()
        if tag == "title":
            self.in_title = False
        if tag == "h1":
            self.in_h1 = False
        if self.open_tags[tag] > 0:
            self._pop_to(tag)
        if tag in _BLOCKS:
            self._append("\n")

    def handle_data(self, data: str) -> None:
        self._count()
        if self.in_title:
            self.title_parts.append(data)
            return
        if self.in_h1 and not self.skipped_depth:
            self.heading.append(data)
        self._append(data)


def _clean(parts: list[str]) -> str:
    lines = (" ".join(line.split()) for line in "".join(parts).splitlines())
    return "\n".join(line for line in lines if line)


def _one_line(value: str | None) -> str | None:
    value = " ".join((value or "").split())[:MAX_TITLE_CHARS]
    return value or None


def readable(html: str) -> Readable:
    """The title and main text of a page; raises :class:`TooComplex`."""
    parser = _Parser()
    parser.feed(html)
    parser.close()
    main = _clean(parser.main_parts)
    text = main if len(main) >= _MIN_MAIN_CHARS else _clean(parser.all_parts)
    title = (
        _one_line(parser.og_title)
        or _one_line("".join(parser.title_parts))
        or _one_line("".join(parser.heading))
    )
    return Readable(title=title, text=text[:MAX_TEXT_CHARS])
