"""Reading scanned pages and photos of documents with Tesseract, on this server.

:func:`read_scan` runs this module in a child process, like :mod:`syna.files.isolation` and
with the same care: no secret in its environment, limits of memory and time, the whole group
of processes killed at the end. The child draws one page at a time (PDFium, Pillow), cleans it
(paper, shadows, noise, tilt) and passes it to ``tesseract``; it writes one line of JSON per
page. A page that takes too long or needs too much memory is given up alone: the child starts
again from the next one, a few times at most.

The child is the last in line for the processor, and Tesseract uses one core: the ``lock`` of
the job (``syna.files.tasks``) keeps one file at a time on the whole server.

Without Tesseract, or without its Italian and English, :func:`languages` is empty and files
say that they were not read.
"""

import asyncio
import contextlib
import io
import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import pairwise

from PIL import Image, ImageChops, ImageFilter, ImageMath, ImageOps, ImageStat

from syna.files.extract import IMAGE_FORMATS, IMAGE_MAX_PIXELS, FileType
from syna.files.isolation import exceeds, limit

LANGUAGES = ("ita", "eng")
#: Pages are drawn at 300 dots per inch, and never larger than this: an A4 page is 8.7 million.
DPI = 300
MAX_PIXELS = 12_000_000
#: Smaller images (a screenshot) are enlarged: letters a few pixels high are not recognized.
MIN_PIXELS = 2_000_000
#: Text of one page kept, in characters.
PAGE_MAX_CHARS = 100_000
#: Below this confidence, from 0 to 100, what was read is not text but the shapes of a picture.
MIN_CONFIDENCE = 60
#: Average difference between a pixel and its neighbours over which a page is grainy.
GRAINY = 5
#: The largest tilt looked for, in degrees, each way.
MAX_TILT = 10
#: A file that kills its reader this many times is not tried further.
MAX_CRASHES = 3
#: Starting the child and opening the file, on top of the time of a page.
START_SECONDS = 30

_found: str | None = None


@dataclass
class Scan:
    #: The text of each page read, "" when it holds none.
    texts: dict[int, str] = field(default_factory=dict)
    #: The pages that could not be read, or were not reached in time.
    unread: list[int] = field(default_factory=list)


async def languages() -> str:
    """The languages Tesseract can read here ("ita+eng"); empty when it is not installed."""
    global _found
    program = shutil.which("tesseract")
    if program is None:
        return ""
    if _found is None:
        listed = await asyncio.to_thread(
            subprocess.run, [program, "--list-langs"], capture_output=True, timeout=30, check=False
        )
        known = listed.stdout.decode(errors="replace").split()
        _found = "+".join(language for language in LANGUAGES if language in known)
    return _found


async def read_scan(
    data: bytes,
    pages: Sequence[int],
    *,
    file_type: FileType,
    page_seconds: float,
    total_seconds: float,
    memory_bytes: int,
) -> Scan:
    """The text of ``pages`` (from 0) of a PDF or an image. Never raises for a bad file."""
    done = Scan()
    program, known = shutil.which("tesseract"), await languages()
    left = list(pages)
    deadline = asyncio.get_running_loop().time() + total_seconds
    crashes = 0
    while program and known and left and crashes < MAX_CRASHES:
        settings = {
            "program": program,
            "languages": known,
            "pages": left,
            "pdf": file_type is FileType.PDF,
            "page_seconds": page_seconds,
            "memory_bytes": memory_bytes,
        }
        await _run_child(settings, data, done, left, page_seconds, deadline, memory_bytes)
        if not left or asyncio.get_running_loop().time() >= deadline:
            break
        # The child ended on the first page left: that one is given up.
        done.unread.append(left.pop(0))
        crashes += 1
    done.unread.extend(left)
    return done


