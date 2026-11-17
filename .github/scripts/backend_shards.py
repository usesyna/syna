r"""Splits the backend test files into shards that take about the same time.

Every CI shard runs one pytest process on a database of its own. The files of
shard INDEX (1 to SHARDS), as paths relative to backend/:

    python3 .github/scripts/backend_shards.py split SHARDS INDEX

The durations come from .github/backend-test-durations.json (seconds per file).
A file missing from it counts as the median file, so a new test file always runs
in some shard. To refresh it from the JUnit reports of a full run (one report,
or the reports of every shard):

    python3 .github/scripts/backend_shards.py record REPORT.xml... \
        > .github/backend-test-durations.json
"""

import json
import statistics
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
DURATIONS = ROOT / ".github" / "backend-test-durations.json"


def test_files() -> list[str]:
    return sorted(
        path.relative_to(BACKEND).as_posix() for path in BACKEND.glob("tests/**/test_*.py")
    )


def split(shards: int, index: int) -> None:
    known: dict[str, float] = json.loads(DURATIONS.read_text())
    default = statistics.median(known.values()) if known else 1.0
    cost = {name: known.get(name, default) for name in test_files()}
    loads = [0.0] * shards
    groups: list[list[str]] = [[] for _ in range(shards)]
    # Longest first, each onto the shard with the least work so far.
    for name in sorted(cost, key=lambda name: (-cost[name], name)):
        lightest = loads.index(min(loads))
        loads[lightest] += cost[name]
        groups[lightest].append(name)
    print("\n".join(sorted(groups[index - 1])))
    print(
        f"shard {index}/{shards}: {len(groups[index - 1])} files, "
        f"{loads[index - 1]:.0f} s recorded (shards: {', '.join(f'{x:.0f}' for x in loads)})",
        file=sys.stderr,
    )


def record(reports: list[str]) -> None:
    totals: dict[str, float] = {}
    for report in reports:
        for case in ElementTree.parse(report).iter("testcase"):
            # classname is tests.test_pages or tests.test_pages.TestClass.
            parts = (case.get("classname") or "").split(".")
            for end in range(len(parts), 0, -1):
                name = "/".join(parts[:end]) + ".py"
                if (BACKEND / name).is_file():
                    totals[name] = totals.get(name, 0.0) + float(case.get("time") or 0)
                    break
    json.dump({name: round(totals[name], 1) for name in sorted(totals)}, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["split", shards, index] if 1 <= int(index) <= int(shards):
            split(int(shards), int(index))
        case ["record", *reports] if reports:
            record(reports)
        case _:
            sys.exit(__doc__)
