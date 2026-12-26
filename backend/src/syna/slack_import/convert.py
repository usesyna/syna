"""The text of a Slack message ("mrkdwn") as the Markdown of Syna.

Slack escapes ``&``, ``<`` and ``>`` and writes everything it knows between angle brackets:
``<@U1>``, ``<#C1|name>``, ``<!here>``, ``<https://...|label>``. The rest is what somebody
typed: it is escaped, so that it never becomes a reference, a heading or a link it was not.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import emoji as emoji_data

_CODE = re.compile(r"```(.+?)```|`([^`\n]+)`", re.DOTALL)
_SPECIAL = re.compile(r"<([^<>\n]{1,3000})>")
_MARK = r"(?<![\w{c}]){c}(?=\S)([^\n{c}]+?)(?<=\S){c}(?![\w{c}])"
_BOLD = re.compile(_MARK.replace("{c}", r"\*"))
_ITALIC = re.compile(_MARK.replace("{c}", "_"))
_STRIKE = re.compile(_MARK.replace("{c}", "~"))
_SHORTCODE = re.compile(r":([a-z0-9_+'-]{1,60}):(?::skin-tone-([2-6]):)?")
# What Markdown would read as formatting: not the underscore inside a word, nor a lone star.
_LITERAL = re.compile(r"[\\`\[\]<]|~~|\*(?=\S)|(?<=\S)\*|(?<!\w)_|_(?!\w)")
# Typed at the start of a line, these make a heading or a rule. Lists read the same in both.
_LINE_START = re.compile(r"(?m)^([ \t]*)(#{1,6}(?=\s)|=+[ \t]*$|-{2,}[ \t]*$)")
_LIST = re.compile(r"(?m)^([ \t]*)[•◦▪]\s+")
_TONES = {"2": "\U0001f3fb", "3": "\U0001f3fc", "4": "\U0001f3fd", "5": "\U0001f3fe"}
_TONES["6"] = "\U0001f3ff"
_ARCHIVE = re.compile(
    r"https://[a-z0-9.-]+\.slack\.com/archives/([A-Z0-9]{2,32})(?:/p(\d{15,16}))?(?:[?#].*)?",
    re.IGNORECASE,
)
# Names Slack gives to emoji the Unicode aliases call otherwise.
_RENAMED = {
    "simple_smile": "slightly_smiling_face",
    "thumbsup_all": "thumbsup",
    "man-shrugging": "man_shrugging",
    "woman-shrugging": "woman_shrugging",
    "man-facepalming": "man_facepalming",
    "woman-facepalming": "woman_facepalming",
}


def emoji_of(name: str, tone: str | None = None) -> str:
    """The Unicode emoji of a Slack name (``+1``, ``+1::skin-tone-3``), or ``:name:``."""
    if "::skin-tone-" in name:
        name, _, tone = name.partition("::skin-tone-")
    known = _RENAMED.get(name, name)
    for candidate in (known, known.replace("-", "_"), f"flag_for_{known.removeprefix('flag-')}"):
        found = emoji_data.emojize(f":{candidate}:", language="alias")
        if not found.startswith(":"):
            return found.rstrip("\ufe0f") + _TONES[tone] if tone in _TONES else found
    if re.fullmatch(r"flag-[a-z]{2}", name):
        return "".join(chr(0x1F1E6 + ord(letter) - ord("a")) for letter in name[5:])
    return f":{name}:"[:64]


def _unescape(text: str) -> str:
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def literal(text: str) -> str:
    """Typed text as Markdown that reads as it was written."""
    return _LITERAL.sub(lambda match: "\\" + match[0], text)


@dataclass(frozen=True, slots=True)
class Context:
    """What the text of a channel refers to, as this import knows it."""

    # A matched person as ``[[user:<id>]]``; anybody else by name.
    people: Mapping[str, str]
    # ``[[channel:<id>]]`` of an imported channel; the name of a public one that is not.
    channels: Mapping[str, str]
    # The address in Syna of a message (channel, time), when it is imported.
    link: Callable[[str, int | None], str | None]


def to_markdown(text: str, context: Context) -> str:
    # Finished pieces are set aside, so that no later rule reads them again.
    kept: list[str] = []

    def keep(piece: str) -> str:
        kept.append(piece)
        return f"\ue000{len(kept) - 1}\ue001"

    def code(match: re.Match[str]) -> str:
        block, inline = match[1], match[2]
        if inline is not None:
            return keep(f"`{_plain(inline)}`")
        body = _plain(block).strip("\n")
        return keep(f"\n```\n{body}\n```\n")

    def _plain(source: str) -> str:
        """Inside code nothing is formatted: a link is its address."""
        return _unescape(_SPECIAL.sub(lambda m: m[1].partition("|")[0], source))

    text = text.replace("\ue000", "").replace("\ue001", "")
    text = _CODE.sub(code, text)
    text = _SPECIAL.sub(lambda match: keep(_special(match[1], context)), text)
    text = _SHORTCODE.sub(lambda match: _shortcode(match, keep), text)
    text = _LIST.sub(lambda match: match[1] + keep("- "), text)
    # Formatting marks become markers first: what is left of them was typed.
    for rule, mark in ((_BOLD, "**"), (_ITALIC, "*"), (_STRIKE, "~~")):
        text = rule.sub(lambda m, mark=mark: f"{keep(mark)}{m[1]}{keep(mark)}", text)
    quoted = re.sub(r"(?m)^&gt;(?:&gt;&gt;)?[ ]?", lambda _: keep("> "), text)
    escaped = _LINE_START.sub(r"\1\\\2", literal(_unescape(quoted)))
    restored = re.sub("\ue000(\\d+)\ue001", lambda match: kept[int(match[1])], escaped)
    return re.sub(r"\n{3,}", "\n\n", restored).strip()


def _shortcode(match: re.Match[str], keep: Callable[[str], str]) -> str:
    found = emoji_of(match[1], match[2])
    return keep(found)


def _special(inner: str, context: Context) -> str:
    target, _, label = inner.partition("|")
    label = _unescape(label).strip()
    if target.startswith("@"):
        return context.people.get(target[1:]) or literal(f"@{label.lstrip('@') or 'someone'}")
    if target.startswith("#"):
        return context.channels.get(target[1:]) or "#…"
    if target.startswith("!"):
        # <!here>, <!subteam^S1|@team>, <!date^...|yesterday>: as text, they call nobody.
        name = target[1:].partition("^")[0]
        return literal(label or f"@{name}")
    url = _unescape(target).strip()
    if match := _ARCHIVE.fullmatch(url):
        at = int(match[2].ljust(16, "0")) if match[2] else None
        url = context.link(match[1].upper(), at) or url
    elif not re.match(r"(?i)https?://|mailto:|tel:", url):
        return literal(label or url)
    url = url.replace("<", "%3C").replace(">", "%3E").replace(" ", "%20")
    if not label or label == url or f"mailto:{label}" == url:
        return url if url.startswith(("http", "/")) else literal(url.partition(":")[2])
    return f"[{literal(label)}](<{url}>)"
