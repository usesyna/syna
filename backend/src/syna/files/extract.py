"""Recognizing a file by its content and extracting its text.

Pages that hold no text (a scan, a photo) are listed: :mod:`syna.files.scan` reads them.

Pure functions without I/O: the extraction job reads the blob and calls
:func:`extract_text` in a separate process with limits (``syna.files.isolation``).
The type comes from the bytes (PDF and ZIP signatures, images, text), the
name only tells apart flavors of text (Markdown, CSV, HTML). Every extractor
stops once it has the text it may keep. The text that comes out is untrusted
content.
"""

import csv
import enum
import io
import re
import struct
import zipfile
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import IO

import docx
from docx.table import Table
from PIL import Image
from pypdf import PageObject, PdfReader

CSV_MAX_ROWS = 10_000
# Guards for the ZIP container of a Word file.
DOCX_MAX_ENTRIES = 5_000
DOCX_MAX_UNPACKED_BYTES = 200 * 2**20
DOCX_MAX_RATIO = 200
# The XML parts of a Word file, parsed in memory as a whole.
DOCX_MAX_XML_BYTES = 50 * 2**20
# The list of parts of a Word file may take this many bytes per part allowed, on average.
_DOCX_RECORD_MAX_BYTES = 1024
# Larger images are not opened: a small file can declare a huge one.
IMAGE_MAX_PIXELS = 100_000_000
# A page with an image and less text than this (a stamp, a page number) is a scan too.
SCAN_MAX_CHARS = 30
# What draws a page left blank, at most.
BLANK_MAX_BYTES = 200
# Plain text is decoded from at most this many bytes per character kept.
_BYTES_PER_CHAR = 4
_HTML_CHUNK = 64 * 1024

_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
)
IMAGE_FORMATS = ("PNG", "JPEG", "GIF", "WEBP", "TIFF")
_HTML_START = re.compile(rb"^\s*(<!doctype\s+html|<html[\s>])", re.IGNORECASE)
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


NO_TEXT_SCAN = "No text found: the file is a scan or a photo"


