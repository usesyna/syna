"""Text extraction in a separate process, with a time limit and memory and CPU limits.

Parsing a document is the riskiest work done on untrusted bytes: a small file
can unfold into a lot of work. :func:`extract_isolated` runs
:func:`syna.files.extract.extract_text` in a child Python process that reads
the file on its standard input and writes the outcome as JSON. The parent
kills the child after the time limit. The child limits its own CPU time and,
where the system enforces it (Linux), its address space; the parent also
watches the child's resident memory (``/proc`` on Linux, ``ps`` elsewhere,
such as macOS) and kills it past the limit. A file that goes over a limit
ends as ``too_large`` (or ``failed`` when the child dies another way), never
as an error of the job.

The child inherits as little as is cheap to withhold: an environment with
nothing but a ``PATH`` (no setting or secret of the parent), a temporary
working directory removed afterwards, and no open file but its standard
streams. It makes no network connection, but nothing in the operating system
prevents one: it is not a sandbox.
"""

import asyncio
import contextlib
import dataclasses
import json
import math
import os
import resource
import signal
import sys
import tempfile

from syna.files.extract import Extraction, ExtractionState, FileType, extract_text

TOO_SLOW = "Extracting the text took too long: the file is too complex"
TOO_MUCH_MEMORY = "Extracting the text needs too much memory: the file is too complex"
_DAMAGED = "The file could not be read: it may be damaged"
# How often the parent measures the memory of the child.
MEMORY_CHECK_SECONDS = 0.05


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
    return await run_child(
        [sys.executable, "-I", "-m", __name__, json.dumps(limits)],
        data,
        file_type=file_type,
        timeout_seconds=timeout_seconds,
        memory_bytes=memory_bytes,
    )


async def run_child(
    command: list[str],
    data: bytes,
    *,
    file_type: FileType,
    timeout_seconds: float,
    memory_bytes: int,
) -> Extraction:
    """Run ``command`` on ``data`` within the limits; it prints an :class:`Extraction` as JSON."""
    with tempfile.TemporaryDirectory(prefix="syna-extract-") as directory:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            cwd=directory,
            env={"PATH": os.defpath},
            close_fds=True,
        )
        talking = asyncio.ensure_future(process.communicate(data))
        watching = asyncio.ensure_future(exceeds(process.pid, memory_bytes))
        try:
            done, _ = await asyncio.wait(
                {talking, watching}, timeout=timeout_seconds, return_when=asyncio.FIRST_COMPLETED
            )
            if watching in done:
                return Extraction(ExtractionState.TOO_LARGE, file_type, detail=TOO_MUCH_MEMORY)
            if talking not in done:
                return Extraction(ExtractionState.TOO_LARGE, file_type, detail=TOO_SLOW)
            output, _ = talking.result()
        finally:
            if process.returncode is None:
                process.kill()
            for task in (talking, watching):
                task.cancel()
            await asyncio.gather(talking, watching, return_exceptions=True)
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
                "scans": tuple(fields.get("scans", ())),
                "pages": tuple(fields.get("pages", ())),
            }
        )
    except (ValueError, TypeError, KeyError):
        return Extraction(ExtractionState.FAILED, file_type, detail=_DAMAGED)


async def exceeds(pid: int, limit: int) -> None:
    """Return once the resident memory of process ``pid`` is over ``limit`` bytes."""
    while True:
        resident = await _resident_bytes(pid)
        if resident is not None and resident > limit:
            return
        await asyncio.sleep(MEMORY_CHECK_SECONDS)


async def _resident_bytes(pid: int) -> int | None:
    """The resident memory of a process, None when it cannot be read (it has ended)."""
    if sys.platform.startswith("linux"):
        try:
            with open(f"/proc/{pid}/statm") as statm:  # noqa: ASYNC230 - a file in memory
                pages = int(statm.read().split()[1])
        except (OSError, ValueError, IndexError):
            return None
        return pages * os.sysconf("SC_PAGE_SIZE")
    ps = await asyncio.create_subprocess_exec(
        "ps",
        "-o",
        "rss=",
        "-p",
        str(pid),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await ps.communicate()
    finally:
        if ps.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                ps.kill()
    try:
        return int(output) * 1024
    except ValueError:
        return None


def limit(kind: int, soft: int, hard: int) -> None:
    # Not every system lets a process lower every limit (macOS: the address space,
    # which the parent then enforces by watching the resident memory).
    with contextlib.suppress(ValueError, OSError):
        resource.setrlimit(kind, (soft, hard))


def _main() -> None:
    limits = json.loads(sys.argv[1])
    limit(resource.RLIMIT_CPU, limits["cpu_seconds"], limits["cpu_seconds"] + 1)
    limit(resource.RLIMIT_AS, limits["memory_bytes"], limits["memory_bytes"])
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
