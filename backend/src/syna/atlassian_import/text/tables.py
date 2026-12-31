"""A table as the editor keeps it: a full grid.

The editor repairs what is not one (rows of different lengths, cells that overlap), so the grid
is laid out here first, the way a browser does. Rows and columns that no cell starts in, which
Confluence leaves behind when people merge cells, are taken out: nobody can see them.
"""

from bisect import bisect_left
from dataclasses import dataclass, field

from syna.atlassian_import.text import Json

MAX_SPAN = 1000
# Past this many columns a cell is as wide as one.
MAX_COLUMNS = 2000


@dataclass(slots=True)
class Cell:
    content: list[Json] = field(default_factory=list)
    header: bool = False
    colspan: int = 1
    # 0: to the last row, as in HTML.
    rowspan: int = 1
    background: str = "default"
    align: str = "left"


@dataclass(slots=True)
class _Placed:
    cell: Cell
    row: int
    column: int
    rows: int
    columns: int


def table_node(rows: list[list[Cell]], widths: list[int | None] | None = None) -> Json | None:
    """The table block; None when no cell is left. ``widths`` are the columns in pixels."""
    placed, width = _place(rows)
    if not placed:
        return None
    # Only where a cell starts is there a row or a column to see.
    kept_rows = sorted({item.row for item in placed})
    kept_columns = sorted({item.column for item in placed})
    sizes = _sizes(widths or [], kept_columns, width)
    for item in placed:
        first, last = item.row, item.row + item.rows
        item.row = bisect_left(kept_rows, first)
        item.rows = bisect_left(kept_rows, last) - item.row
        first, last = item.column, item.column + item.columns
        item.column = bisect_left(kept_columns, first)
        item.columns = bisect_left(kept_columns, last) - item.column
    _fill(placed, len(kept_rows), len(kept_columns))
    content: list[list[Json]] = [[] for _ in kept_rows]
    for item in sorted(placed, key=lambda cell: (cell.row, cell.column)):
        attrs: Json = {
            "backgroundColor": item.cell.background,
            "colspan": item.columns,
            "rowspan": item.rows,
            "textAlignment": item.cell.align,
            "textColor": "default",
        }
        if sizes:
            attrs["colwidth"] = sizes[item.column : item.column + item.columns]
        paragraph: Json = {"type": "tableParagraph"}
        if item.cell.content:
            paragraph["content"] = item.cell.content
        content[item.row].append(
            {
                "type": "tableHeader" if item.cell.header else "tableCell",
                "attrs": attrs,
                "content": [paragraph],
            }
        )
    return {
        "type": "table",
        "attrs": {"textColor": "default"},
        "content": [{"type": "tableRow", "content": cells} for cells in content],
    }


def _place(rows: list[list[Cell]]) -> tuple[list[_Placed], int]:
    height, width = len(rows), 0
    taken: list[set[int]] = [set() for _ in rows]
    placed: list[_Placed] = []
    for row, cells in enumerate(rows):
        column = 0
        for cell in cells:
            while column in taken[row]:
                column += 1
            columns = 1
            wanted = min(max(cell.colspan, 1), MAX_SPAN) if column < MAX_COLUMNS else 1
            while columns < wanted and column + columns not in taken[row]:
                columns += 1
            rows_left = height - row
            tall = rows_left if cell.rowspan <= 0 else min(cell.rowspan, rows_left)
            for below in range(row, row + tall):
                taken[below].update(range(column, column + columns))
            placed.append(_Placed(cell, row, column, tall, columns))
            column += columns
            width = max(width, column)
    return placed, width


def _fill(placed: list[_Placed], height: int, width: int) -> None:
    """Empty cells where a row is shorter than the others."""
    filled: list[set[int]] = [set() for _ in range(height)]
    headers: dict[int, bool] = {}
    for item in placed:
        for row in range(item.row, item.row + item.rows):
            filled[row].update(range(item.column, item.column + item.columns))
        headers[item.row] = headers.get(item.row, True) and item.cell.header
    for row, header in headers.items():
        placed.extend(
            _Placed(Cell(header=header), row, column, 1, 1)
            for column in range(width)
            if column not in filled[row]
        )


def _sizes(widths: list[int | None], kept: list[int], width: int) -> list[int]:
    """The width of each kept column with those taken out after it, or nothing unless all are
    known."""
    sizes: list[int] = []
    for index, column in enumerate(kept):
        end = kept[index + 1] if index + 1 < len(kept) else width
        parts = [widths[at] if at < len(widths) else None for at in range(column, end)]
        total = sum(part for part in parts if part)
        if not total or any(part is None for part in parts):
            return []
        sizes.append(max(total, 25))
    return sizes
