"""Text extraction in a separate process, with a time limit and memory and CPU limits.

Parsing a document is the riskiest work done on untrusted bytes: a small file
can unfold into a lot of work. :func:`extract_isolated` runs
:func:`syna.files.extract.extract_text` in a child Python process that reads
the file on its standard input and writes the outcome as JSON. The parent
kills the child after the time limit; the child limits its own CPU time and,
where the system enforces it (Linux), its address space. A file that goes
over a limit ends as ``too_large`` (or ``failed`` when the child dies another
way), never as an error of the job.
"""

import asyncio
import contextlib
import dataclasses
import json
import math
import resource
import signal
import sys

from syna.files.extract import Extraction, ExtractionState, FileType, extract_text

TOO_SLOW = "Extracting the text took too long: the file is too complex"
_DAMAGED = "The file could not be read: it may be damaged"


async def extract_isolated(
    data: bytes,
    *,
    file_name: str,
    file_type: FileType,
    max_bytes: int,
    max_pages: int,
    max_chars: int,
    timeout_seconds: float,
    memory_bytes: int,
) -> Extraction:
    """:func:`extract_text` in a child process; ``file_type`` is reported if the child dies."""
    limits = {
        "file_name": file_name,
        "max_bytes": max_bytes,
        "max_pages": max_pages,
        "max_chars": max_chars,
        "cpu_seconds": math.ceil(timeout_seconds) + 1,
        "memory_bytes": memory_bytes,
    }
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-m",
        __name__,
        json.dumps(limits),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(data), timeout_seconds)
    except TimeoutError:
        return Extraction(ExtractionState.TOO_LARGE, file_type, detail=TOO_SLOW)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode in (-signal.SIGXCPU, -signal.SIGKILL):
        return Extraction(ExtractionState.TOO_LARGE, file_type, detail=TOO_SLOW)
    try:
        fields = json.loads(output)
        return Extraction(
            **{
                **fields,
                "state": ExtractionState(fields["state"]),
                "file_type": FileType(fields["file_type"]),
            }
        )
    except (ValueError, TypeError, KeyError):
        return Extraction(ExtractionState.FAILED, file_type, detail=_DAMAGED)


def _limit(kind: int, soft: int, hard: int) -> None:
    # Not every system lets a process lower every limit (macOS: the address space).
    with contextlib.suppress(ValueError, OSError):
        resource.setrlimit(kind, (soft, hard))


def _main() -> None:
    limits = json.loads(sys.argv[1])
    _limit(resource.RLIMIT_CPU, limits["cpu_seconds"], limits["cpu_seconds"] + 1)
    _limit(resource.RLIMIT_AS, limits["memory_bytes"], limits["memory_bytes"])
    result = extract_text(
        sys.stdin.buffer.read(),
        file_name=limits["file_name"],
        max_bytes=limits["max_bytes"],
        max_pages=limits["max_pages"],
        max_chars=limits["max_chars"],
    )
    json.dump(dataclasses.asdict(result), sys.stdout)


if __name__ == "__main__":
    _main()
