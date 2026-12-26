"""The shapes a living block can take, built from the blocks a page already has.

An answer is a list of statements, each with its citations, whatever its shape: the shape
only decides which blocks hold them (layout in ``syna.pages.document``):

* ``list``: one bullet per statement;
* ``headings``: bullets under a heading per topic;
* ``callouts``: one callout per statement, with a tone;
* ``table``: one row per statement, under a row of headers;
* ``todos``: one to-do per statement;
* ``columns``: two or three topics side by side;
* ``numbers``: figures set large in columns, each over what it measures.

What a model returns is untrusted. It gives plain text for the fields of a statement, never
blocks, marks, links or Markdown: the blocks are built here and nothing else can come out. A
shape its statements do not fill becomes a plainer one that shows the same statements
(:func:`arrange`), so no statement is lost to its form.
"""

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, replace
from typing import Any, get_args

from syna.automations import living
from syna.automations.schemas import BlockShape
from syna.pages import document
from syna.pages.markdown import CALLOUT_TONES, callout_attrs

type Json = dict[str, Any]

# What a rule keeps when each refresh chooses among the others.
AUTO = "auto"
SHAPES: tuple[str, ...] = tuple(shape for shape in get_args(BlockShape) if shape != AUTO)

MAX_TABLE_COLUMNS = 5
MAX_SIDE_COLUMNS = 3
MAX_CELL_CHARS = 200
MAX_LABEL_CHARS = 80
MAX_VALUE_CHARS = 24

# What each shape is for and the fields it reads, as a model is told.
GUIDE: dict[str, str] = {
    "list": "separate points that need no other structure.",
    "headings": (
        "points that fall under two or more topics. group is the topic in a few words, written "
        "the same way for all its statements."
    ),
    "callouts": (
        "up to four things nobody should miss. tone is decision for what was decided, warning "
        "for a risk or a deadline, note for the rest."
    ),
    "table": (
        "several things compared on the same aspects. columns names two to five aspects, first "
        "what the rows are; each statement is one row, with one short value per column in cells "
        "(an empty one when no source says it) and an empty text."
    ),
    "todos": (
        "actions someone has to take. text starts with the action, then who and by when if a "
        "source says it; done is true only when a source says it was done."
    ),
    "columns": (
        "two or three sides to see next to each other, such as for and against. group names the "
        "side in a few words, written the same way for all its statements."
    ),
    "numbers": (
        "figures. value is the figure as a source gives it, with its unit and at most "
        f"{MAX_VALUE_CHARS} characters; text says in a few words what it measures, without "
        "repeating the figure."
    ),
}

_TEXT = {"type": "string"}
_FIELDS: dict[str, dict[str, Any]] = {
    "headings": {"group": _TEXT},
    "callouts": {"tone": {"type": "string", "enum": list(CALLOUT_TONES)}},
    "table": {"cells": {"type": "array", "items": _TEXT}},
    "todos": {"done": {"type": "boolean"}},
    "columns": {"group": _TEXT},
    "numbers": {"value": _TEXT},
}


@dataclass(frozen=True, slots=True)
class Statement:
    """One thing an answer says, with its citations and what its shape reads of it."""

    text: str
    sources: list[uuid.UUID]
    group: str = ""
    tone: str = "note"
    cells: tuple[str, ...] = ()
    done: bool = False
    value: str = ""

    @property
    def plain(self) -> str:
        """The whole statement as one line of text, in any shape."""
        said = f"{self.value} {self.text}".strip()
        return said or " · ".join(cell for cell in self.cells if cell)


@dataclass(frozen=True, slots=True)
class Answer:
    """The statements of a block and the shape they are shown in."""

    statements: list[Statement]
    shape: str = "list"
    columns: tuple[str, ...] = ()

    @property
    def pairs(self) -> list[tuple[str, list[uuid.UUID]]]:
        return [(statement.plain, statement.sources) for statement in self.statements]

    @property
    def sources(self) -> list[uuid.UUID]:
        """Every item cited, once, in reading order."""
        return list(dict.fromkeys(s for statement in self.statements for s in statement.sources))

    @property
    def status(self) -> str:
        return "ready" if self.statements else "empty"

    def digest(self) -> str:
        """Identifies the content of the block. A list keeps the identity it had before
        blocks had shapes, so that one that did not change is not written again."""
        if self.shape == "list":
            return living.content_hash(self.pairs, self.status)
        said = [asdict(statement) for statement in self.statements]
        payload = json.dumps([self.status, self.shape, self.columns, said], default=str)
        return hashlib.sha256(payload.encode()).hexdigest()

    def blocks(self) -> list[Json]:
        return _BUILDERS[self.shape](self)


