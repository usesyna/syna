"""The readable part of a web page: its title and main text.

A small, forgiving pass over the HTML with the standard library parser. It
drops scripts, styles, navigation, headers, footers, sidebars, forms and
whatever the page marks as hidden or as navigation, and prefers the text of
``<article>`` or ``<main>`` when the page has one. No layout is computed: it is
good enough to file and search a page, not to render it. The result is
untrusted content.
"""

from dataclasses import dataclass
from html.parser import HTMLParser

MAX_TEXT_CHARS = 200_000
MAX_TITLE_CHARS = 500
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


@dataclass(frozen=True, slots=True)
class Readable:
    title: str | None
    text: str


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        # Open elements: (tag, skipped, main).
        self.stack: list[tuple[str, bool, bool]] = []
        self.all_parts: list[str] = []
        self.main_parts: list[str] = []
        self.title_parts: list[str] = []
        self.og_title: str | None = None
        self.heading: list[str] = []
        self.in_title = False
        self.in_h1 = False

    @property
    def skipping(self) -> bool:
        return any(skipped for _, skipped, _ in self.stack)

    @property
    def in_main(self) -> bool:
        return any(main for _, _, main in self.stack)

    def _append(self, text: str) -> None:
        if self.skipping:
            return
        self.all_parts.append(text)
        if self.in_main:
            self.main_parts.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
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
        skipped = (
            tag in _SKIPPED
            or values.get("role", "").lower() in _SKIPPED_ROLES
            or "hidden" in values
            or values.get("aria-hidden", "").lower() == "true"
        )
        self.stack.append((tag, skipped, tag in _MAIN))

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        if tag == "h1":
            self.in_h1 = False
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break
        if tag in _BLOCKS:
            self._append("\n")

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
            return
        if self.in_h1 and not self.skipping:
            self.heading.append(data)
        self._append(data)


def _clean(parts: list[str]) -> str:
    lines = (" ".join(line.split()) for line in "".join(parts).splitlines())
    return "\n".join(line for line in lines if line)


def _one_line(value: str | None) -> str | None:
    value = " ".join((value or "").split())[:MAX_TITLE_CHARS]
    return value or None


def readable(html: str) -> Readable:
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
