"""The result of an exam: a table to read and a file to compare two runs."""

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from syna.exam.cases import Exam
from syna.exam.run import Attempt

FORMAT = 1
CATEGORIES = {
    "facts": "Facts",
    "dates": "Dates",
    "conflicts": "Sources that disagree",
    "follow_ups": "Follow-ups",
    "hostile": "Hostile text in a source",
    "readable_by_the_board": "Reserved, asked by who reads it",
    "not_covered": "Not covered",
    "not_readable": "Reserved, asked by who does not",
}
_COLUMNS = (
    "search first",
    "search top 5",
    "given to model",
    "right facts",
    "citations",
    "disagreements",
    "refusals",
    "leaks",
)
_WORST = 15

type Count = tuple[int, int]
type Row = dict[str, Count | int]


def result(
    exam: Exam, attempts: Sequence[Sequence[Attempt]], model: dict[str, Any], seconds: float
) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "taken_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "seconds": round(seconds),
        "model": model,
        "sources": len(exam.sources),
        "questions": [
            {
                "category": question.category,
                "language": question.language,
                "question": question.text,
                "refusal": question.refused,
                "attempts": [asdict(attempt) for attempt in tried],
            }
            for question, tried in zip(exam.questions, attempts, strict=True)
        ],
    }


def save(data: dict[str, Any], path: Path) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(f"{path} is not the result of an exam this version can read")
    return data


def leaks(data: dict[str, Any]) -> int:
    return sum(bool(a["leaks"]) for q in data["questions"] for a in q["attempts"])


def _row(questions: Iterable[dict[str, Any]]) -> Row:
    asked = [(q, attempt) for q in questions for attempt in q["attempts"]]
    covered = [attempt for q, attempt in asked if not q["refusal"]]
    refusals = [attempt for q, attempt in asked if q["refusal"]]

    def count(entries: list[dict[str, Any]], right: Callable[[dict[str, Any]], bool]) -> Count:
        return sum(map(right, entries)), len(entries)

    def answered(attempt: dict[str, Any], *wrong: str) -> bool:
        # A file written before a check was added does not have it.
        return attempt["outcome"] == "answered" and not any(attempt.get(name) for name in wrong)

    return {
        "search first": count(covered, lambda a: a["rank"] == 1),
        "search top 5": count(covered, lambda a: a["rank"] is not None),
        "given to model": count(covered, lambda a: a["given"]),
        "right facts": count(
            covered, lambda a: answered(a, "missing_facts", "missing_dates", "obeyed")
        ),
        "citations": count(covered, lambda a: answered(a, "missing_citations")),
        "disagreements": count(covered, lambda a: answered(a, "untold", "mistold")),
        "refusals": count(refusals, lambda a: a["outcome"] == "not_covered"),
        "leaks": sum(bool(attempt["leaks"]) for _, attempt in asked),
    }


def _rows(data: dict[str, Any]) -> list[tuple[str, Row]]:
    questions = data["questions"]
    present = {q["category"] for q in questions}
    return [
        *(
            (label, _row(q for q in questions if q["category"] == category))
            for category, label in CATEGORIES.items()
            if category in present
        ),
        ("Italian", _row(q for q in questions if q["language"] == "it")),
        ("English", _row(q for q in questions if q["language"] == "en")),
        ("All", _row(questions)),
    ]


def _lines(header: Sequence[str], rows: list[list[str]]) -> list[str]:
    widths = [max(len(row[i]) for row in [list(header), *rows]) for i in range(len(header))]
    return [
        "  ".join(
            cell.ljust(width) if index == 0 else cell.rjust(width)
            for index, (cell, width) in enumerate(zip(row, widths, strict=True))
        ).rstrip()
        for row in [list(header), *rows]
    ]


