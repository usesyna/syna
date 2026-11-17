"""Readable plain text from email bodies: HTML conversion and conservative reply trimming.

Trimming only removes what is unambiguous: the quoted history below an attribution line
("On ... wrote:"), a trailing block of "> " lines, an Outlook header block of a forwarded
or replied message, and the signature after the standard "-- " line. When trimming would
leave nothing, the original text is kept.
"""

import re
from html.parser import HTMLParser

_SKIPPED_TAGS = {"script", "style", "head", "title", "template"}
_SKIPPED_CLASSES = {"gmail_quote", "gmail_signature", "gmail_quote_container"}
_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
    "track", "wbr",
}  # fmt: skip
_BLOCK_TAGS = {
    "address", "article", "blockquote", "div", "dl", "dt", "dd", "footer", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "li", "ol", "p", "pre", "section", "table", "tr", "ul",
}  # fmt: skip

_ATTRIBUTION = re.compile(
    r"^(on|il|le|am|el) .{4,300}(wrote|ha scritto|a écrit|schrieb|escribió):$", re.I
)
_OUTLOOK_SEPARATORS = ("-----Original Message-----", "-----Messaggio originale-----")


class _TextExtractor(HTMLParser):
    def __init__(self, *, trim: bool) -> None:
        super().__init__(convert_charrefs=True)
        self.trim = trim
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skipping:
            if tag not in _VOID_TAGS:
                self._skipping += 1
            return
        classes = set((dict(attrs).get("class") or "").split())
        if tag in _SKIPPED_TAGS or (self.trim and classes & _SKIPPED_CLASSES):
            if tag not in _VOID_TAGS:
                self._skipping = 1
            return
        if tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "hr":
            self.parts.append("\n\n")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n\n" if tag in {"p", "table", "blockquote"} else "\n")

    def handle_endtag(self, tag: str) -> None:
        if self._skipping:
            if tag not in _VOID_TAGS:
                self._skipping -= 1
            return
        # A list item or a table row ends where the next one starts.
        if tag in _BLOCK_TAGS and tag not in {"li", "tr"}:
            self.parts.append("\n\n" if tag in {"p", "table", "blockquote"} else "\n")
        elif tag in {"td", "th"}:
            self.parts.append("\t")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def html_to_text(html: str, *, trim: bool = True) -> str:
    """The visible text of an HTML body, with paragraphs and list items kept apart."""
    parser = _TextExtractor(trim=trim)
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts).replace("\xa0", " ")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if trim and not text:
        return html_to_text(html, trim=False)
    return text


def trim_reply(text: str) -> str:
    """The new part of a plain text reply, without the quoted history and the signature."""
    lines = text.replace("\r\n", "\n").split("\n")
    cut = len(lines)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if line == "-- ":
            cut = index
            break
        if stripped in _OUTLOOK_SEPARATORS:
            cut = index
            break
        if stripped.startswith("From:") and _next_line(lines, index).startswith(("Sent:", "Date:")):
            cut = index
            break
        joined = f"{stripped} {_next_line(lines, index)}"
        if _ATTRIBUTION.match(stripped) and _quote_follows(lines, index + 1):
            cut = index
            break
        if (
            not stripped.endswith(":")
            and _ATTRIBUTION.match(joined)
            and _quote_follows(lines, index + 2)
        ):
            cut = index
            break
    kept = lines[:cut]
    # A trailing block of quoted lines without attribution.
    end = len(kept)
    while end and (kept[end - 1].startswith(">") or not kept[end - 1].strip()):
        end -= 1
    if any(line.startswith(">") for line in kept[end:]):
        kept = kept[:end]
    trimmed = "\n".join(kept).strip()
    return trimmed or text.strip()


def _next_line(lines: list[str], index: int) -> str:
    return lines[index + 1].strip() if index + 1 < len(lines) else ""


def _quote_follows(lines: list[str], start: int) -> bool:
    """Whether the first non-empty line from ``start`` is quoted (or nothing follows)."""
    for line in lines[start:]:
        if line.strip():
            return line.lstrip().startswith(">")
    return True