def listed(statements: list[tuple[str, list[uuid.UUID]]]) -> Answer:
    """The answer that lists ``statements``, as a digest does."""
    return Answer([Statement(text, sources) for text, sources in statements])


# --- What a model is asked ----------------------------------------------------


def task(choice: str) -> str:
    """How to lay the statements out, for the prompt of an answer."""
    if choice != AUTO:
        return f"The statements are shown as {choice}: {GUIDE[choice]}"
    forms = "\n".join(f"- {name}: {guide}" for name, guide in GUIDE.items())
    return (
        "Choose in shape the form that serves the instruction best. One the instruction asks "
        "for wins; a list is right when no other clearly helps. Fill only the fields the shape "
        f"names and leave the others empty.\n{forms}"
    )


def schema(choice: str) -> dict[str, Any]:
    """The JSON an answer has: its statements, with the fields its shape reads."""
    fields: dict[str, Any] = {}
    for name in SHAPES if choice == AUTO else (choice,):
        fields.update(_FIELDS.get(name, {}))
    top: dict[str, Any] = {}
    if choice == AUTO:
        top["shape"] = {"type": "string", "enum": list(SHAPES)}
    if choice in (AUTO, "table"):
        top["columns"] = {"type": "array", "items": _TEXT}
    statement = {
        **fields,
        "text": _TEXT,
        "source_ids": {"type": "array", "items": _TEXT},
    }
    return _object({**top, "statements": {"type": "array", "items": _object(statement)}})


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


# --- What a model returned ----------------------------------------------------


def _label(value: Any, limit: int) -> str:
    """Plain text on one line, or nothing."""
    return " ".join(value.split())[:limit].rstrip() if isinstance(value, str) else ""


def _labels(values: Any, limit: int) -> tuple[str, ...]:
    return tuple(_label(value, limit) for value in values) if isinstance(values, list) else ()


def chosen(choice: str, said: dict[str, Any]) -> str:
    """The shape the rule fixed, or else the one the model chose; a list when it chose none."""
    shape = said.get("shape") if choice == AUTO else choice
    return shape if shape in SHAPES else "list"


def read(
    shape: str, entry: dict[str, Any], text: str | None, sources: list[uuid.UUID]
) -> Statement | None:
    """The statement of one entry of the model's JSON, with the fields its shape reads only;
    None when it says nothing. The caller checked its text and its citations."""
    if shape == "table" and any(cells := _labels(entry.get("cells"), MAX_CELL_CHARS)):
        return Statement("", sources, cells=cells)
    if text is None:
        return None
    if shape in ("headings", "columns"):
        return Statement(text, sources, group=_label(entry.get("group"), MAX_LABEL_CHARS))
    if shape == "callouts" and entry.get("tone") in CALLOUT_TONES:
        return Statement(text, sources, tone=entry["tone"])
    if shape == "todos":
        return Statement(text, sources, done=entry.get("done") is True)
    if shape == "numbers":
        return Statement(text, sources, value=_label(entry.get("value"), MAX_CELL_CHARS))
    return Statement(text, sources)


def _folded(text: str) -> str:
    return " ".join(text.casefold().split()).rstrip(" .")


def merge_repeated(statements: list[Statement]) -> list[Statement]:
    """Keep the first copy of each statement, with the distinct citations of all of them.

    Copies that differ only in capitals, spaces or the final full stop are the same. The same
    words under another topic, in another column of a table, ticked or in another tone say
    something else, and keep their own citations.
    """
    kept: dict[tuple[Any, ...], Statement] = {}
    for statement in statements:
        key = (
            _folded(statement.text),
            statement.group.casefold(),
            tuple(_folded(cell) for cell in statement.cells),
            _folded(statement.value),
            statement.done,
            statement.tone,
        )
        first = kept.get(key)
        cited = [*(first.sources if first else ()), *statement.sources]
        kept[key] = replace(first or statement, sources=list(dict.fromkeys(cited)))
    return list(kept.values())


def _groups(statements: list[Statement]) -> dict[str, list[Statement]]:
    """The statements of each group, by its name as first written."""
    names: dict[str, str] = {}
    groups: dict[str, list[Statement]] = {}
    for statement in statements:
        name = names.setdefault(statement.group.casefold(), statement.group)
        groups.setdefault(name, []).append(statement)
    return groups


def _fills(shape: str, columns: tuple[str, ...], statements: list[Statement]) -> bool:
    """Whether every statement has what ``shape`` shows of it."""
    if shape in ("headings", "columns"):
        groups = _groups(statements)
        most = MAX_SIDE_COLUMNS if shape == "columns" else len(groups)
        return "" not in groups and 2 <= len(groups) <= most
    if shape == "table":
        return (
            2 <= len(columns) <= MAX_TABLE_COLUMNS
            and all(columns)
            and all(len(s.cells) == len(columns) and s.cells[0] for s in statements)
        )
    if shape == "numbers":
        return all(
            len(s.value) <= MAX_VALUE_CHARS and any(character.isdigit() for character in s.value)
            for s in statements
        )
    return True