async def _run_child(
    settings: dict,
    data: bytes,
    done: Scan,
    left: list[int],
    page_seconds: float,
    deadline: float,
    memory_bytes: int,
) -> None:
    """Take from ``left`` the pages one child reads, until it ends or has to be stopped."""
    loop = asyncio.get_running_loop()
    with tempfile.TemporaryDirectory(prefix="syna-scan-") as directory:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-m",
            __name__,
            json.dumps(settings),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            cwd=directory,
            env={"PATH": os.defpath, "OMP_THREAD_LIMIT": "1"},
            close_fds=True,
            # Its own group: Tesseract is stopped with it.
            start_new_session=True,
            limit=16 * PAGE_MAX_CHARS,
        )
        feeding = asyncio.ensure_future(_feed(process, data))
        watching = asyncio.ensure_future(exceeds(process.pid, memory_bytes))
        reading: asyncio.Future | None = None
        wait = START_SECONDS + page_seconds
        try:
            while left:
                reading = asyncio.ensure_future(process.stdout.readline())
                await asyncio.wait(
                    {reading, watching},
                    timeout=max(0, min(wait, deadline - loop.time())),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not reading.done():
                    return
                try:
                    page = json.loads(reading.result())
                    number, text = page["page"], page["text"]
                except (ValueError, KeyError, TypeError):
                    return  # The child died, or wrote something else.
                if number != left[0]:
                    return
                left.pop(0)
                if isinstance(text, str):
                    done.texts[number] = text
                else:
                    done.unread.append(number)
                # Its own limit on Tesseract, and some time to draw the page.
                wait = START_SECONDS + page_seconds
        finally:
            # Of a child that just ended, macOS says that it is not permitted.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            tasks = [task for task in (feeding, watching, reading) if task is not None]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await process.wait()


async def _feed(process: asyncio.subprocess.Process, data: bytes) -> None:
    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
        process.stdin.write(data)
        await process.stdin.drain()
        process.stdin.close()


# --- In the child -----------------------------------------------------------


def _pictures(data: bytes, pages: Iterable[int], *, pdf: bool) -> Iterator[Image.Image | None]:
    """Each page as a grey image; None for one that cannot be drawn."""
    if pdf:
        # Here: only the child loads PDFium.
        import pypdfium2

        document = pypdfium2.PdfDocument(data)
        for number in pages:
            try:
                page = document[number]
                width, height = page.get_size()
                largest = (MAX_PIXELS / max(width * height, 1)) ** 0.5
                picture = page.render(scale=min(DPI / 72, largest), grayscale=True).to_pil()
                page.close()
                yield picture.convert("L")
            except Exception:
                yield None
        return
    Image.MAX_IMAGE_PIXELS = IMAGE_MAX_PIXELS
    with Image.open(io.BytesIO(data), formats=IMAGE_FORMATS) as image:
        for number in pages:
            try:
                image.seek(number)
                if image.width * image.height > IMAGE_MAX_PIXELS:
                    yield None
                    continue
                if image.format == "JPEG":
                    # Decoded smaller right away: a large photo never takes its full size.
                    ratio = (MAX_PIXELS / (image.width * image.height)) ** 0.5
                    if ratio < 1:
                        image.draft("L", (int(image.width * ratio), int(image.height * ratio)))
                yield _grey(image)
            except Exception:
                yield None


def _grey(image: Image.Image) -> Image.Image:
    turned = ImageOps.exif_transpose(image)
    if turned.mode in ("RGBA", "LA", "PA") or "transparency" in turned.info:
        turned = turned.convert("RGBA")
        paper = Image.new("RGBA", turned.size, "white")
        turned = Image.alpha_composite(paper, turned)
    grey = turned.convert("L")
    size = grey.width * grey.height
    factor = 1.0
    if size > MAX_PIXELS:
        factor = (MAX_PIXELS / size) ** 0.5
    elif size < MIN_PIXELS:
        factor = min(2.0, (MAX_PIXELS / size) ** 0.5)
    if factor == 1:
        return grey
    sides = (max(1, int(grey.width * factor)), max(1, int(grey.height * factor)))
    return grey.resize(sides, Image.Resampling.LANCZOS)


def clean(page: Image.Image) -> Image.Image:
    """The page as a scanner would like it: no grain, even paper, straight lines."""
    grain = ImageChops.difference(page, page.filter(ImageFilter.MedianFilter(3)))
    if ImageStat.Stat(grain).mean[0] > GRAINY:
        page = page.filter(ImageFilter.GaussianBlur(1.5))
    # The paper is the brightest around each point: dividing by it takes shadows away.
    small = page.resize((max(1, page.width // 8), max(1, page.height // 8)), Image.Resampling.BOX)
    paper = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(12))
    paper = paper.resize(page.size, Image.Resampling.BILINEAR)
    page = ImageMath.lambda_eval(
        lambda of: of["convert"](of["min"](of["page"] * 255 / (of["paper"] + 1), 255), "L"),
        page=page,
        paper=paper,
    )
    tilt = _tilt(page)
    if abs(tilt) < 0.3:
        return page
    return page.rotate(tilt, Image.Resampling.BICUBIC, expand=True, fillcolor=255)


def _tilt(page: Image.Image) -> float:
    """The turn that makes lines of text straight, whether they run across or down the page:
    the one at which rows of text and white alternate most sharply."""
    small = page.copy()
    small.thumbnail((900, 900), Image.Resampling.BOX)
    small = ImageOps.invert(ImageOps.autocontrast(small))

    def sharpness(lines: Image.Image, angle: float) -> int:
        turned = lines.rotate(angle, Image.Resampling.BILINEAR, fillcolor=0)
        width, height = turned.size
        middle = turned.crop(
            (width // 10, height // 10, width - width // 10, height - height // 10)
        )
        rows = middle.resize((1, middle.height), Image.Resampling.BOX).tobytes()
        return sum((above - below) ** 2 for above, below in pairwise(rows))

    best = (-1, 0.0)
    for lines in (small, small.rotate(90, expand=True)):
        rough = max(range(-MAX_TILT, MAX_TILT + 1), key=lambda a: sharpness(lines, a))
        fine = max((rough + step / 4 for step in range(-3, 4)), key=lambda a: sharpness(lines, a))
        best = max(best, (sharpness(lines, fine), fine))
    return best[1]


def text_of(table: str) -> str:
    """The text in the table of words Tesseract writes, or "" when it only saw shapes."""
    lines: dict[tuple[str, ...], list[str]] = {}
    confidences = []
    for row in table.splitlines()[1:]:
        cells = row.split("\t")
        if len(cells) < 12 or not cells[11].strip():
            continue
        lines.setdefault(tuple(cells[2:5]), []).append(cells[11].strip())
        confidences.append(float(cells[10]))
    if not confidences or sorted(confidences)[len(confidences) // 2] < MIN_CONFIDENCE:
        return ""
    text = ""
    previous = None
    for place, words in lines.items():
        if previous is not None:
            # A blank line between paragraphs.
            text += "\n" if place[:2] == previous[:2] else "\n\n"
        text += " ".join(words)
        previous = place
    return text[:PAGE_MAX_CHARS]


def _recognize(page: Image.Image, settings: dict) -> str | None:
    picture = io.BytesIO()
    page.save(picture, "PNG", dpi=(DPI, DPI), compress_level=1)
    # --psm 1: finds the columns, and turns a page that lies on its side or upside down.
    command = [settings["program"], "-", "-", "-l", settings["languages"], "--psm", "1", "tsv"]
    read = subprocess.run(
        command,
        input=picture.getvalue(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=settings["page_seconds"],
        check=False,
    )
    return text_of(read.stdout.decode(errors="replace")) if read.returncode == 0 else None


def _main() -> None:
    settings = json.loads(sys.argv[1])
    with contextlib.suppress(OSError):
        os.nice(19)
    limit(resource.RLIMIT_AS, settings["memory_bytes"], settings["memory_bytes"])
    data = sys.stdin.buffer.read()
    pictures = _pictures(data, settings["pages"], pdf=settings["pdf"])
    for number, picture in zip(settings["pages"], pictures, strict=True):
        text = None
        if picture is not None:
            with contextlib.suppress(Exception):
                text = _recognize(clean(picture), settings)
        print(json.dumps({"page": number, "text": text}), flush=True)


if __name__ == "__main__":
    _main()