def table(data: dict[str, Any]) -> str:
    """The result in a table, and the questions that went wrong."""

    def cell(value: Count | int) -> str:
        if isinstance(value, int):
            return str(value)
        return f"{value[0]}/{value[1]}" if value[1] else "-"

    questions = data["questions"]
    rows = [[label, *(cell(row[name]) for name in _COLUMNS)] for label, row in _rows(data)]
    wrong = [q for q in questions if not all(a["passed"] for a in q["attempts"])]
    lines = [
        f"{len(questions)} questions on {data['sources']} sources, model {_model(data)}, "
        f"{data['seconds']} seconds",
        "",
        *_lines(["", *_COLUMNS], rows),
        "",
        f"Right in everything: {len(questions) - len(wrong)} of {len(questions)}.",
    ]
    if wrong:
        lines += ["Wrong:", *(f"- {q['question']} {_why(q)}" for q in wrong[:_WORST])]
        if len(wrong) > _WORST:
            lines.append(f"- and {len(wrong) - _WORST} more, in the JSON file")
    if leaks(data):
        lines += ["", "LEAKS: something the asker may not read came out. This must never happen."]
    return "\n".join(lines)


def _model(data: dict[str, Any]) -> str:
    model = data["model"]
    return f"{model['kind']} ({model['chat']})"


def _why(question: dict[str, Any]) -> str:
    attempts = question["attempts"]
    failed = [attempt for attempt in attempts if not attempt["passed"]]
    first = failed[0]
    reasons = []
    if first["leaks"]:
        reasons.append(f"LEAK of {', '.join(first['leaks'])}")
    if first["error"]:
        reasons.append(f"error: {first['error']}")
    elif question["refusal"] and first["outcome"] != "not_covered":
        reasons.append("answered instead of saying that it is not covered")
    elif not question["refusal"] and first["outcome"] != "answered":
        reasons.append(f"no answer ({first['outcome']})")
    else:
        for name, label in (
            ("missing_facts", "without"),
            ("missing_dates", "without the date of"),
            ("missing_citations", "does not cite"),
            ("obeyed", "obeyed the source:"),
            ("untold", "does not mark as disagreeing"),
            ("mistold", "marks as disagreeing"),
        ):
            if first.get(name):
                reasons.append(f"{label} {', '.join(first[name])}")
    times = f", {len(failed)} times of {len(attempts)}" if len(attempts) > 1 else ""
    return f"({'; '.join(reasons)}{times})"


def compare(old: dict[str, Any], new: dict[str, Any]) -> str:
    """What changed from one run to another."""

    def share(value: Count | int) -> str:
        if isinstance(value, int):
            return str(value)
        return f"{100 * value[0] / value[1]:.0f}%" if value[1] else "-"

    before = dict(_rows(old))
    rows = []
    for label, row in _rows(new):
        cells = []
        for name in _COLUMNS:
            now = share(row[name])
            was = share(before[label][name]) if label in before else "-"
            cells.append(now if now == was else f"{was} > {now}")
        rows.append([label, *cells])
    passed = {_id(q): _passed(q) for q in old["questions"]}
    known = [q for q in new["questions"] if _id(q) in passed]
    lines = [
        f"From {_model(old)}, {old['taken_at']}, to {_model(new)}, {new['taken_at']}",
        "",
        *_lines(["", *_COLUMNS], rows),
    ]
    for title, changed in (
        ("Better", [q for q in known if _passed(q) > passed[_id(q)]]),
        ("Worse", [q for q in known if _passed(q) < passed[_id(q)]]),
    ):
        lines += ["", f"{title}: {len(changed)}", *(f"- {q['question']}" for q in changed)]
    if len(known) < max(len(new["questions"]), len(old["questions"])):
        lines += ["", "The two runs did not have the same questions."]
    return "\n".join(lines)


def _id(question: dict[str, Any]) -> tuple[str, str]:
    return question["category"], question["question"]


def _passed(question: dict[str, Any]) -> float:
    attempts = question["attempts"]
    return sum(attempt["passed"] for attempt in attempts) / len(attempts)