def arrange(shape: str, said: dict[str, Any], statements: list[Statement]) -> Answer:
    """The answer in ``shape``, or in a plainer one when the statements do not fill it:
    columns give way to headings, and everything to a list."""
    columns = _labels(said.get("columns"), MAX_LABEL_CHARS) if shape == "table" else ()
    for candidate in (shape, "headings") if shape == "columns" else (shape,):
        if statements and _fills(candidate, columns, statements):
            return Answer(statements, candidate, columns)
    # A list shows one line of text for each: those that read the same are one again.
    return Answer(merge_repeated([Statement(s.plain, s.sources) for s in statements]))


# --- Blocks -------------------------------------------------------------------


def _block(kind: str, inline: list[Json], **attrs: Any) -> Json:
    return living.container(
        {"type": kind, "attrs": {**living.plain_attrs(), **attrs}, "content": inline}
    )


def _cited(text: str, sources: list[uuid.UUID]) -> list[Json]:
    """Plain text and, after it, its citations."""
    inline: list[Json] = [{"type": "text", "text": text}] if text else []
    return inline + [
        {"type": document.MEMORY_CITATION, "attrs": {"itemId": str(source)}} for source in sources
    ]


def _bullets(statements: list[Statement]) -> list[Json]:
    return living.statement_blocks([(s.plain, s.sources) for s in statements])


def _headings(answer: Answer) -> list[Json]:
    blocks: list[Json] = []
    for name, statements in _groups(answer.statements).items():
        blocks += [_block("heading", _cited(name, []), level=3), *_bullets(statements)]
    return blocks


def _callouts(answer: Answer) -> list[Json]:
    return [
        living.container(
            {
                "type": "callout",
                "attrs": callout_attrs({"tone": statement.tone}),
                "content": _cited(statement.plain, statement.sources),
            }
        )
        for statement in answer.statements
    ]


def _todos(answer: Answer) -> list[Json]:
    return [
        _block("checkListItem", _cited(s.plain, s.sources), checked=s.done)
        for s in answer.statements
    ]


def _table(answer: Answer) -> list[Json]:
    def row(kind: str, cells: list[list[Json]]) -> Json:
        return {
            "type": "tableRow",
            "content": [
                {
                    "type": kind,
                    "attrs": {"colspan": 1, "rowspan": 1},
                    "content": [
                        {"type": "tableParagraph", "content": inline}
                        if inline
                        else {"type": "tableParagraph"}
                    ],
                }
                for inline in cells
            ],
        }

    rows = [row("tableHeader", [_cited(name, []) for name in answer.columns])]
    for statement in answer.statements:
        *cells, last = statement.cells
        # The citations of a row close it.
        inline = [*(_cited(cell, []) for cell in cells), _cited(last, statement.sources)]
        rows.append(row("tableCell", inline))
    return [living.container({"type": "table", "attrs": {"textColor": "default"}, "content": rows})]


def _side_by_side(columns: list[list[Json]]) -> Json:
    return {
        "type": document.COLUMN_LIST,
        "attrs": {"id": str(uuid.uuid4())},
        "content": [
            {
                "type": document.COLUMN,
                "attrs": {"id": str(uuid.uuid4()), document.COLUMN_WIDTH_ATTRIBUTE: 1},
                "content": blocks,
            }
            for blocks in columns
        ],
    }


def _columns(answer: Answer) -> list[Json]:
    return [
        _side_by_side(
            [
                [_block("heading", _cited(name, []), level=3), *_bullets(statements)]
                for name, statements in _groups(answer.statements).items()
            ]
        )
    ]


def _numbers(answer: Answer) -> list[Json]:
    figures = [
        [
            _block("heading", _cited(statement.value, []), level=2),
            _block("paragraph", _cited(statement.text, statement.sources)),
        ]
        for statement in answer.statements
    ]
    if len(figures) == 1:
        return figures[0]
    # Rows of two or three, as even as they can be: a row of columns has at least two.
    rows = -(-len(figures) // MAX_SIDE_COLUMNS)
    size, wider = divmod(len(figures), rows)
    blocks, start = [], 0
    for index in range(rows):
        end = start + size + (index < wider)
        blocks.append(_side_by_side(figures[start:end]))
        start = end
    return blocks


_BUILDERS = {
    "list": lambda answer: _bullets(answer.statements),
    "headings": _headings,
    "callouts": _callouts,
    "table": _table,
    "todos": _todos,
    "columns": _columns,
    "numbers": _numbers,
}
