"""The words of a text of Confluence or Jira, read a second time and in another way.

The parity document counts what is in Syna against the source. Reading the source with the
converter again would only say that the converter agrees with itself, so nothing here uses it:
a text is cut into tags and words with one expression, and only the words are kept. It knows
nothing of links, layouts or macros besides which of their parts a reader saw as words.

A word is a run of letters and digits. What a reader saw and the text does not hold (the title
behind a link without words, the name of a person mentioned, a table of contents) is not in it:
these come on top in Syna, and are counted apart.

Whoever wrote the text chose it, and may have chosen one that takes long to read. So nothing is
looked for twice: an end that is not there is not there for the next one either, and what was
gone through is not given back (``*+``).
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Container, Iterator, Sequence
from difflib import SequenceMatcher
from html import unescape

from syna.atlassian_import.model import Text

_WORD = re.compile(r"[^\W_]+")
# In the place of a name the text does not hold. A word that touches it has the name in it.
_NAME_HERE = "\ue000"
_TOUCHED = re.compile(rf"(?<![^\W_])(?:[^\W_]*+{_NAME_HERE})++[^\W_]*+")


def unescaped(text: str) -> str:
    """``html.unescape``, for a text somebody may have written to make it fail."""
    try:
        return unescape(text)
    except ValueError:
        # A character by a number of thousands of digits.
        return text


# --- Storage format and HTML ------------------------------------------------

_ATTRIBUTE = r"""\s++[\w:.-]++(?:\s*+=\s*+(?:"[^"]*+"|'[^']*+'))?+"""
_TAG = re.compile(
    rf"<(?P<close>/?)(?P<tag>[A-Za-z][\w:.-]*+)(?P<attributes>(?:{_ATTRIBUTE})*+)\s*+(?P<empty>/?)>"
)
CDATA, COMMENT = "<![CDATA[", "<!--"
# What is no tag and goes on to its end, whatever is in it.
_SPANS = ((CDATA, "]]>"), (COMMENT, "-->"), ("<!", ">"), ("<?", ">"))
_NAME = re.compile(r"""\bac:name\s*=\s*(?:"([^"]*)"|'([^']*)')""")
# Tags that end a word: blocks, cells, line breaks. All the others are a change of format, and a
# word goes on through them: <b>f</b>oo, H<sub>2</sub>O.
_ENDS = frozenset(
    ("address", "article", "aside", "blockquote", "br", "caption", "center", "col", "colgroup",
     "dd", "details", "dir", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer",
     "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "iframe", "legend", "li", "main",
     "menu", "nav", "ol", "option", "p", "pre", "script", "section", "select", "style", "summary",
     "table", "tbody", "td", "textarea", "tfoot", "th", "thead", "title", "tr", "ul",
     "ac:default-parameter", "ac:emoticon", "ac:layout", "ac:layout-cell", "ac:layout-section",
     "ac:macro", "ac:parameter", "ac:plain-text-body", "ac:rich-text-body", "ac:structured-macro",
     "ac:task", "ac:task-body", "ac:task-id", "ac:task-list", "ac:task-status")
)  # fmt: skip
# In their place is a name or a date that the text does not hold, when it says no words.
_NAMED = frozenset({"ac:link", "ac:image", "img", "time"})
# Never seen by a reader: scripts, the hints of a template, what a mention or link points to.
_UNSEEN = frozenset({"script", "style", "ac:placeholder", "ac:task-id", "ac:task-status"})
# Macros whose body is not for the readers of the page.
_UNSEEN_MACROS = frozenset({"htmlcomment", "comment", "style", "css-stylesheet"})
# What Confluence 4 could not turn into its new format, and shows as it always did.
_OLD_MARKUP = frozenset({"unmigrated-wiki-markup", "unmigrated-inline-wiki-markup"})
# The macros that show their title as words.
_TITLED = frozenset(
    ("info", "tip", "note", "warning", "panel", "code", "noformat", "expand", "status", "excerpt",
     "ui-expand", "ui-text-box")
)  # fmt: skip
# What HTML writes without an end.
_VOID = frozenset(("br", "hr", "img", "col", "area", "base", "input", "link", "meta", "wbr"))


def pieces(source: str) -> Iterator[str | tuple[str, str] | re.Match[str]]:
    """A text cut at its tags: the words between two of them, a tag as ``_TAG`` finds it, and a
    CDATA, a comment or a declaration as how it begins and what is in it. What only looks like
    one of these is words."""
    at, end = 0, len(source)
    gone: set[str] = set()
    while at < end:
        start = source.find("<", at)
        if start < 0:
            yield source[at:]
            return
        if start > at:
            yield source[at:start]
        for opening, closing in _SPANS:
            if closing in gone or not source.startswith(opening, start):
                continue
            stop = source.find(closing, start + len(opening))
            if stop < 0:
                gone.add(closing)
                continue
            yield opening, source[start + len(opening) : stop]
            at = stop + len(closing)
            break
        else:
            tag = _TAG.match(source, start)
            if tag is None:
                yield "<"
                at = start + 1
            else:
                yield tag
                at = tag.end()


def _storage(source: str, titles: Container[str]) -> str:
    said: list[str] = []
    # Of the tags that are open: the name, whether what is inside is seen, the macro, and how
    # many times something was said before.
    open_: list[tuple[str, bool, str, int]] = []
    names: Counter[str] = Counter()
    seen, macro, spoken = True, "", 0
    for piece in pieces(source):
        if isinstance(piece, tuple) and piece[0] != CDATA:
            continue
        if not isinstance(piece, re.Match):
            if seen:
                if isinstance(piece, str):
                    text = unescaped(piece)
                else:
                    text = _wiki(piece[1], titles) if macro in _OLD_MARKUP else piece[1]
                said.append(text)
                spoken += bool(text) and not text.isspace()
        else:
            tag = piece["tag"].lower()
            if tag in _ENDS:
                said.append(" ")
            elif tag in _NAMED and (piece["empty"] or tag in _VOID):
                said.append(_NAME_HERE)
                spoken += 1
            if piece["close"]:
                if not names[tag]:
                    continue
                # The nearest one of this name: what was left open inside ends with it.
                name = ""
                while name != tag:
                    name, seen, macro, before = open_.pop()
                    names[name] -= 1
                if tag in _NAMED and spoken == before:
                    said.append(_NAME_HERE)
                    spoken += 1
                continue
            if piece["empty"] or tag in _VOID:
                continue
            open_.append((tag, seen, macro, spoken))
            names[tag] += 1
            named = _NAME.search(piece["attributes"])
            name = ((named[1] or named[2] or "") if named else "").lower()
            if tag in ("ac:structured-macro", "ac:macro"):
                macro = name
                seen = seen and macro not in _UNSEEN_MACROS
            elif tag in ("ac:parameter", "ac:default-parameter"):
                seen = seen and name == "title" and macro in _TITLED
            elif tag in _UNSEEN:
                seen = False
    return _TOUCHED.sub(" ", "".join(said))


# --- Wiki markup ------------------------------------------------------------

_BLOCK = re.compile(r"\{(code|noformat)(?=[:}])")
_MACRO = re.compile(r"\{(?!\{)([a-zA-Z][\w-]*+)(?::([^{}\n]*+))?+\}")
_IMAGE = re.compile(r"(?<![\w!])!(?=[^\s!])[^!\n]++!(?![\w!])")
# The words may have brackets of their own, and people put a pair around the address too.
_LINK = re.compile(r"\[((?:[^\[\]\n]++|\[[^\[\]\n]*+\])*+)\]")
_MARK = re.compile(r"^[^\S\n]*+(?:h[1-6]\.|bq\.|\|\|?|[*#-]++(?=\s))", re.M)
_TITLE = re.compile(r"(?:^|\|)title=([^|]*)")
# These are inside a word, as in "x^2^" or "{color:red}f{color}oo": what is left is one word.
_IN_WORDS = re.compile(r"\{color(?::[^{}\n]*+)?+\}|\{[*_+^~-]\}|(?<!\\)\{\{(?!color\}(?!\}))|\}\}")
_RAISED = re.compile(r"(?<!\\)(?:\^([^\s^][^\n^]*+)(?<=\S)\^|~([^\s~][^\n~]*+)(?<=\S)~)")
# Drawn as a face or a sign, where the letter was.
_FACE = re.compile(r"(?<![\w)]):-?[DP](?!\w)|\((?:[ynix]|on|off|flag|flagoff|\*[rgby])\)(?!\w)")
_ESCAPED = re.compile(r"\\([\\{}\[\]*_!|~^+?-])")


def _titled(options: str | None) -> str:
    title = _TITLE.search(options or "")
    return f" {title[1]} " if title else " "


def _names_a_page(target: str, titles: Container[str]) -> bool:
    """Whether a link without words, "Title", "KEY:Title" or "Title#anchor", goes to a page."""
    title = target.partition("#")[0]
    return any(one and one in titles for one in (title.strip(), title.partition(":")[2].strip()))


def _wiki_words(source: str, titles: Container[str]) -> str:
    def link(found: re.Match[str]) -> str:
        words, _, rest = found[1].partition("|")
        if rest and words.strip():
            return f" {words} "
        # With nothing before the bar, the address is what is read.
        target = (rest.partition("|")[0] or words).strip().removeprefix("mailto:")
        # A person, a file or a page: Syna writes their name, which it takes from them. Not when
        # some of who reads this may not know it.
        named = target.startswith(("~", "^")) or _names_a_page(target, titles)
        return _NAME_HERE if named else f" {target} "

    text = _IN_WORDS.sub("", _FACE.sub(" ", source))
    text = _MACRO.sub(lambda found: _titled(found[2]) if found[2] else " ", text)
    text = _IMAGE.sub(_NAME_HERE, text)
    text = _RAISED.sub(lambda found: found[1] or found[2], _LINK.sub(link, text))
    text = _TOUCHED.sub(" ", _ESCAPED.sub(r"\1", text))
    return unescaped(_MARK.sub(" ", text))


def _wiki(source: str, titles: Container[str]) -> str:
    said, end, at = [], 0, 0
    gone: set[str] = set()
    while len(gone) < 2 and (found := _BLOCK.search(source, at)):
        at = found.end()
        closing = f"{{{found[1]}}}"
        if closing in gone:
            continue
        start = source.find("}", at)
        if start < 0:
            break
        stop = source.find(closing, start + 1)
        if stop < 0:
            gone.add(closing)
            continue
        options = source[at + 1 : start] if start > at else None
        said += [_wiki_words(source[end : found.start()], titles), _titled(options)]
        said += [source[start + 1 : stop], " "]
        end = at = stop + len(closing)
    said.append(_wiki_words(source[end:], titles))
    return "".join(said)


# --- Words ------------------------------------------------------------------


def words(text: str) -> list[str]:
    # The same letter however it is written: "x<sup>2</sup>" is "x²" in Syna.
    return _WORD.findall(unicodedata.normalize("NFKC", text))


def words_of(text: Text | None, titles: Container[str] = ()) -> list[str]:
    """The words a reader of the source saw, in order. ``titles``: those of the pages there."""
    if text is None or not text.text:
        return []
    if text.format in ("storage", "html"):
        return words(_storage(text.text, titles))
    return words(_wiki(text.text, titles) if text.format == "wiki" else text.text)


# More words than these are not a matter of where one ends.
_FEW = 200
# Nor is it asked of texts that say few words very many times: how many pairs of the same word
# there may be between the two.
_PAIRS = 1_000_000


def compare(source: Sequence[str], now: Sequence[str]) -> tuple[int, int, bool]:
    """How many words of the source are not there now, how many are there on top, and whether
    they are all there in another order."""
    there = iter(now)
    if all(word in there for word in source):
        return 0, len(now) - len(source), False
    # What is between two words of the markup may be nothing on the page: "*one*^2^".
    if "".join(source) == "".join(now):
        return 0, 0, False
    before, after = Counter(source), Counter(now)
    lost = (before - after).total()
    if 0 < lost <= _FEW:
        source, now = _apart(source, now)
        pairs = Counter(now)
        few = sum(pairs[word] for word in source) <= _PAIRS
        steps = SequenceMatcher(None, source, now, False).get_opcodes() if few else []
        joined = [
            (old, new)
            for step, a, b, c, d in steps
            if step == "replace" and "".join(old := source[a:b]) == "".join(new := now[c:d])
        ]
        for old, new in joined:
            before.subtract(old)
            after.subtract(new)
        lost = (+before - +after).total()
        if not lost and joined:
            return 0, (+after - +before).total(), False
    return lost, (after - before).total(), not lost


def _apart(one: Sequence[str], other: Sequence[str]) -> tuple[Sequence[str], Sequence[str]]:
    """The two without what they begin and end with alike."""
    size = min(len(one), len(other))
    start = next((n for n in range(size) if one[n] != other[n]), size)
    size -= start
    end = next((n for n in range(size) if one[-1 - n] != other[-1 - n]), size)
    return one[start : len(one) - end], other[start : len(other) - end]
