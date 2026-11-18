r"""Splits the test files of a suite into shards that take about the same time.

The files of shard INDEX (1 to SHARDS), one per line, for the backend suite (paths
relative to backend/) or the end-to-end suite (paths relative to frontend/):

    python3 .github/scripts/test_shards.py split backend SHARDS INDEX
    python3 .github/scripts/test_shards.py split e2e SHARDS INDEX

The durations come from .github/<suite>-test-durations.json (seconds per file).
A file missing from it counts as the median file, so a new test file always runs
in some shard. To refresh them from the reports of a full run (one report, or the
reports of every shard): the JUnit XML of pytest for the backend, the JSON report
of Playwright for the end-to-end suite:

    python3 .github/scripts/test_shards.py record backend REPORT.xml... \
        > .github/backend-test-durations.json
    python3 .github/scripts/test_shards.py record e2e REPORT.json... \
        > .github/e2e-test-durations.json
"""

import json
import statistics
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Suite: the folder its paths are relative to, and the pattern of its test files.
SUITES = {
    "backend": (ROOT / "backend", "tests/**/test_*.py"),
    "e2e": (ROOT / "frontend", "e2e/**/*.spec.ts"),
}


def durations_file(suite: str) -> Path:
    return ROOT / ".github" / f"{suite}-test-durations.json"


def test_files(suite: str) -> list[str]:
    folder, pattern = SUITES[suite]
    return sorted(path.relative_to(folder).as_posix() for path in folder.glob(pattern))


def split(suite: str, shards: int, index: int) -> None:
    known: dict[str, float] = json.loads(durations_file(suite).read_text())
    default = statistics.median(known.values()) if known else 1.0
    cost = {name: known.get(name, default) for name in test_files(suite)}
    loads = [0.0] * shards
    groups: list[list[str]] = [[] for _ in range(shards)]
    # Longest first, each onto the shard with the least work so far.
    for name in sorted(cost, key=lambda name: (-cost[name], name)):
        lightest = loads.index(min(loads))
        loads[lightest] += cost[name]
        groups[lightest].append(name)
    print("\n".join(sorted(groups[index - 1])))
    print(
        f"{suite} shard {index}/{shards}: {len(groups[index - 1])} files, "
        f"{loads[index - 1]:.0f} s recorded (shards: {', '.join(f'{x:.0f}' for x in loads)})",
        file=sys.stderr,
    )


def record_backend(reports: list[str]) -> dict[str, float]:
    folder = SUITES["backend"][0]
    totals: dict[str, float] = {}
    for report in reports:
        for case in ElementTree.parse(report).iter("testcase"):
            # classname is tests.test_pages or tests.test_pages.TestClass.
            parts = (case.get("classname") or "").split(".")
            for end in range(len(parts), 0, -1):
                name = "/".join(parts[:end]) + ".py"
                if (folder / name).is_file():
                    totals[name] = totals.get(name, 0.0) + float(case.get("time") or 0)
                    break
    return totals


def record_e2e(reports: list[str]) -> dict[str, float]:
    totals: dict[str, float] = {}

    def visit(suite: dict, file: str) -> None:
        for spec in suite.get("specs", []):
            for test in spec.get("tests", []):
                for result in test.get("results", []):
                    totals[file] = totals.get(file, 0.0) + result.get("duration", 0) / 1000
        for child in suite.get("suites", []):
            visit(child, file)

    for report in reports:
        # Files are relative to the test directory, frontend/e2e.
        for suite in json.loads(Path(report).read_text())["suites"]:
            visit(suite, f"e2e/{suite['file']}")
    return totals


def record(suite: str, reports: list[str]) -> None:
    totals = record_backend(reports) if suite == "backend" else record_e2e(reports)
    json.dump({name: round(totals[name], 1) for name in sorted(totals)}, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["split", suite, shards, index] if suite in SUITES and 1 <= int(index) <= int(shards):
            split(suite, int(shards), int(index))
        case ["record", suite, *reports] if suite in SUITES and reports:
            record(suite, reports)
        case _:
            sys.exit(__doc__)
