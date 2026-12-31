"""The wiki markup of Jira, which Confluence also spoke before its version 4, as the tree of
``markup``: the same elements storage format has, so that one converter serves both.

Markup is read from the outside in. Macros first, since what is between two ``{code}`` means
nothing else; then what holds signs of its own (links, pictures, addresses, monospaced text).
Each becomes a node held aside, with a mark in its place that no rule after it reads. Only then
come the lines (headings, lists, tables) and, in each, bold, italic and the others. Text that
is not quite markup stays as it was typed: a log pasted without ``{code}`` is full of it.
"""

import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import islice
from typing import Protocol

from syna.atlassian_import.text.macros import hides, known
from syna.atlassian_import.text.markup import MAX_LENGTH, Node, clean, unescape

# The two ends of a mark, and a bar that parts nothing; nothing a person types.
_OPEN, _SHUT, _BAR = "\ue000", "\ue001", "\ue002"
_HELD = re.compile(f"{_OPEN}(\\d+){_SHUT}")
# A backslash before a sign makes it plain; two are a line break.
_FREE = r"(?<!(?<!\\)\\)"
_NAME = r"\{([a-zA-Z][\w-]*)(?::([^{}\n]*))?\}"
# A coloured brace is written "{color:red}{{color}" by the editor of Jira.
_MACRO = re.compile(rf"{_FREE}(?:(?<![{{$])|(?<=\{{)(?=\{{color\}}(?!\}}))){_NAME}")
# The same for a macro that hides its body: after any sign ("${secret}100{secret}"), but not a
# name alone in monospaced text ("{{secret}}").
_GUARD = re.compile(rf"{_FREE}(?:(?<!\{{)|(?=\{{[\w-]+(?::|\}}(?!\}})))){_NAME}")
# Before a word in braces that stands for a value: "?key={secret}", "{user}:{password}".
_GLUED = frozenset(":=/@&?\"'")
# Handlers whose body is not markup, and those whose body is.
_RAW = frozenset({"code", "source", "math", "math_inline", "csv", "html", "markdown", "hidden"})
_HOLDS = frozenset(
    {
        "align",
        "aside",
        "body",
        "callout",
        "chart",
        "color",
        "column",
        "excerpt",
        "expand",
        "footnote",
        "form",
        "quote",
        "section",
        "strike",
        "tab",
        "tabs",
        "tasklist",
        "toc_zone",
    }
)
# Macros that say all with their name, besides those with a hyphen in it. Another one without
# parameters is a word in braces: "/users/{id}/orders/{status}".
_ALONE = frozenset(
    {"toc", "children", "pagetree", "attachments", "gallery"}
    | {"pagetreesearch", "livesearch", "contributors", "contentbylabel", "listlabels", "navmap"}
)
# How deep phrases, lists and macros may be in each other: past it, signs are text.
_DEPTH = 12
_LIST_DEPTH = 20
_MACRO_DEPTH = 20