class FileType(enum.StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    MARKDOWN = "markdown"
    HTML = "html"
    CSV = "csv"
    TEXT = "text"
    IMAGE = "image"
    ARCHIVE = "archive"
    OTHER = "other"


class ExtractionState(enum.StrEnum):
    QUEUED = "queued"
    # The written text is stored; the scanned pages are being read (``syna.files.scan``).
    SCANNING = "scanning"
    DONE = "done"
    # A document without text: a scanned PDF, an empty file.
    NO_TEXT = "no_text"
    UNSUPPORTED = "unsupported"
    TOO_LARGE = "too_large"
    FAILED = "failed"


CONTENT_TYPES = {
    FileType.PDF: "application/pdf",
    FileType.DOCX: DOCX_TYPE,
    FileType.MARKDOWN: "text/markdown",
    FileType.HTML: "text/html",
    FileType.CSV: "text/csv",
    FileType.TEXT: "text/plain",
    FileType.ARCHIVE: "application/zip",
}


@dataclass(frozen=True, slots=True)
class Extraction:
    state: ExtractionState
    file_type: FileType
    text: str = ""
    # "markdown" for Markdown files, "text" otherwise.
    body_format: str = "text"
    # Why there is no text, in plain language.
    detail: str | None = None
    page_count: int | None = None
    truncated: bool = False
    # The pages without text, from 0, and the text of every page: only when there are any.
    scans: tuple[int, ...] = ()
    pages: tuple[str, ...] = ()


# --- Recognizing ------------------------------------------------------------


def _extension(file_name: str) -> str:
    return file_name.rpartition(".")[2].lower() if "." in file_name else ""


def _looks_like_text(head: bytes) -> bool:
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True
    if b"\x00" in head:
        return False
    controls = sum(1 for byte in head if byte < 9 or 13 < byte < 32)
    return controls <= len(head) // 100


def detect(data: bytes, file_name: str = "") -> tuple[FileType, str]:
    """The type of a file and the content type to store, from its first bytes.

    ``data`` may be only the beginning of the file: a ZIP is then reported as
    an archive, or as Word when the name says so (checked again on extraction).
    """
    head = data[:8192]
    if b"%PDF-" in head[:1024]:
        return FileType.PDF, CONTENT_TYPES[FileType.PDF]
    if head.startswith(b"PK\x03\x04"):
        if _is_docx(data, file_name):
            return FileType.DOCX, DOCX_TYPE
        return FileType.ARCHIVE, CONTENT_TYPES[FileType.ARCHIVE]
    for signature, content_type in _IMAGE_SIGNATURES:
        if head.startswith(signature):
            return FileType.IMAGE, content_type
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return FileType.IMAGE, "image/webp"
    if not _looks_like_text(head):
        return FileType.OTHER, "application/octet-stream"
    extension = _extension(file_name)
    if extension in ("html", "htm", "xhtml") or _HTML_START.match(head.lstrip(b"\xef\xbb\xbf")):
        kind = FileType.HTML
    elif extension in ("md", "markdown", "mdown"):
        kind = FileType.MARKDOWN
    elif extension == "csv":
        kind = FileType.CSV
    else:
        kind = FileType.TEXT
    return kind, CONTENT_TYPES[kind]


def _docx_parts_fit(records: int, size: int) -> bool:
    return records <= DOCX_MAX_ENTRIES and size <= DOCX_MAX_ENTRIES * _DOCX_RECORD_MAX_BYTES


def _is_docx(data: bytes, file_name: str) -> bool:
    handle = io.BytesIO(data)
    directory = zip_directory(handle)
    if directory is None or not _docx_parts_fit(*directory):
        # Only the beginning of the file, or too many parts to look inside:
        # trust the name until extraction.
        return _extension(file_name) == "docx"
    try:
        with zipfile.ZipFile(handle) as archive:
            return "word/document.xml" in archive.namelist()
    except (zipfile.BadZipFile, OSError, EOFError):
        return _extension(file_name) == "docx"


_END = struct.Struct("<4s4H2LH")
_ZIP64_LOCATOR = struct.Struct("<4sLQL")
_ZIP64_END = struct.Struct("<4sQ2H2L4Q")


def zip_directory(source: IO[bytes]) -> tuple[int, int] | None:
    """How many records a ZIP file declares, and how many bytes its list of files takes.

    Read from the end record alone, before ``zipfile`` reads the whole list
    and makes an object for every record. None when there is no end record.
    The position of ``source`` is put back at the start.
    """
    source.seek(0, io.SEEK_END)
    end = source.tell()
    tail_size = min(end, _END.size + 0xFFFF)
    source.seek(end - tail_size)
    tail = source.read(tail_size)
    source.seek(0)
    at = tail.rfind(b"PK\x05\x06")
    if at < 0 or len(tail) - at < _END.size:
        return None
    *_, records, size, _, _ = _END.unpack_from(tail, at)
    # A ZIP64 locator right before the end record wins, as in ``zipfile``.
    locator = at - _ZIP64_LOCATOR.size
    start = locator - _ZIP64_END.size
    if locator >= 0 and tail[locator : locator + 4] == b"PK\x06\x07":
        if start < 0 or tail[start : start + 4] != b"PK\x06\x06":
            return None
        *_, records, size, _ = _ZIP64_END.unpack_from(tail, start)
    return records, size


def decode(data: bytes) -> str:
    """Text from bytes: UTF-8 (with or without BOM), UTF-16 with a BOM, else Windows-1252."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    return text.replace("\x00", "")


# --- Extractors -------------------------------------------------------------


class _Unreadable(Exception):
    """The file is of a supported type but cannot be read; the message says why."""


class _TooLarge(Exception):
    def __init__(self, detail: str, page_count: int | None = None) -> None:
        super().__init__(detail)
        self.page_count = page_count


class _Unsupported(Exception):
    """A container that is not a Word document."""


def _has_image(page: PageObject) -> bool:
    try:
        found = page["/Resources"]["/XObject"].get_object()
        return any(entry.get_object().get("/Subtype") == "/Image" for entry in found.values())
    except Exception:  # No resources, or damaged ones.
        return False


def _draws(page: PageObject) -> bool:
    """Whether a page without text or images draws something (text turned into shapes): a page
    left blank does not."""
    try:
        contents = page.get_contents()
        return contents is not None and len(contents.get_data()) > BLANK_MAX_BYTES
    except Exception:
        return False


def _pdf(data: bytes, max_pages: int, max_chars: int) -> tuple[list[str], list[int], int, bool]:
    """The text of each page read, the pages that hold none, the page count, and whether the
    text allowed was reached before the last page."""
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            # Many PDFs are encrypted with an empty password only to restrict printing.
            opened = reader.decrypt("")
        except Exception:
            opened = 0
        if not opened:
            raise _Unreadable("The PDF is protected by a password")
    count = len(reader.pages)
    if count > max_pages:
        raise _TooLarge(f"The PDF has {count} pages; the limit is {max_pages}", count)
    texts: list[str] = []
    scans: list[int] = []
    size = 0
    for number, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        texts.append(text)
        if text:
            size += len(text) + 2
        if len(text) < SCAN_MAX_CHARS and (_has_image(page) or (not text and _draws(page))):
            scans.append(number - 1)
        if size >= max_chars:
            return texts, scans, count, number < count
    return texts, scans, count, False


def _image(data: bytes, max_pages: int) -> int:
    """How many pages an image has: more than one only for a TIFF."""
    limit = f"The image is too large: the limit is {IMAGE_MAX_PIXELS // 10**6} million pixels"
    try:
        with Image.open(io.BytesIO(data), formats=IMAGE_FORMATS) as image:
            if image.width * image.height > IMAGE_MAX_PIXELS:
                raise _TooLarge(limit)
            count = image.n_frames if image.format == "TIFF" else 1
    except Image.DecompressionBombError:
        raise _TooLarge(limit) from None
    if count > max_pages:
        raise _TooLarge(f"The image has {count} pages; the limit is {max_pages}", count)
    return count


def join_pages(pages: Iterable[str]) -> str:
    return "\n\n".join(text for text in pages if text)


def _check_zip(data: bytes) -> None:
    """Refuse ZIP containers that would unpack into something huge."""
    handle = io.BytesIO(data)
    directory = zip_directory(handle)
    if directory is None:
        raise zipfile.BadZipFile
    if not _docx_parts_fit(*directory):
        raise _Unreadable("The Word file contains too many parts")
    with zipfile.ZipFile(handle) as archive:
        entries = archive.infolist()
        if len(entries) > DOCX_MAX_ENTRIES:
            raise _Unreadable("The Word file contains too many parts")
        if sum(entry.file_size for entry in entries) > DOCX_MAX_UNPACKED_BYTES:
            raise _TooLarge("The Word file is too large once unpacked")
        markup = (entry for entry in entries if entry.filename.endswith((".xml", ".rels")))
        if sum(entry.file_size for entry in markup) > DOCX_MAX_XML_BYTES:
            raise _TooLarge("The Word file holds too much text to be read")
        for entry in entries:
            if entry.file_size > 2**20 and entry.file_size > DOCX_MAX_RATIO * max(
                entry.compress_size, 1
            ):
                raise _Unreadable("The Word file is compressed suspiciously: it was not opened")
        if "word/document.xml" not in archive.namelist():
            raise _Unsupported()


def _docx(data: bytes, max_chars: int) -> tuple[str, bool]:
    _check_zip(data)
    document = docx.Document(io.BytesIO(data))
    lines: list[str] = []
    size = 0
    for block in document.iter_inner_content():
        if size >= max_chars:
            return "\n".join(lines), True
        if isinstance(block, Table):
            for row in block.rows:
                cells = [cell.text.strip() for cell in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))
                    size += len(lines[-1]) + 1
                if size >= max_chars:
                    break
        elif block.text.strip():
            lines.append(block.text.strip())
            size += len(lines[-1]) + 1
    return "\n".join(lines), False


class _HtmlText(HTMLParser):
    CDATA_CONTENT_ELEMENTS = (
        *HTMLParser.CDATA_CONTENT_ELEMENTS,
        "title",
        "noscript",
        "iframe",
        "noembed",
        "noframes",
    )
    _SKIP = frozenset((*CDATA_CONTENT_ELEMENTS, "head", "template", "svg"))
    _HEAD_CONTENT = frozenset(
        {
            "base", "basefont", "bgsound", "link", "meta", "noframes",
            "noscript", "script", "style", "template", "title",
        }
    )  # fmt: skip
    _HIDDEN_STYLE = re.compile(
        r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\s*(?:!\s*important\s*)?(?=;|$)",
        re.IGNORECASE,
    )
    _STYLE_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
    _VOID = frozenset(
        {
            "area",
            "base",
            "basefont",
            "bgsound",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }
    )
    _BLOCKS = frozenset(
        {
            "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table",
            "section", "article", "header", "footer", "ul", "ol", "pre", "blockquote",
            "hr", "dt", "dd", "main", "nav", "aside", "figure", "figcaption",
        }
    )  # fmt: skip
    _CLOSES_P = (_BLOCKS - {"br"}) | {"address", "details", "dialog", "form", "hgroup", "menu"}
    _P_SCOPE = ("button", "table", "td", "th", "marquee", "object", "applet")
    _HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
    _CELLS = ("td", "th")
    _ROW_GROUPS = ("tbody", "thead", "tfoot")

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.stack: list[tuple[str, bool]] = []
        self.opened: dict[str, list[int]] = defaultdict(list)
        self.hidden = 0
        # Visible text collected so far, about.
        self.size = 0

    def _last(self, tag: str) -> int:
        positions = self.opened.get(tag)
        return positions[-1] if positions else -1

    def _close(self, position: int) -> None:
        while len(self.stack) > position:
            tag, hidden = self.stack.pop()
            self.opened[tag].pop()
            self.hidden -= hidden
            if not hidden and not self.hidden and tag in self._BLOCKS:
                self.parts.append("\n")

    def _close_implied(self, tags: tuple[str, ...], boundaries: tuple[str, ...] = ()) -> None:
        position = max(map(self._last, tags))
        if position > max(map(self._last, ("template", *boundaries))):
            self._close(position)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.stack and self.stack[-1][0] == "head" and tag not in self._HEAD_CONTENT:
            self._close(len(self.stack) - 1)
        if tag in self._CLOSES_P:
            self._close_implied(("p",), self._P_SCOPE)
        if tag == "li":
            self._close_implied(("li",), ("ul", "ol", "menu"))
        elif tag in ("dt", "dd"):
            self._close_implied(("dt", "dd"), ("dl",))
        elif tag in self._HEADINGS:
            self._close_implied(self._HEADINGS)
        elif tag in self._CELLS:
            self._close_implied(self._CELLS, ("table", "tr"))
        elif tag == "tr":
            self._close_implied(("tr",), ("table", *self._ROW_GROUPS))
        elif tag in self._ROW_GROUPS:
            self._close_implied(self._ROW_GROUPS, ("table",))
        elif tag in ("option", "optgroup"):
            self._close_implied(("option",), ("select", "datalist"))
            if tag == "optgroup":
                self._close_implied(("optgroup",), ("select",))

        attributes = dict(reversed(attrs))  # The first occurrence wins in HTML.
        hidden = (
            tag in self._SKIP
            or "hidden" in attributes
            or (attributes.get("aria-hidden") or "").strip().lower() == "true"
            or self._HIDDEN_STYLE.search(self._STYLE_COMMENT.sub("", attributes.get("style") or ""))
            is not None
        )
        if tag not in self._VOID:
            self.opened[tag].append(len(self.stack))
            self.stack.append((tag, hidden))
            self.hidden += hidden
        if self.hidden or hidden:
            return
        if tag in self._BLOCKS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if self._last("svg") >= 0 or self._last("math") >= 0:
            self.handle_endtag(tag)
        elif tag in self.CDATA_CONTENT_ELEMENTS:
            self.set_cdata_mode(tag)
        elif tag in getattr(self, "RCDATA_CONTENT_ELEMENTS", ()):
            self.set_cdata_mode(tag, escapable=True)

    def handle_endtag(self, tag: str) -> None:
        position = self._last(tag)
        if position >= 0 and position >= self._last("template"):
            self._close(position)

    def handle_data(self, data: str) -> None:
        if self.stack and self.stack[-1][0] == "head" and data.strip("\t\n\f\r "):
            self._close(len(self.stack) - 1)
        if not self.hidden:
            self.parts.append(data)
            self.size += len(data.strip())


def _html(html: str, max_chars: int | None) -> tuple[str, bool]:
    parser = _HtmlText()
    stopped = False
    for start in range(0, len(html), _HTML_CHUNK):
        parser.feed(html[start : start + _HTML_CHUNK])
        if max_chars is not None and parser.size >= max_chars:
            stopped = start + _HTML_CHUNK < len(html)
            break
    else:
        parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line), stopped


def html_to_text(html: str, max_chars: int | None = None) -> str:
    """The visible text of an HTML document, one line per block.

    With ``max_chars``, the document is read only until that much text is found.
    """
    return _html(html, max_chars)[0]


def _head(data: bytes, max_chars: int) -> bytes:
    """The beginning of a text file that holds at least ``max_chars`` characters."""
    limit = _BYTES_PER_CHAR * (max_chars + 1)
    if len(data) <= limit:
        return data
    cut = limit
    # Never split a UTF-8 character: back off to its first byte.
    while cut > limit - _BYTES_PER_CHAR and data[cut] & 0xC0 == 0x80:
        cut -= 1
    return data[:cut]


def _csv(text: str, max_chars: int) -> tuple[str, bool]:
    lines = []
    size = 0
    try:
        for number, row in enumerate(csv.reader(io.StringIO(text))):
            if number >= CSV_MAX_ROWS or size >= max_chars:
                return "\n".join(lines), True
            lines.append(" | ".join(cell.strip() for cell in row))
            size += len(lines[-1]) + 1
    except csv.Error:
        # Not well-formed: keep the text as it is.
        return text, False
    return "\n".join(lines), False


def extract_text(
    data: bytes,
    *,
    file_name: str = "",
    max_bytes: int,
    max_pages: int,
    max_chars: int,
) -> Extraction:
    """Recognize a file by its content and extract its text.

    Never raises for a bad file: the outcome says what happened in plain
    language. The text is cut at ``max_chars`` (``truncated``).
    """
    file_type, _ = detect(data, file_name)
    if file_type in (FileType.ARCHIVE, FileType.OTHER):
        return Extraction(
            ExtractionState.UNSUPPORTED,
            file_type,
            detail="Text cannot be extracted from this type of file",
        )
    if len(data) > max_bytes:
        return Extraction(
            ExtractionState.TOO_LARGE,
            file_type,
            detail=f"Text is extracted from files up to {max_bytes // 2**20} MB",
        )
    page_count = None
    body_format = "text"
    truncated = False
    pages: list[str] = []
    scans: list[int] = []
    try:
        if file_type is FileType.PDF:
            pages, scans, page_count, truncated = _pdf(data, max_pages, max_chars)
            text = join_pages(pages)
        elif file_type is FileType.IMAGE:
            count = _image(data, max_pages)
            page_count = count if count > 1 else None
            text, scans, pages = "", list(range(count)), [""] * count
        elif file_type is FileType.DOCX:
            text, truncated = _docx(data, max_chars)
        elif file_type is FileType.HTML:
            text, truncated = _html(decode(data), max_chars)
        else:
            head = _head(data, max_chars)
            truncated = len(head) < len(data)
            if file_type is FileType.CSV:
                text, cut = _csv(decode(head), max_chars)
                truncated = truncated or cut
            else:
                text = decode(head)
                if file_type is FileType.MARKDOWN:
                    body_format = "markdown"
    except _Unsupported:
        return Extraction(
            ExtractionState.UNSUPPORTED,
            FileType.ARCHIVE,
            detail="Text cannot be extracted from this type of file",
        )
    except _TooLarge as exc:
        return Extraction(
            ExtractionState.TOO_LARGE, file_type, detail=str(exc), page_count=exc.page_count
        )
    except _Unreadable as exc:
        return Extraction(ExtractionState.FAILED, file_type, detail=str(exc))
    except RecursionError:
        return Extraction(
            ExtractionState.FAILED, file_type, detail="The file is nested too deeply to be read"
        )
    except MemoryError:
        return Extraction(
            ExtractionState.TOO_LARGE,
            file_type,
            detail="Extracting the text needs too much memory: the file is too complex",
        )
    except Exception:
        # Parsers raise many kinds of errors on damaged files; none is worth more detail.
        return Extraction(
            ExtractionState.FAILED,
            file_type,
            detail="The file could not be read: it may be damaged",
        )
    text = text.replace("\x00", "").strip()
    if len(text) > max_chars:
        text, truncated = text[:max_chars], True
    found = {"scans": tuple(scans), "pages": tuple(pages)} if scans else {}
    if not text:
        detail = NO_TEXT_SCAN if scans else "No text found in the file"
        return Extraction(
            ExtractionState.NO_TEXT, file_type, detail=detail, page_count=page_count, **found
        )
    return Extraction(
        ExtractionState.DONE,
        file_type,
        text=text,
        body_format=body_format,
        page_count=page_count,
        truncated=truncated,
        **found,
    )
