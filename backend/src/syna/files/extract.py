"""Recognizing a file by its content and extracting its text.

Pure functions without I/O: the extraction job reads the blob and calls
:func:`extract_text` in a thread. The type comes from the bytes (PDF and ZIP
signatures, images, text), the name only tells apart flavors of text
(Markdown, CSV, HTML). The text that comes out is untrusted content.
"""

import csv
import enum
import io
import re
import struct
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import IO

import docx
from docx.table import Table
from pypdf import PdfReader

CSV_MAX_ROWS = 10_000
# Guards for the ZIP container of a Word file.
DOCX_MAX_ENTRIES = 5_000
DOCX_MAX_UNPACKED_BYTES = 200 * 2**20
DOCX_MAX_RATIO = 200

_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)
_HTML_START = re.compile(rb"^\s*(<!doctype\s+html|<html[\s>])", re.IGNORECASE)
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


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


def _is_docx(data: bytes, file_name: str) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return "word/document.xml" in archive.namelist()
    except (zipfile.BadZipFile, OSError, EOFError):
        # Only the beginning of the file: trust the name until extraction.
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


def _pdf(data: bytes, max_pages: int) -> tuple[str, int]:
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
    texts = [(page.extract_text() or "").strip() for page in reader.pages]
    return "\n\n".join(text for text in texts if text), count


def _check_zip(data: bytes) -> None:
    """Refuse ZIP containers that would unpack into something huge."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > DOCX_MAX_ENTRIES:
            raise _Unreadable("The Word file contains too many parts")
        if sum(entry.file_size for entry in entries) > DOCX_MAX_UNPACKED_BYTES:
            raise _TooLarge("The Word file is too large once unpacked")
        for entry in entries:
            if entry.file_size > 2**20 and entry.file_size > DOCX_MAX_RATIO * max(
                entry.compress_size, 1
            ):
                raise _Unreadable("The Word file is compressed suspiciously: it was not opened")
        if "word/document.xml" not in archive.namelist():
            raise _Unsupported()


def _docx(data: bytes) -> str:
    _check_zip(data)
    document = docx.Document(io.BytesIO(data))
    lines = []
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                cells = [cell.text.strip() for cell in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))
        elif block.text.strip():
            lines.append(block.text.strip())
    return "\n".join(lines)


class _HtmlText(HTMLParser):
    _SKIP = frozenset({"script", "style", "head", "template", "noscript", "svg"})
    _BLOCKS = frozenset(
        {
            "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table",
            "section", "article", "header", "footer", "ul", "ol", "pre", "blockquote",
            "hr", "dt", "dd", "main", "nav", "aside", "figure", "figcaption",
        }
    )  # fmt: skip

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self._SKIP:
            self.skipping += 1
        elif tag in self._BLOCKS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    """The visible text of an HTML document, one line per block."""
    parser = _HtmlText()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


def _csv(text: str) -> tuple[str, bool]:
    lines = []
    try:
        for number, row in enumerate(csv.reader(io.StringIO(text))):
            if number >= CSV_MAX_ROWS:
                return "\n".join(lines), True
            lines.append(" | ".join(cell.strip() for cell in row))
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
    if file_type in (FileType.IMAGE, FileType.ARCHIVE, FileType.OTHER):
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
    try:
        if file_type is FileType.PDF:
            text, page_count = _pdf(data, max_pages)
        elif file_type is FileType.DOCX:
            text = _docx(data)
        elif file_type is FileType.HTML:
            text = html_to_text(decode(data))
        elif file_type is FileType.CSV:
            text, truncated = _csv(decode(data))
        else:
            text = decode(data)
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
    if not text:
        detail = (
            "No text found: the PDF may be a scan"
            if file_type is FileType.PDF
            else "No text found in the file"
        )
        return Extraction(ExtractionState.NO_TEXT, file_type, detail=detail, page_count=page_count)
    return Extraction(
        ExtractionState.DONE,
        file_type,
        text=text,
        body_format=body_format,
        page_count=page_count,
        truncated=truncated,
    )