# In braces a sign is markup also in the middle of a word, where alone it is text: "m{^}2{^}",
# and with braces only where it touches the word: "m{^}2^", "_re_{_}do".
_BRACED = re.compile(r"\{(?:[*_+^~-]|\?\?)\}")
_FORCED = re.compile(
    r"(?<!\\)\{(?P<sign>[*_+^~-]|\?\?)\}(?P<words>[^\n]+?)"
    r"(?:\{(?P=sign)\}|(?<=[^\s{])(?P=sign)(?!\w|\}|\{(?P=sign)\}))"
    r"|(?<![\w\\{*_+^~?-])(?P<first>[*_+^~-]|\?\?)(?=\S)"
    r"(?P<inside>(?:(?!(?P=first)(?!\w))[^\n]){1,300}?)(?<=\S)\{(?P=first)\}"
)
_LINK_SCHEME = re.compile(r"(?i)(?:https?|ftps?|file|mailto|tel|sip|notes|irc|smb):|//|www\.|\\\\")
# "[words|[https://example.com]]", as people write it by hand.
_DOUBLED = re.compile(r"(?<!\\)\[([^\[\]|\n]+)\|\[(https?://[^\[\]|\s]+)\]\]")
_FILE_NAME = re.compile(r"(?i)\.[a-z0-9]{2,5}$")
# What a backslash before it makes a plain sign.
_SIGN = r"[*_?+^~{}\[\]|!#-]"
_ESCAPED = re.compile(rf"\\({_SIGN})")
_PICTURE = r"(?<![\w!])!(?P<image>[^\s!|][^!|\n]{0,500})(?:\|(?P<options>[^!\n]{0,500}))?!(?!\w)"
_PICTURES = re.compile(_PICTURE)
_ATOM = re.compile(
    r"(?P<newline>\\\\(?=\s|$))"
    rf"|\\(?P<escaped>{_SIGN})"
    r"|(?<!\{\{)\{\{(?P<mono>[^\n]{0,3000}?)\}\}(?!\})"
    r"|\[(?P<link>[^\[\]\n]{1,3000}"
    r"|(?:[^\[\]\n]|\[[^\[\]\n|]*\]){1,500}\|(?:https?://|mailto:)[^\s\[\]|]+)\]"
    rf"|{_PICTURE}"
    rf"|(?P<url>(?<![\w/])(?:https?|ftp)://[^\s<>\"'|\[\]{{}}\\{_OPEN}{_SHUT}]+)"
    r"|(?<![\w)])(?P<face>:-?\)|:-?\(|:-?P(?!\w)|:-?D(?!\w)|;-?\)"
    r"|\((?:[yn/x!+?*i-]|\*[rgby]|on|off|flag|flagoff)\))(?!\w)"
    r"|(?P<key>(?<![\w/.#-])[A-Z][A-Z0-9_]{1,30}-\d{1,9}(?![\w-]))",
    re.MULTILINE,
)
_FACES = {
    ":)": "smile",
    ":-)": "smile",
    ":(": "sad",
    ":-(": "sad",
    ":P": "cheeky",
    ":-P": "cheeky",
    ":D": "laugh",
    ":-D": "laugh",
    ";)": "wink",
    ";-)": "wink",
    "(y)": "thumbs-up",
    "(n)": "thumbs-down",
    "(i)": "information",
    "(/)": "tick",
    "(x)": "cross",
    "(!)": "warning",
    "(+)": "plus",
    "(-)": "minus",
    "(?)": "question",
    "(on)": "light-on",
    "(off)": "light-off",
    "(*)": "yellow-star",
    "(*y)": "yellow-star",
    "(*r)": "red-star",
    "(*g)": "green-star",
    "(*b)": "blue-star",
    "(flag)": "flag",
    "(flagoff)": "flag-off",
}
_PHRASES = {
    "*": "strong",
    "_": "em",
    "-": "del",
    "+": "ins",
    "^": "sup",
    "~": "sub",
    "??": "cite",
}
# A pair of signs that hugs its words and stands apart from other words: "2^10", "1.2~3" and
# "a_b_c" are what they look like, in Jira too.
_OPENS = re.compile(r"(?<![\w\\])(?:([*_+^~-])(?!\1)|(\?\?)(?!\?))(?=\S)")
_CLOSES = {
    sign: re.compile(rf"(?<=\S){re.escape(sign)}(?!{re.escape(sign[0])})(?!\w)")
    for sign in _PHRASES
}
# A phrase longer than this is two signs that have nothing to do with each other.
_PHRASE_LENGTH = 3000
_HEADING = re.compile(r"\s*h([1-6])\.(?:\s+(.*)|\s*$)")
_QUOTE = re.compile(r"\s*bq\.\s*(.*)")
_RULE = re.compile(r"\s*-{4,}\s*$")
_ROW = re.compile(r"\s*\|")
_ITEM = re.compile(r"\s*([*#]+-?|-)\s+(\S.*)")
_DASH = {"---": "\u2014", "--": "\u2013"}
_DASHES = re.compile(r"(?<=\s)(---?)(?=\s)")


class Known(Protocol):
    """What the reader asks about the names it meets, before it takes them for links."""

    def has_page(self, space_key: str | None, title: str) -> bool: ...
    def has_issue(self, key: str) -> bool: ...


@dataclass(slots=True)
class _Frame:
    """A macro still open, with the text it holds so far."""

    name: str
    params: str | None
    written: str
    parts: list[str] = field(default_factory=list)


def parse(source: str, names: Known | None = None, *, confluence: bool = False) -> Node:
    """The tree of a text in wiki markup. ``confluence``: ``[Title]`` is a link also when no
    page has that title; in Jira it is a word in brackets. Of a text too long, as in ``markup``."""
    text = clean(source)
    whole_text = len(text) <= MAX_LENGTH
    text = text[:MAX_LENGTH].translate(dict.fromkeys(map(ord, (_OPEN, _SHUT, _BAR))))
    reader = _Reader(names, confluence)
    if not whole_text:
        # A macro without its end is words in braces, and here the end may be past the cut.
        guard = next((match for match in _GUARD.finditer(text) if hides(match[1])), None)
        if guard is not None:
            text = text[: guard.start()] + reader.hold(_macro(guard[1].lower(), guard[2]))
    return Node("#document", {}, reader.blocks(reader.read_macros(text)))


class _Reader:
    def __init__(self, names: Known | None, confluence: bool) -> None:
        self.names = names
        self.confluence = confluence
        self.held: list[Node | str] = []
        # Inside the words of a link, where an address or a key is only text.
        self.in_label = False

    def hold(self, node: Node | str) -> str:
        self.held.append(node)
        return f"{_OPEN}{len(self.held) - 1}{_SHUT}"

    # --- Macros ---

    def read_macros(self, text: str) -> str:
        """The text with each macro held aside, those inside others first."""
        text = self._without_guarded(text)
        lower = text.lower()
        ends: dict[str, int] = {}
        frames = [_Frame("", None, "")]
        # Up to where the text was taken, and from where to look on.
        taken = at = 0
        while match := _MACRO.search(text, at):
            name, params, at = match[1].lower(), match[2], match.end()
            spec = known(name)
            if spec is None:
                continue
            if name not in ends:
                ends[name] = lower.rfind(f"{{{name}}}")
            closes = ends[name] >= at
            if spec.how in _RAW and closes:
                end = lower.index(f"{{{name}}}", at)
                frames[-1].parts.append(text[taken : match.start()])
                frames[-1].parts.append(self.hold(_macro(name, params, plain=text[at:end])))
                taken = at = end + len(name) + 2
                continue
            inside = params is None and any(frame.name == name for frame in frames[1:])
            if inside or (spec.how in _HOLDS and closes and len(frames) < _MACRO_DEPTH):
                frames[-1].parts.append(text[taken : match.start()])
                taken = at
                if not inside:
                    frames.append(_Frame(name, params, match[0]))
                    continue
                while frames[-1].name != name:
                    _give_up(frames)
                frame = frames.pop()
                frames[-1].parts.append(self.hold(self._holding(frame)))
            elif params is not None or name in _ALONE or "-" in name:
                frames[-1].parts.append(text[taken : match.start()])
                frames[-1].parts.append(self.hold(_macro(name, params)))
                taken = at
        frames[-1].parts.append(text[taken:])
        while len(frames) > 1:
            _give_up(frames)
        return "".join(frames[0].parts)

    def _without_guarded(self, text: str) -> str:
        """The text with each macro that hid its body held aside without it. Before all others:
        a body that is not closed well, or lies too deep, would be text again."""
        # Where each macro closes last: an end that is behind closes nothing.
        ends: dict[str, int] = {}
        for match in _GUARD.finditer(text):
            if _closes(match):
                ends[match[1].lower()] = match.start()
        if not any(map(hides, ends)):
            return text
        lower = text.lower()

        def after_body(name: str, at: int) -> int:
            """Past a body that is not markup, which opens at ``at``."""
            spec = known(name)
            if spec is None or spec.how not in _RAW or ends.get(name, -1) < at:
                return at
            return lower.index(f"{{{name}}}", at) + len(name) + 2

        # Those that hide, in order, and by name with the place each has there: looking for an end
        # in the text again would take, with many names, all of it for each.
        guards: list[tuple[str, int, re.Match[str]]] = []
        named: dict[str, list[re.Match[str]]] = {}
        at = 0
        while match := _GUARD.search(text, at):
            name, at = match[1].lower(), match.end()
            if hides(name):
                same = named.setdefault(name, [])
                same.append(match)
                guards.append((name, len(same), match))
            else:
                at = after_body(name, at)

        def closed(name: str, after: int) -> re.Match[str] | None:
            """The end of a macro that hides: its own, when others of its name are in it."""
            opened, last = 1, None
            for match in islice(named[name], after, None):
                if match[2] is not None:
                    opened += 1
                elif _closes(match):
                    opened, last = opened - 1, match
                    if not opened:
                        break
            return last

        parts: list[str] = []
        taken = 0
        for name, place, match in guards:
            if match.start() < taken or ends.get(name, -1) < match.end():
                continue
            end = closed(name, place)
            if match[2] is None and end and {_before(match), _before(end)} <= _GLUED:
                continue
            parts += (text[taken : match.start()], self.hold(_macro(name, match[2])))
            taken = end.end() if end else len(text)
        return "".join([*parts, text[taken:]])

    def _holding(self, frame: _Frame) -> Node:
        text = "".join(frame.parts)
        if frame.name == "color":
            style = f"color: {(frame.params or '').split('|')[0].split('=')[-1]}"
            return Node("span", {"style": style}, self.flowing(text))
        return _macro(frame.name, frame.params, rich=self.flowing(text))

    def flowing(self, text: str) -> list[Node | str]:
        """The inside of a macro: blocks, or part of a sentence when there is only that."""
        lines = text.split("\n")
        if any(not line.strip() or _starts_block(line) for line in lines):
            return self.blocks(text)
        return self._lines(self.protect(text).split("\n"))

    # --- What holds signs of its own ---

    def protect(self, text: str) -> str:
        if _BRACED.search(text):
            text = _FORCED.sub(self._forced, text)
        return _ATOM.sub(self._atom, _DOUBLED.sub(r"[\1|\2]", text))

    def _forced(self, match: re.Match[str]) -> str:
        sign = match["sign"] or match["first"]
        words = self.inline(self.protect(match["words"] or match["inside"]))
        return self.hold(_phrase(sign, words))

    def _atom(self, match: re.Match[str]) -> str:
        kind = match.lastgroup
        if kind == "options":
            kind = "image"
        whole = match[0]
        if kind == "newline":
            return self.hold(Node("br"))
        if kind == "escaped":
            return self.hold(match["escaped"])
        if kind == "mono":
            words = _ESCAPED.sub(r"\1", match["mono"])
            return self.hold(Node("code", {}, list(self._say(words))))
        if kind == "link":
            found = self._link(match["link"])
            return self.hold(found) if found is not None else self._bracketed(match["link"])
        if kind == "image":
            image = self._image(match["image"], match["options"] or "")
            return self.hold(image) if image is not None else whole
        if self.in_label and kind in ("url", "key"):
            return whole
        if kind == "url":
            address = whole.rstrip(".,;:!?*_)")
            if address.count("(") > address.count(")") and whole[len(address) :][:1] == ")":
                address += ")"
            node = Node("a", {"href": unescape(address)}, [unescape(address)])
            return self.hold(node) + whole[len(address) :]
        if kind == "face":
            return self.hold(Node("ac:emoticon", {"ac:name": _FACES[whole]}))
        if self.names is not None and self.names.has_issue(whole):
            return self.hold(_macro("jira", whole))
        return whole

    def _bracketed(self, inner: str) -> str:
        """Words in brackets that are no link: what is in them is read on its own."""
        return self.hold("[") + _ATOM.sub(self._atom, inner) + self.hold("]")

    def _link(self, inner: str) -> Node | None:
        # The bar before the options of a picture is not the one before the address.
        inner = _PICTURES.sub(self._one_part, inner)
        parts = [part.strip().replace(_BAR, "|") for part in inner.split("|")]
        alias, target = (None, parts[0]) if len(parts) == 1 else (parts[0], parts[1])
        if not target or _OPEN in "".join(parts[alias is not None :]):
            # Nothing, or no name: a macro is in it.
            return None
        if alias is None and _PICTURES.fullmatch(target):
            return None
        label = self._label(alias) if alias else []
        if _LINK_SCHEME.match(target):
            address = unescape(target)
            return Node("a", {"href": address}, label or [address.removeprefix("mailto:")])
        if target.startswith("^") and len(target) > 1:
            return _link(Node("ri:attachment", {"ri:filename": target[1:]}), label)
        if target.startswith("~") and re.fullmatch(r"~[^\s|]+", target):
            person = target[1:]
            if person.startswith("accountid:"):
                return _link(Node("ri:user", {"ri:userkey": person[10:]}), label)
            return _link(Node("ri:user", {"ri:username": person}), label)
        if target.startswith("#") and len(target) > 1:
            if alias is None and not self.confluence and " " in target:
                return None
            node = _link(None, label or [target[1:]])
            node.attrs["ac:anchor"] = target[1:]
            return node
        if re.fullmatch(r"[^\s@]+@[^\s@]+\.[a-z]{2,}", target, re.IGNORECASE):
            return Node("a", {"href": f"mailto:{target}"}, label or [target])
        found = self._page_link(target, label)
        if found is None and any(
            isinstance(node, Node) and node.tag == "ac:image" for node in label
        ):
            # A picture that leads nowhere: the address is said beside it.
            return Node("a", {"href": unescape(target)}, label)
        return found

    def _one_part(self, match: re.Match[str]) -> str:
        if self._image(match["image"], match["options"] or "") is None:
            return match[0]
        return match[0].replace("|", _BAR)

    def _label(self, text: str) -> list[Node | str]:
        before, self.in_label = self.in_label, True
        try:
            return self.inline(self.protect(text))
        finally:
            self.in_label = before

    def _page_link(self, target: str, label: list[Node | str]) -> Node | None:
        """``SPACE:Title#anchor``, ``Title^file.png`` or a blog post by its day."""
        title, _, anchor = target.partition("#")
        title, _, file = title.partition("^")
        space, colon, rest = title.partition(":")
        if colon and rest and re.fullmatch(r"~?[A-Za-z0-9._-]+", space):
            title = rest
        else:
            space = ""
        kind = "ri:page"
        if day := re.fullmatch(r"/(\d{4}/\d{1,2}/\d{1,2})/(.+)", title):
            kind, title = "ri:blog-post", day[2]
        title = unescape(title).strip()
        exists = self.names is not None and self.names.has_page(space or None, title)
        if not title or not (exists or self.confluence):
            return None
        attrs = {"ri:content-title": title}
        if space:
            attrs["ri:space-key"] = space
        page = Node(kind, attrs)
        if file:
            return _link(Node("ri:attachment", {"ri:filename": file}, [page]), label)
        node = _link(page, label)
        if anchor:
            node.attrs["ac:anchor"] = anchor
        return node

    def _image(self, target: str, options: str) -> Node | None:
        target = target.strip()
        web = re.match(r"(?i)https?://", target)
        if not web and (not _FILE_NAME.search(target) or "  " in target):
            return None
        attrs: dict[str, str] = {}
        for option in options.split(","):
            name, _, value = option.partition("=")
            name, value = name.strip().lower(), value.strip().strip("\"'")
            if name == "thumbnail":
                attrs["ac:thumbnail"] = "true"
            elif name in ("width", "height", "align", "alt", "title"):
                attrs[f"ac:{name}"] = value
        if web:
            return Node("ac:image", attrs, [Node("ri:url", {"ri:value": unescape(target)})])
        page, caret, name = target.partition("^")
        file = Node("ri:attachment", {"ri:filename": unescape(name if caret else target)})
        if caret and page:
            space, colon, title = page.partition(":")
            where = {"ri:content-title": title if colon else page}
            file.children.append(
                Node("ri:page", {**where, "ri:space-key": space} if colon else where)
            )
        return Node("ac:image", attrs, [file])

    # --- Lines ---

    def blocks(self, text: str) -> list[Node | str]:
        lines = self.protect(text).split("\n")
        out: list[Node | str] = []
        at = 0
        while at < len(lines):
            line = lines[at]
            if not line.strip():
                at += 1
            elif found := _HEADING.match(line):
                out.append(Node(f"h{found[1]}", {}, self.inline(found[2] or "")))
                at += 1
            elif found := _QUOTE.match(line):
                out.append(Node("blockquote", {}, [Node("p", {}, self.inline(found[1]))]))
                at += 1
            elif _RULE.match(line):
                out.append(Node("hr"))
                at += 1
            elif _ROW.match(line):
                at = self._table(lines, at, out)
            elif _ITEM.match(line):
                at = self._list(lines, at, out)
            else:
                end = at + 1
                while end < len(lines) and lines[end].strip() and not _starts_block(lines[end]):
                    end += 1
                out.append(Node("p", {}, self._lines(lines[at:end])))
                at = end
        return out

    def _lines(self, lines: list[str]) -> list[Node | str]:
        out: list[Node | str] = []
        for index, line in enumerate(lines):
            if index:
                out.append(Node("br"))
            out.extend(self.inline(line))
        return out

    def _list(self, lines: list[str], at: int, out: list[Node | str]) -> int:
        # The lists open at each level, with the sign that opened them.
        opened: list[tuple[str, Node]] = []
        while at < len(lines) and (found := _ITEM.match(lines[at])):
            signs = found[1][:_LIST_DEPTH]
            same = 0
            while same < min(len(opened), len(signs)) and opened[same][0] == signs[same]:
                same += 1
            # An item one level up goes on with the list of that level.
            del opened[same:]
            for sign in signs[len(opened) :]:
                node = Node("ol" if sign == "#" else "ul")
                if not opened:
                    out.append(node)
                else:
                    items = opened[-1][1].children
                    last = items[-1] if items else None
                    (last.children if isinstance(last, Node) else items).append(node)
                opened.append((sign, node))
            text = [found[2]]
            at += 1
            while at < len(lines) and lines[at].strip() and not _starts_block(lines[at]):
                text.append(lines[at])
                at += 1
            opened[-1][1].children.append(Node("li", {}, self._lines(text)))
        return at

    def _table(self, lines: list[str], at: int, out: list[Node | str]) -> int:
        table = Node("table")
        while at < len(lines) and _ROW.match(lines[at]):
            row = lines[at]
            at += 1
            # A cell may go on for more lines, until a bar ends one.
            while (
                at < len(lines)
                and not row.rstrip().endswith("|")
                and lines[at].strip()
                and not _ROW.match(lines[at])
            ):
                row = f"{row}\n{lines[at]}"
                at += 1
            table.children.append(self._row(row.strip()))
        out.append(table)
        return at

    def _row(self, text: str) -> Node:
        row = Node("tr")
        parts = re.split(r"(\|\|?)", text)
        for index in range(1, len(parts), 2):
            words = parts[index + 1]
            if index + 2 >= len(parts) and not words.strip():
                break
            tag = "th" if parts[index] == "||" else "td"
            many = "\n" in words
            children = self._cell_blocks(words) if many else self.inline(words)
            row.children.append(Node(tag, {}, children))
        return row

    def _cell_blocks(self, text: str) -> list[Node | str]:
        lines = text.split("\n")
        if any(_ITEM.match(line) for line in lines):
            out: list[Node | str] = []
            at = 0
            while at < len(lines):
                if _ITEM.match(lines[at]):
                    at = self._list(lines, at, out)
                else:
                    out.append(Node("p", {}, self.inline(lines[at])))
                    at += 1
            return out
        return self._lines(lines)

    # --- Words ---

    def inline(self, text: str, depth: int = 0) -> list[Node | str]:
        out: list[Node | str] = []
        taken = 0
        ends: dict[str, list[int]] = {}
        for match in _OPENS.finditer(text) if depth < _DEPTH else ():
            start, begin, sign = match.start(), match.end(), match[1] or match[2]
            if start < taken or (start and text[start - 1] == sign[0]):
                # Inside the phrase before, or one of a row of signs ("--flag", "****").
                continue
            if sign not in ends:
                ends[sign] = [end.start() for end in _CLOSES[sign].finditer(text)]
            at = bisect_right(ends[sign], begin)
            if at == len(ends[sign]) or ends[sign][at] - begin > _PHRASE_LENGTH:
                continue
            end = ends[sign][at]
            out.extend(self._say(text[taken:start]))
            out.append(_phrase(sign, self.inline(text[begin:end], depth + 1)))
            taken = end + len(sign)
        out.extend(self._say(text[taken:]))
        return out

    def _say(self, text: str) -> Iterator[Node | str]:
        """Plain words, with what was held aside back in its place."""
        parts = _HELD.split(text)
        for index, part in enumerate(parts):
            if index % 2:
                yield self.held[int(part)]
            elif part:
                yield unescape(_DASHES.sub(lambda match: _DASH[match[1]], part))


def _phrase(sign: str, words: list[Node | str]) -> Node:
    """``sign``: kept for the words no small character exists for, which read as others without."""
    return Node(_PHRASES[sign], {"sign": sign} if sign in "^~" else {}, words)


def _before(match: re.Match[str]) -> str:
    return match.string[max(match.start() - 1, 0) : match.start()]


def _closes(match: re.Match[str]) -> bool:
    """Whether a macro may end here: "${name}" is a variable of a script."""
    return match[2] is None and _before(match) != "$"


def _give_up(frames: list[_Frame]) -> None:
    """A macro that never ends is the text it was written with."""
    frame = frames.pop()
    frames[-1].parts.append(frame.written)
    frames[-1].parts.extend(frame.parts)


def _starts_block(line: str) -> bool:
    return any(rule.match(line) for rule in (_ROW, _ITEM, _HEADING, _QUOTE, _RULE))


def _link(target: Node | None, label: list[Node | str]) -> Node:
    children: list[Node | str] = [target] if target is not None else []
    if label:
        children.append(Node("ac:link-body", {}, label))
    return Node("ac:link", {}, children)


def _macro(
    name: str,
    params: str | None,
    *,
    plain: str | None = None,
    rich: list[Node | str] | None = None,
) -> Node:
    node = Node("ac:structured-macro", {"ac:name": name})
    for part in (params or "").split("|"):
        key, equals, value = part.partition("=")
        if not equals:
            key, value = "", part
        if value.strip():
            node.children.append(
                Node("ac:parameter", {"ac:name": key.strip()}, [unescape(value.strip())])
            )
    if plain is not None:
        node.children.append(Node("ac:plain-text-body", {}, [plain] if plain else []))
    if rich is not None:
        node.children.append(Node("ac:rich-text-body", {}, rich))
    return node
